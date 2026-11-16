"""Combine saved pricing references and list remaining shipment inputs."""

import argparse
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

if __package__:
    from .collect_route import ENDPOINT, build_request, coordinates
    from .read_diesel import DEFAULT_SNAPSHOT, REGIONS, get_diesel_price
    from .read_pricing_settings import DEFAULT_SETTINGS, load_pricing_settings
else:
    from collect_route import ENDPOINT, build_request, coordinates
    from read_diesel import DEFAULT_SNAPSHOT, REGIONS, get_diesel_price
    from read_pricing_settings import DEFAULT_SETTINGS, load_pricing_settings


ROOT = Path(__file__).resolve().parents[2]


def parse_nonnegative_number(value, field, *, positive=False):
    """Read an exact decimal, rejecting booleans, negatives and non-finite values."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError("Invalid route " + field + ".")
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("Invalid route " + field + ".") from None
    if not result.is_finite() or result < 0 or (positive and result == 0):
        raise ValueError("Invalid route " + field + ".")
    return result


def read_route_snapshot(path, now):
    """Validate a saved ORS result and retain the fields needed for pricing."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or data.get("source_id") != "ORS_ROUTING"
            or data.get("provider") != "openrouteservice"
            or data.get("source_url") != ENDPOINT
            or data.get("routing_profile") != "driving-hgv"):
        raise ValueError("Supply an ORS truck-route snapshot produced by collect_route.py.")
    if data.get("status") != "needs_review":
        raise ValueError(
            "Route snapshot must have status needs_review; "
            "blocked or unrecognized results cannot be used."
        )
    if not isinstance(data.get("snapshot_id"), str) or not data["snapshot_id"].strip():
        raise ValueError("Route snapshot is missing its source ID.")
    try:
        requested = datetime.fromisoformat(data["requested_on"])
        config = {
            name: data[name] for name in [
                "input_basis", "leg_type", "origin", "destination", "hazardous_goods",
            ]
        }
        config["vehicle"] = data["vehicle_profile"]
    except (KeyError, TypeError, ValueError):
        raise ValueError("Route snapshot is missing valid time or request information.") from None
    if requested.tzinfo is None or requested > now:
        raise ValueError("Route request time must include a timezone and cannot be in the future.")
    if build_request(config) != data.get("routing_parameters"):
        raise ValueError("Route parameters disagree with the saved endpoints or truck profile.")
    meters = parse_nonnegative_number(data.get("distance_m"), "distance_m", positive=True)
    miles = parse_nonnegative_number(data.get("distance_mi"), "distance_mi", positive=True)
    duration = parse_nonnegative_number(data.get("duration_seconds"), "duration_seconds")
    expected_miles = Decimal(format(meters / Decimal("1609.344"), ".6f"))
    if miles != expected_miles:
        raise ValueError("Route miles disagree with the saved meter distance.")
    warnings = data.get("warnings")
    if not isinstance(warnings, list) or any(not isinstance(item, dict) for item in warnings):
        raise ValueError("Route warnings must be preserved as a list.")
    if data.get("tolls_usd") is not None or data.get("toll_status") != "not_collected":
        raise ValueError("The current ORS collector does not supply toll prices.")
    return {
        "file": str(path),
        "snapshot_id": data["snapshot_id"],
        "source_id": data["source_id"],
        "source_url": data["source_url"],
        "requested_on": data["requested_on"],
        "status": "needs_review",
        "input_basis": data["input_basis"],
        "leg_type": data["leg_type"],
        "origin": data["origin"],
        "destination": data["destination"],
        "vehicle_profile": data["vehicle_profile"],
        "distance_m": format(meters, "f"),
        "distance_mi": format(miles, ".6f"),
        "duration_seconds": format(duration, "f"),
        "warnings": warnings,
        "attribution": data.get("attribution"),
        "tolls_usd": None,
        "toll_status": "not_collected",
    }


def summarize_route_miles(routes):
    """Reject duplicate/disconnected legs and sum only distances actually supplied."""
    ids = [route["snapshot_id"] for route in routes]
    if len(ids) != len(set(ids)):
        raise ValueError("The same route snapshot cannot be included twice.")
    by_leg = {
        leg: [route for route in routes if route["leg_type"] == leg]
        for leg in ["empty", "loaded", "additional"]
    }
    miles_by_leg = {}
    for leg, selected in by_leg.items():
        if leg != "additional" and len(selected) > 1:
            raise ValueError(
                "Select one " + leg + " route for this shipment, not multiple alternatives."
            )
        if selected:
            total = sum(Decimal(route["distance_mi"]) for route in selected)
            miles_by_leg[leg] = format(total, ".6f")
        else:
            miles_by_leg[leg] = None
    if by_leg["empty"] and by_leg["loaded"]:
        pickup_from_empty = coordinates(by_leg["empty"][0]["destination"])
        pickup_from_loaded = coordinates(by_leg["loaded"][0]["origin"])
        if pickup_from_empty != pickup_from_loaded:
            raise ValueError("The empty leg must end at the loaded leg's pickup coordinates.")
    return miles_by_leg


def list_remaining_inputs(miles_by_leg):
    """Separate missing route inputs from checks still owned by the RFQ workflow."""
    missing = []
    if miles_by_leg["loaded"] is None:
        missing.append("Loaded route distance from pickup to delivery.")
    if miles_by_leg["empty"] is None:
        missing.append(
            "Empty travel to pickup, or confirmation that the truck is already at pickup."
        )
    missing.extend([
        "Reviewed shipment details: origin, destination, dates, weight, dimensions, "
        "cargo and FTL/LTL mode.",
        "Equipment availability, fit and cargo compatibility; "
        "shared-route capacity when applicable.",
        "Applicable tolls and other fees, or an explicit no-fee assumption; "
        "separate trip-wide and shipment-only costs.",
        "Company policy on additional or return legs; absent route legs are not zero miles.",
    ])
    return missing


def prepare_pricing_inputs(
    region, route_paths=(), *, settings_path=DEFAULT_SETTINGS,
    diesel_path=DEFAULT_SNAPSHOT, max_age_days=14, now=None,
):
    """Load settings and snapshots, then assemble the pricing-reference handoff."""
    now = now or datetime.now(ZoneInfo("America/Detroit"))
    if now.tzinfo is None:
        raise ValueError("Preparation time must include a timezone.")
    settings = load_pricing_settings(settings_path)
    diesel = get_diesel_price(region, diesel_path, max_age_days, now)
    routes = [read_route_snapshot(path, now) for path in route_paths]
    miles_by_leg = summarize_route_miles(routes)
    record_id = (
        "pricing-inputs-"
        + now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + "-" + uuid4().hex[:8]
    )
    return {
        "record_id": record_id,
        "prepared_at": now.isoformat(),
        "purpose": "prototype_pricing_reference_handoff",
        "status": "needs_route_inputs" if miles_by_leg["loaded"] is None else "needs_review",
        "settings": settings,
        "settings_file": str(settings_path),
        "diesel": diesel,
        "diesel_file": str(diesel_path),
        "routes": routes,
        "miles_by_leg_type": miles_by_leg,
        "remaining_shipment_inputs": list_remaining_inputs(miles_by_leg),
        "notes": [
            "Settings are editable prototype assumptions, not verified company costs.",
            "Diesel is an EIA retail benchmark; route duration excludes live traffic.",
            "Review route restrictions and warnings; "
            "check that all legs belong to the same shipment.",
            "Shared LTL uses the scheduled route's attributable cost, "
            "not automatically a new dedicated trip.",
            "This record prepares references. It is not a quotation or dispatch approval.",
        ],
    }


def main():
    """Write a new combined record; this command makes no network requests."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", choices=REGIONS, required=True)
    parser.add_argument(
        "--route", type=Path, action="append", default=[],
        help="Saved ORS route JSON; repeat for separate legs",
    )
    parser.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS)
    parser.add_argument("--diesel-snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    parser.add_argument("--max-age-days", type=int, default=14)
    parser.add_argument(
        "--output", type=Path, help="New JSON output path; existing files are protected",
    )
    args = parser.parse_args()
    try:
        if args.output and (args.output.suffix.lower() != ".json" or args.output.exists()):
            raise ValueError("Choose a new .json output path.")
        record = prepare_pricing_inputs(
            args.region, args.route, settings_path=args.settings,
            diesel_path=args.diesel_snapshot, max_age_days=args.max_age_days,
        )
        output = args.output or (
            ROOT / "data/pricing/live/prepared" / (record["record_id"] + ".json")
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as handle:
            json.dump(record, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
    except (ValueError, OSError, KeyError, TypeError) as error:
        message = (
            str(error) if isinstance(error, ValueError)
            else "Could not read the source files or save the pricing inputs."
        )
        parser.exit(1, "Error: " + message + "\n")
    print("Saved:", output)
    print("Status:", record["status"])
    print(
        "Diesel:", record["diesel"]["price_usd_per_us_gal"],
        "USD/US gallon; region:", args.region,
    )
    print("Route snapshots:", len(record["routes"]))
    print("Remaining shipment inputs:")
    for item in record["remaining_shipment_inputs"]:
        print("-", item)


if __name__ == "__main__":
    main()
