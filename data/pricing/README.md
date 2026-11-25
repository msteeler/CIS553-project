# Pricing inputs

Prepare pricing references for the prototype estimator: EIA diesel prices,
ORS truck-route estimates and editable assumptions, with source IDs, dates and units.
Shipment-specific checks and quotation calculation belong to the RFQ/estimation workflow.

**Pending integration:** Actual shipment details are required to prepare a quotation.
Connect reviewed locations, dates, cargo weight/dimensions, truck availability and
applicable fees from the RFQ/dispatch workflow to these pricing inputs.

## Files

| File | Purpose |
|---|---|
| `update_diesel.py` | Download the latest available weekly U.S./Midwest diesel prices |
| `read_diesel.py` | Read a saved price and check freshness (14 days by default) |
| `collect_route.py` | Request a truck route using supplied locations and vehicle details |
| `pricing_settings.json` | Editable assumptions: MPG, operating cost, payload, markup and LTL minimum |
| `read_pricing_settings.py` | Check and display those settings |
| `prepare_pricing_inputs.py` | Combine saved references and list missing shipment inputs |
| `live/` | Local requests and downloaded results; ignored by Git |

## Setup and commands

Use the project virtual environment. Install dependencies with
`python -m pip install -r requirements-extraction.txt`.
Add `EIA_API_KEY` and `ORS_API_KEY` to your local `.env`; keep keys out of Git.
Get keys from [EIA](https://www.eia.gov/opendata/register.php) and [HeiGIT/ORS](https://api.heigit.org/). Run from the repository root:

```bash
python data/pricing/update_diesel.py
python data/pricing/read_diesel.py --region MIDWEST_PADD2
python data/pricing/read_pricing_settings.py
python data/pricing/prepare_pricing_inputs.py --region MIDWEST_PADD2
```

Use `--region US` for the national diesel price. Downloads go to `live/diesel.json`
and dated copies to `live/snapshots/`. Scripts run only when invoked.
Combined records go to `live/prepared/`. To include routes, add
`--route path/to/empty-route.json --route path/to/loaded-route.json` to the prepare command.
Preparation makes no API requests. Invalid/stale data and disconnected empty/loaded
legs are rejected; missing distances remain null. `needs_route_inputs` means no loaded
route was supplied; `needs_review` preserves the remaining shipment/fee checks.

## Route request

Create `data/pricing/live/route_request.json` using these fields. Replace every
`null` with verified inputs; set `hazardous_goods` to `[]` for non-hazardous freight.

```json
{
  "input_basis": "shipment_supplied",
  "leg_type": "loaded",
  "origin": {"lat": null, "lng": null},
  "destination": {"lat": null, "lng": null},
  "hazardous_goods": null,
  "vehicle": {
    "current_weight_kg": null, "weight_per_axle_kg": null,
    "height_cm": null, "width_cm": null, "length_cm": null
  }
}
```

Weights are positive integers in kg, including the truck and load; dimensions
are in cm for the full vehicle combination. Collect `empty`, `loaded` and any
required `additional` legs separately. Addresses must first be converted to
verified coordinates; geocoding is not connected.

```bash
python data/pricing/collect_route.py data/pricing/live/route_request.json --dry-run
python data/pricing/collect_route.py data/pricing/live/route_request.json
```

The preview makes no API request. Results are saved separately under `live/routes/`
and require review. Duration excludes live traffic; toll prices are not collected.
The collector currently supports non-hazardous freight only.

## Prototype settings

Defaults: **6 MPG, $1.50/mile excluding fuel, 40,000 lb usable payload, 20% markup
on cost and a $150 shared-LTL minimum before markup**. These come from page 4 of
[the team's pricing document](../../docs/ShipQuote_RFQ_Inputs_and_LTL_Pricing_Updated.pdf).
They are editable assumptions, not verified company costs or truck specifications.
Diesel and distances come from the APIs. Shipment details, equipment availability
and applicable extra fees still need to be supplied; unknown fees are not zero.
