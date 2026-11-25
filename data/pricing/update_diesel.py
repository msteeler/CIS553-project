"""Fetch current U.S./Midwest weekly diesel benchmarks from EIA API v2."""

import argparse
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen
from uuid import uuid4
from zoneinfo import ZoneInfo

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[2]
ENDPOINT = "https://api.eia.gov/v2/petroleum/pri/gnd/data/"
SERIES = {"US": "EMD_EPD2D_PTE_NUS_DPG", "MIDWEST_PADD2": "EMD_EPD2D_PTE_R20_DPG"}


def fetch_price(api_key, series, today, max_age_days):
    """Fetch one series and validate its latest observation, units and price."""
    params = {
        "api_key": api_key,
        "frequency": "weekly",
        "data[0]": "value",
        "facets[series][]": series,
        "sort[0][column]": "period",
        "sort[0][direction]": "desc",
        "length": 1,
        "end": today.isoformat(),
    }
    try:
        with urlopen(ENDPOINT + "?" + urlencode(params), timeout=20) as response:
            content = response.read(1024 * 1024 + 1)
        if len(content) > 1024 * 1024:
            raise ValueError("Unexpectedly large EIA response.")
        payload = json.loads(content)
    except HTTPError as error:
        raise ValueError(
            "EIA returned HTTP " + str(error.code)
            + "; check the EIA key, quota and service status."
        ) from None
    except (URLError, OSError):
        raise ValueError(
            "Cannot reach EIA. The previous diesel snapshot was not replaced."
        ) from None
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ValueError("EIA did not return valid JSON.") from None
    # Never print or store the full response: EIA may echo request credentials.
    if not isinstance(payload, dict) or payload.get("error"):
        raise ValueError("EIA returned an API error.")
    body = payload.get("response", {})
    if not isinstance(body, dict) or body.get("error"):
        raise ValueError("EIA returned an invalid data response.")
    rows = body.get("data")
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ValueError("EIA did not return exactly one latest observation for " + series)
    row = rows[0]
    if row.get("series") != series or row.get("units") != "$/GAL":
        raise ValueError("Unexpected EIA series or units for " + series)
    try:
        observed = date.fromisoformat(row["period"])
        value = Decimal(str(row["value"]))
    except (KeyError, TypeError, ValueError, InvalidOperation):
        raise ValueError("Invalid EIA observation date or price.") from None
    if not value.is_finite() or value <= 0:
        raise ValueError("EIA diesel price must be positive and finite.")
    if not 0 <= (today - observed).days <= max_age_days:
        raise ValueError(
            "EIA observation is future-dated or older than the allowed freshness limit."
        )
    return observed.isoformat(), format(value, "f")


def collect_diesel(api_key, now=None, max_age_days=14):
    """Combine the U.S. and Midwest observations into one dated snapshot."""
    if not api_key or not api_key.strip():
        raise ValueError(
            "Add EIA_API_KEY to your local .env or environment. "
            "This is separate from OPENAI_API_KEY."
        )
    if max_age_days < 0:
        raise ValueError("max_age_days must be nonnegative.")
    now = now or datetime.now(ZoneInfo("America/Detroit"))
    if now.tzinfo is None:
        raise ValueError("Collection time must include a timezone.")
    observations = {
        region: fetch_price(api_key, series, now.date(), max_age_days)
        for region, series in SERIES.items()
    }
    dates = {value[0] for value in observations.values()}
    if len(dates) != 1:
        raise ValueError(
            "EIA regions have different observation dates; "
            "the previous snapshot was not replaced."
        )
    snapshot_id = (
        "eia-diesel-"
        + now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + "-" + uuid4().hex[:8]
    )
    return {
        "snapshot_id": snapshot_id,
        "source_id": "EIA_DIESEL",
        "source_url": ENDPOINT,
        "retrieved_at": now.isoformat(),
        "observation_date": dates.pop(),
        "unit": "USD/US_gal",
        "frequency": "weekly",
        "values": {region: price for region, (_, price) in observations.items()},
        "series": SERIES.copy(),
        "publisher_release_date": None,
        "availability_note": (
            "This API response does not establish the original publication timestamp. "
            "Use retrieved_at as the availability boundary; "
            "do not backdate this snapshot for historical quotes."
        ),
        "role": "retail_fuel_benchmark",
        "company_approved": False,
    }


def save_snapshot(snapshot, output):
    """Archive the snapshot and atomically replace the current file under a lock."""
    output = Path(output)
    if output.suffix.lower() != ".json":
        raise ValueError("The live diesel output must be a .json file.")
    output.parent.mkdir(parents=True, exist_ok=True)
    lock = output.with_name(output.name + ".lock")
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise ValueError("Another diesel update holds the output lock: " + str(lock)) from None
    os.close(descriptor)
    temporary = None
    try:
        if output.exists():
            try:
                previous = json.loads(output.read_text(encoding="utf-8"))
                previous_date = date.fromisoformat(previous["observation_date"])
            except (KeyError, TypeError, ValueError):
                raise ValueError(
                    "Existing diesel snapshot has invalid observation metadata; "
                    "no update was saved."
                ) from None
            if previous_date > date.fromisoformat(snapshot["observation_date"]):
                raise ValueError("Refusing to replace a newer diesel observation with older data.")
        snapshots = output.parent / "snapshots"
        snapshots.mkdir(exist_ok=True)
        archive = snapshots / (snapshot["snapshot_id"] + ".json")
        content = json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n"
        with archive.open("x", encoding="utf-8") as handle:
            handle.write(content)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=output.parent,
            prefix=".diesel-", suffix=".tmp", delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(content)
        os.replace(temporary, output)
        return archive
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
        lock.unlink()


def main():
    """Fetch one update using the local EIA key and report where it was saved."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "data/pricing/live/diesel.json")
    parser.add_argument("--max-age-days", type=int, default=14)
    args = parser.parse_args()
    load_dotenv(ROOT / ".env", override=False, interpolate=False)
    try:
        snapshot = collect_diesel(os.environ.get("EIA_API_KEY"), max_age_days=args.max_age_days)
        archive = save_snapshot(snapshot, args.output)
    except (ValueError, OSError) as error:
        # Exception URLs can contain credentials; only our validation messages
        # and a generic filesystem error are shown.
        message = (
            str(error) if isinstance(error, ValueError)
            else "Could not save the diesel snapshot; inspect output permissions."
        )
        parser.exit(1, "Error: " + message + "\n")
    print("Updated:", args.output)
    print("Archived snapshot:", archive)
    print("Observed:", snapshot["observation_date"], "Retrieved:", snapshot["retrieved_at"])
    for region, price in snapshot["values"].items():
        print(region + ": " + price + " USD/US gallon")


if __name__ == "__main__":
    main()
