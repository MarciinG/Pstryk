"""Testy parsowania odpowiedzi API."""

from custom_components.pstryk_ems.api import parse_pricing

from .helpers import T0, api_payload


def test_parse_pricing():
    result = parse_pricing(api_payload([0.4, 1.2, None]))
    assert len(result) == 3
    assert result[0].start == T0
    assert result[0].buy == 0.4 and result[0].is_cheap
    assert result[1].is_expensive and result[1].sell == 0.48
    assert result[2].buy is None


def test_parse_handles_strings_and_garbage():
    payload = {"frames": [
        {"start": "2026-12-01T00:00:00Z", "end": "2026-12-01T01:00:00Z",
         "metrics": {"pricing": {"price_gross": "0,55"}}},
        {"bad": 1},
    ]}
    result = parse_pricing(payload)
    assert len(result) == 1 and result[0].buy == 0.55
    assert parse_pricing({}) == []
