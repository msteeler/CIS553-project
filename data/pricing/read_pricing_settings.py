"""Load and validate the editable prototype pricing assumptions."""

import argparse
import copy
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path


NUMERIC_FIELDS = {
    # True requires a positive value; False allows zero.
    "truck_mpg": True,
    "non_fuel_usd_per_mile": False,
    "usable_payload_lb": True,
    "markup_fraction": False,
    "minimum_shared_ltl_usd": False,
}


def load_pricing_settings(settings_path):
    """Return settings with decimal strings and explicit assumption metadata.

    Monetary calculations should convert the numeric fields to Decimal.
    There are no fallback values when a required setting is invalid or missing.
    """
    try:
        data = json.loads(Path(settings_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        raise ValueError("Cannot read valid pricing settings JSON: " + str(settings_path)) from None
    return validate_pricing_settings(data)


def validate_pricing_settings(data):
    """Validate an embedded snapshot using the same rules as the settings file."""
    data = copy.deepcopy(data)
    if not isinstance(data, dict):
        raise ValueError("Pricing settings must be a JSON object.")
    expected = set(NUMERIC_FIELDS) | {"status", "company_verified", "currency", "source"}
    if set(data) != expected:
        raise ValueError(
            "Supply the five pricing fields and their status, company_verified, "
            "currency and source metadata; unknown fields are not ignored."
        )
    if data["status"] != "prototype_assumptions" or data["company_verified"] is not False:
        raise ValueError(
            "These defaults must remain labeled prototype_assumptions "
            "and company_verified: false."
        )
    if data["currency"] != "USD":
        raise ValueError("The current pricing settings use USD.")
    source = data["source"]
    if not isinstance(source, dict) or set(source) != {"document", "page", "note"}:
        raise ValueError("Record the source document, page and assumption note.")
    for field in ["document", "note"]:
        if not isinstance(source[field], str) or not source[field].strip():
            raise ValueError("The source document and assumption note must not be blank.")
    if type(source["page"]) is not int or source["page"] < 1:
        raise ValueError("The source page must be a positive integer.")
    for name, positive in NUMERIC_FIELDS.items():
        value = data[name]
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Supply a decimal string for " + name + ".")
        try:
            number = Decimal(value)
        except InvalidOperation:
            raise ValueError("Supply a valid decimal for " + name + ".") from None
        if not number.is_finite() or number < 0 or (positive and number == 0):
            constraint = "positive" if positive else "nonnegative"
            raise ValueError(name + " must be finite and " + constraint + ".")
        data[name] = format(number, "f")
    return data


def main():
    """Display validated settings without changing the file or calling an API."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings", type=Path, required=True)
    args = parser.parse_args()
    try:
        settings = load_pricing_settings(args.settings)
    except ValueError as error:
        parser.exit(1, "Error: " + str(error) + "\n")
    print(json.dumps(settings, indent=2))


if __name__ == "__main__":
    main()
