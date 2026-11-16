"""Collect one estimated truck-route leg from openrouteservice (ORS)."""

import argparse
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4
from zoneinfo import ZoneInfo

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[2]
ENDPOINT = "https://api.heigit.org/openrouteservice/v2/directions/driving-hgv/geojson"
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
VEHICLE_FIELDS = {
    "current_weight_kg": ("weight", 1000), "weight_per_axle_kg": ("axleload", 1000),
    "height_cm": ("height", 100), "width_cm": ("width", 100), "length_cm": ("length", 100),
}


def coordinates(value):
    """Validate latitude/longitude and return ORS longitude-first coordinates."""
    if not isinstance(value, dict) or set(value) != {"lat", "lng"}:
        raise ValueError("Each endpoint must contain lat and lng coordinates.")
    values = []
    for name, limit in [("lat", 90), ("lng", 180)]:
        try:
            number = Decimal(str(value[name]))
        except InvalidOperation:
            raise ValueError("Invalid endpoint coordinate: " + name) from None
        if not number.is_finite() or not -limit <= number <= limit:
            raise ValueError("Endpoint coordinate is out of range: " + name)
        values.append(format(number.normalize(), "f"))
    # ORS/GeoJSON coordinates are longitude first.
    return [float(values[1]), float(values[0])]


def build_request(config):
    """Validate shipment inputs and convert truck dimensions/weights for ORS."""
    required = {
        "input_basis", "leg_type", "origin", "destination", "hazardous_goods", "vehicle",
    }
    if not isinstance(config, dict) or set(config) != required:
        raise ValueError(
            "Supply input_basis, leg_type, origin, destination, hazardous_goods "
            "and vehicle. See data/pricing/README.md for the request format."
        )
    if config["input_basis"] not in {"illustrative_only", "shipment_supplied"}:
        raise ValueError("input_basis must be illustrative_only or shipment_supplied.")
    if config["leg_type"] not in {"empty", "loaded", "additional"}:
        raise ValueError("leg_type must be empty, loaded or additional.")
    if config["hazardous_goods"] != []:
        raise ValueError(
            "This collector supports explicitly non-hazardous freight only: "
            "hazardous_goods must be []."
        )
    origin, destination = coordinates(config["origin"]), coordinates(config["destination"])
    if origin == destination:
        raise ValueError("Origin and destination must be different.")
    vehicle = config["vehicle"]
    if not isinstance(vehicle, dict) or set(vehicle) != set(VEHICLE_FIELDS):
        raise ValueError("Supply these vehicle fields only: " + ", ".join(VEHICLE_FIELDS) + ".")
    for name in VEHICLE_FIELDS:
        if type(vehicle[name]) is not int or vehicle[name] < 1:
            raise ValueError("Vehicle field must be a positive integer: " + name)
    if vehicle["weight_per_axle_kg"] > vehicle["current_weight_kg"]:
        raise ValueError("Weight per axle cannot exceed the total current vehicle weight.")
    restrictions = {
        parameter: vehicle[name] / divisor
        for name, (parameter, divisor) in VEHICLE_FIELDS.items()
    }
    restrictions["hazmat"] = False
    return {
        "coordinates": [origin, destination],
        "units": "m",
        "instructions": False,
        "options": {
            "vehicle_type": "hgv",
            "avoid_features": ["ferries"],
            "profile_params": {"restrictions": restrictions},
        },
    }


def nonnegative_number(value, name):
    if type(value) not in {int, float}:
        raise ValueError("ORS returned an invalid " + name + ".")
    number = Decimal(str(value))
    if not number.is_finite() or number < 0:
        raise ValueError("ORS returned an invalid " + name + ".")
    return number


def fetch_route_response(params, api_key):
    """Send one request with the key in a header; never echo credentials."""
    request = Request(
        ENDPOINT,
        data=json.dumps(params).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": api_key,
            "Content-Type": "application/json",
            "Accept": "application/geo+json",
        },
    )
    try:
        with urlopen(request, timeout=30) as response:
            content = response.read(MAX_RESPONSE_BYTES + 1)
        if len(content) > MAX_RESPONSE_BYTES:
            raise ValueError("Unexpectedly large ORS response.")
        return json.loads(content)
    except HTTPError as error:
        hints = {
            401: "check ORS_API_KEY",
            403: "check key activation and routing access",
            429: "API quota reached; wait before retrying",
        }
        hint = hints.get(error.code, "check routing access and request parameters")
        raise ValueError(
            "ORS returned HTTP " + str(error.code) + "; " + hint
            + ". No snapshot was saved."
        ) from None
    except (URLError, OSError):
        raise ValueError("Cannot reach ORS; no route snapshot was saved.") from None
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ValueError("ORS did not return valid JSON.") from None


def parse_route_response(data):
    """Validate the API response and retain distance, geometry and warnings."""
    if (not isinstance(data, dict) or "error" in data or data.get("type") != "FeatureCollection"
            or not isinstance(data.get("features"), list) or not data["features"]):
        raise ValueError("ORS returned no route. Do not substitute straight-line distance or zero.")
    route = data["features"][0]
    if not isinstance(route, dict) or route.get("type") != "Feature":
        raise ValueError("ORS returned malformed route data.")
    properties = route.get("properties")
    if not isinstance(properties, dict) or not isinstance(properties.get("summary"), dict):
        raise ValueError("ORS returned no route summary.")
    summary = properties["summary"]
    distance = nonnegative_number(summary.get("distance"), "distance")
    duration = nonnegative_number(summary.get("duration"), "duration")
    if distance <= 0:
        raise ValueError("ORS returned no positive route distance.")
    geometry = route.get("geometry")
    if (not isinstance(geometry, dict) or geometry.get("type") != "LineString"
            or not isinstance(geometry.get("coordinates"), list)
            or len(geometry["coordinates"]) < 2):
        raise ValueError("ORS returned no inspectable route geometry.")
    for point in geometry["coordinates"]:
        if not isinstance(point, list) or len(point) != 2:
            raise ValueError("ORS returned invalid route coordinates.")
        coordinates({"lng": point[0], "lat": point[1]})
    # ORS can omit segments when instructions=False; the summary and geometry
    # remain available. Validate segment totals only when segments are returned.
    sections = properties.get("segments", [])
    if not isinstance(sections, list) or any(
        not isinstance(section, dict) for section in sections
    ):
        raise ValueError("ORS returned malformed route segments.")
    section_details = []
    for index, section in enumerate(sections):
        segment_distance = nonnegative_number(section.get("distance"), "segment distance")
        segment_duration = nonnegative_number(section.get("duration"), "segment duration")
        section_details.append({
            "index": index,
            "distance_m": float(segment_distance),
            "duration_seconds": float(segment_duration),
        })
    for name, total in [("distance_m", distance), ("duration_seconds", duration)]:
        segment_total = sum(Decimal(str(section[name])) for section in section_details)
        if sections and abs(segment_total - total) > Decimal("0.2") * len(sections):
            raise ValueError("ORS route summary and segments disagree: " + name)
    notices = []
    for location in [data, properties] + sections:
        items = location.get("warnings", [])
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise ValueError("ORS returned malformed route warnings.")
        notices.extend(
            {"code": item.get("code"), "message": item.get("message")}
            for item in items
        )
    metadata = data.get("metadata", {})
    if not isinstance(metadata, dict):
        raise ValueError("ORS returned malformed metadata.")
    return {
        "distance_m": float(distance),
        "distance_mi": format(distance / Decimal("1609.344"), ".6f"),
        "duration_seconds": float(duration),
        "sections": section_details,
        "warnings": notices,
        "geometry": geometry,
        "attribution": metadata.get("attribution"),
        "engine": metadata.get("engine"),
        "provider_timestamp": metadata.get("timestamp"),
    }


def collect_route(config, api_key, now=None):
    """Build the request, fetch a route and return a dated snapshot for review."""
    params = build_request(config)
    now = now or datetime.now(ZoneInfo("America/Detroit"))
    if now.tzinfo is None:
        raise ValueError("Collection time must include a timezone.")
    if not api_key or not api_key.strip():
        raise ValueError(
            "Add ORS_API_KEY to your local .env or environment; "
            "use your openrouteservice Standard key."
        )
    api_key = api_key.strip()
    response = fetch_route_response(params, api_key)
    route = parse_route_response(response)
    snapshot_id = (
        "ors-route-"
        + now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + "-" + uuid4().hex[:8]
    )
    snapshot = {
        "snapshot_id": snapshot_id,
        "route_id": None,
        "provider": "openrouteservice",
        "source_id": "ORS_ROUTING",
        "source_url": ENDPOINT,
        "requested_on": now.isoformat(),
        "status": "needs_review",
        "routing_profile": "driving-hgv",
        "input_basis": config["input_basis"],
        "leg_type": config["leg_type"],
        "origin": config["origin"],
        "destination": config["destination"],
        "departure_time": None,
        "duration_basis": "static_estimate_without_live_traffic",
        "vehicle_profile": config["vehicle"],
        "routing_parameters": params,
        "hazardous_goods": [],
        "tolls_usd": None,
        "toll_status": "not_collected",
        **route,
    }
    if api_key in json.dumps(snapshot):
        raise ValueError("Response unexpectedly contains a credential; no snapshot was saved.")
    return snapshot


def main():
    """Preview a request or collect one route into a new local JSON file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", type=Path, help="JSON containing endpoints and truck profile")
    parser.add_argument(
        "--output", type=Path,
        help="New route snapshot JSON; existing files are protected",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Validate and show API parameters without a request",
    )
    args = parser.parse_args()
    load_dotenv(ROOT / ".env", override=False, interpolate=False)
    try:
        if args.output and (args.output.suffix.lower() != ".json" or args.output.exists()):
            raise ValueError("Choose a new .json output path.")
        if not args.request.is_file():
            raise ValueError(
                "Route request not found. Create a JSON request with actual shipment "
                "coordinates and truck details; see data/pricing/README.md."
            )
        config = json.loads(args.request.read_text(encoding="utf-8"))
        if args.dry_run:
            preview = {
                "status": "prepared", "endpoint": ENDPOINT,
                "parameters": build_request(config),
            }
            print(json.dumps(preview, indent=2))
            return
        snapshot = collect_route(config, os.environ.get("ORS_API_KEY"))
        output = args.output or (
            ROOT / "data/pricing/live/routes" / (snapshot["snapshot_id"] + ".json")
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as handle:
            json.dump(snapshot, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
    except (ValueError, OSError, KeyError, TypeError) as error:
        message = (
            str(error) if isinstance(error, ValueError)
            else "Could not read the request or save a valid route snapshot."
        )
        parser.exit(1, "Error: " + message + "\n")
    print("Saved:", output)
    print(
        "Distance:", snapshot["distance_mi"],
        "miles; duration:", snapshot["duration_seconds"], "seconds",
    )
    print(
        "Status:", snapshot["status"],
        "— inspect the vehicle profile and route notices before use.",
    )


if __name__ == "__main__":
    main()
