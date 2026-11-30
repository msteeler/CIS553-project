from datetime import datetime
import json
from zoneinfo import ZoneInfo

from web.pricing import budget_references


NOW = datetime(2026, 11, 30, 12, tzinfo=ZoneInfo('America/Detroit'))


def write_snapshot(directory, price='3.789'):
    path = directory / 'live/diesel.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        'source_id': 'EIA_DIESEL', 'unit': 'USD/US_gal', 'role': 'retail_fuel_benchmark',
        'snapshot_id': 'eia-2026-11-24', 'observation_date': '2026-11-24',
        'retrieved_at': '2026-11-25T09:00:00-05:00',
        'values': {'US': price, 'MIDWEST_PADD2': '3.65'},
    }), encoding='utf-8')


def test_valid_snapshot_is_ready_with_revision(tmp_path):
    write_snapshot(tmp_path)

    result = budget_references(tmp_path, now=NOW)

    assert result['status'] == 'ready'
    assert result['issues'] == []
    assert result['diesel']['price_usd_per_us_gal'] == '3.789'
    assert len(result['revision']) == 64


def test_missing_snapshot_is_unavailable(tmp_path):
    result = budget_references(tmp_path, now=NOW)

    assert result == {'status': 'unavailable', 'diesel': None,
                      'issues': ['Load a current U.S. fuel price to continue.']}


def test_stale_snapshot_is_unavailable(tmp_path):
    write_snapshot(tmp_path)

    result = budget_references(tmp_path, now=datetime(2027, 1, 30, tzinfo=ZoneInfo('America/Detroit')))

    assert result['status'] == 'unavailable'
    assert 'revision' not in result


def test_revision_changes_with_price(tmp_path):
    write_snapshot(tmp_path, '3.789')
    first = budget_references(tmp_path, now=NOW)['revision']
    write_snapshot(tmp_path, '3.900')

    assert budget_references(tmp_path, now=NOW)['revision'] != first
    assert budget_references(tmp_path, now=NOW)['revision'] == budget_references(tmp_path, now=NOW)['revision']
