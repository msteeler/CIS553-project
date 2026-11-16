"""Read a validated diesel benchmark for a selected estimator region."""

import argparse
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
from zoneinfo import ZoneInfo


DEFAULT_SNAPSHOT = Path(__file__).resolve().parent / "live/diesel.json"
REGIONS = ("US", "MIDWEST_PADD2")


def get_diesel_price(region, snapshot_path=DEFAULT_SNAPSHOT, max_age_days=14, now=None):
    """Select a saved regional benchmark and reject stale or invalid data."""
    if region not in REGIONS:
        raise ValueError("Choose US or MIDWEST_PADD2 explicitly; no region fallback is applied.")
    if max_age_days < 0:
        raise ValueError("max_age_days must be nonnegative.")
    now = now or datetime.now(ZoneInfo("America/Detroit"))
    if now.tzinfo is None:
        raise ValueError("Quote time must include a timezone.")
    path = Path(snapshot_path)
    if not path.is_file():
        raise ValueError(
            "No diesel snapshot found. Run python data/pricing/update_diesel.py first."
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["source_id"] != "EIA_DIESEL" or data["unit"] != "USD/US_gal":
            raise ValueError("Unexpected diesel source or units.")
        if data["role"] != "retail_fuel_benchmark":
            raise ValueError("The snapshot is not labeled as a retail fuel benchmark.")
        snapshot_id = data["snapshot_id"]
        if not isinstance(snapshot_id, str) or not snapshot_id.strip():
            raise ValueError("The snapshot has no provenance ID.")
        observed = date.fromisoformat(data["observation_date"])
        retrieved = datetime.fromisoformat(data["retrieved_at"])
        price = Decimal(str(data["values"][region]))
    except (KeyError, TypeError, InvalidOperation):
        raise ValueError(
            "The diesel snapshot is missing valid price or provenance fields."
        ) from None
    if retrieved.tzinfo is None or retrieved > now:
        raise ValueError(
            "Snapshot retrieval time is missing a timezone or is later than the quote time."
        )
    age_days = (now.date() - observed).days
    retrieval_age_days = (now.date() - retrieved.astimezone(now.tzinfo).date()).days
    if not 0 <= age_days <= max_age_days or not 0 <= retrieval_age_days <= max_age_days:
        raise ValueError("Diesel snapshot is stale or future-dated. Refresh it before quoting.")
    if observed > retrieved.astimezone(now.tzinfo).date():
        raise ValueError("Observation date is later than snapshot retrieval.")
    if not price.is_finite() or price <= 0:
        raise ValueError("Diesel price must be positive and finite.")
    return {
        "region": region, "price_usd_per_us_gal": format(price, "f"),
        "snapshot_id": snapshot_id, "source_id": data["source_id"],
        "source_url": data.get("source_url"), "unit": data["unit"],
        "observation_date": data["observation_date"], "retrieved_at": data["retrieved_at"],
        "observation_age_days": age_days, "role": data["role"],
        "company_approved": data.get("company_approved", False),
    }


def main():
    """Read a selected price from disk; this command does not contact EIA."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", choices=REGIONS, required=True)
    parser.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    parser.add_argument("--max-age-days", type=int, default=14)
    args = parser.parse_args()
    try:
        value = get_diesel_price(args.region, args.snapshot, args.max_age_days)
    except (ValueError, OSError) as error:
        parser.exit(1, "Error: " + str(error) + "\n")
    print(json.dumps(value, indent=2))


if __name__ == "__main__":
    main()
