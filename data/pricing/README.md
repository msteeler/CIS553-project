# Pricing inputs

The web budget uses saved EIA diesel prices, ORS road miles and contractor-entered
MPG, non-fuel cost/mile, markup and extra costs. Calculations are private to the vendor. Blank costs stay
unknown; shared LTL tariffs and equipment availability need carrier/customer data.

## Files

| File | Purpose |
|---|---|
| `update_diesel.py`, `read_diesel.py` | Collect/read EIA diesel prices and check freshness |
| `route_addresses.py` | Web address lookup, candidate selection and road mileage |
| `read_pricing_settings.py` | Validate explicitly supplied settings for the optional CLI |
| `collect_route.py` | ORS route collector; CLI supports supplied truck restrictions |
| `prepare_pricing_inputs.py` | Combine saved references for the CLI estimator |
| `estimate_request.example.json` | Dispatch-input template for the CLI estimator |
| `live/` | Local downloaded data and estimates; ignored by Git |

## Commands

Install the root `requirements.txt`. Configure your own `EIA_API_KEY` and, for route
collection, `ORS_API_KEY` in `.env`. Run from the repository root:

```bash
python data/pricing/update_diesel.py
python data/pricing/read_diesel.py --region US
python data/pricing/read_pricing_settings.py --settings /path/to/company-settings.json
python data/pricing/prepare_pricing_inputs.py --region US --settings /path/to/company-settings.json
python data/pricing/collect_route.py --help
```

In the web app, addresses are prefilled from the confirmed RFQ. Address lookup
returns up to five U.S. address/venue matches; the vendor chooses the correct ones.
Truck start → pickup → delivery, plus an optional return, are priced from a saved
ORS route. No match or provider failure leaves distance unavailable, with no
straight-line substitute. Generic HGV routing does not validate actual vehicle
dimensions, load, permits, live traffic or toll costs. The CLI additionally accepts
truck measurements; its dry-run option makes no API request.

Web placeholders (6 MPG, $1.50/mile, 20% markup) come from the
[team pricing document](../../docs/ShipQuote_RFQ_Inputs_and_LTL_Pricing_Updated.pdf).
They are examples, not applied defaults. Each estimate saves the entered values,
fuel observation and route snapshot. There is no shared pricing-settings file.

The web budget calculates fuel + operating costs + known fees, then applies markup.
The stricter CLI estimate also validates supplied route/dispatch inputs. Neither
calculation verifies equipment suitability or guarantees a carrier's offered price.
