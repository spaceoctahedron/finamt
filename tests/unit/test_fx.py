"""
tests/unit/test_fx.py
~~~~~~~~~~~~~~~~~~~~~
Tests for finamt.tax.fx.eur_rate (network access is mocked).
"""

from __future__ import annotations

import io
import json
import urllib.request
from datetime import date
from decimal import Decimal

import pytest

from finamt.tax import fx


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def _clear_cache():
    fx._cache.clear()
    yield
    fx._cache.clear()


def _patch(monkeypatch, payload=None, exc=None):
    calls: list[str] = []

    def fake_urlopen(req, timeout=None):
        calls.append(req.full_url)
        if exc:
            raise exc
        return _Resp(json.dumps(payload).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return calls


def test_eur_is_one_without_lookup(monkeypatch):
    calls = _patch(monkeypatch, exc=AssertionError("no network expected"))
    assert fx.eur_rate("EUR", date(2025, 1, 1)) == Decimal("1")
    assert calls == []


def test_rate_uses_receipt_date(monkeypatch):
    calls = _patch(monkeypatch, {"rates": {"EUR": 0.9231}})
    assert fx.eur_rate("usd", date(2025, 3, 7)) == Decimal("0.9231")
    assert calls == ["https://api.frankfurter.dev/v1/2025-03-07?from=USD&to=EUR"]


def test_successful_lookup_is_cached(monkeypatch):
    calls = _patch(monkeypatch, {"rates": {"EUR": 0.9}})
    fx.eur_rate("USD", date(2025, 3, 7))
    fx.eur_rate("USD", date(2025, 3, 7))
    assert len(calls) == 1


def test_failure_returns_none_and_is_not_cached(monkeypatch):
    _patch(monkeypatch, exc=OSError("offline"))
    assert fx.eur_rate("USD", date(2025, 3, 7)) is None
    calls = _patch(monkeypatch, {"rates": {"EUR": 0.9}})
    assert fx.eur_rate("USD", date(2025, 3, 7)) == Decimal("0.9")
    assert len(calls) == 1


def test_missing_rate_returns_none(monkeypatch):
    _patch(monkeypatch, {"rates": {}})
    assert fx.eur_rate("XXX", date(2025, 3, 7)) is None
