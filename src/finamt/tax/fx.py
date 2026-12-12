"""
finamt.tax.fx
~~~~~~~~~~~~~
Historical currency → EUR rates (ECB reference rates via Frankfurter).

The rate of the receipt date is used.  On days without a fixing (weekends,
bank holidays) Frankfurter returns the rate of the preceding business day.

Only successful lookups are cached, so a temporary network failure does not
stick for the lifetime of the process.
"""

from __future__ import annotations

import json
import threading
import urllib.request
from datetime import date
from decimal import Decimal

_FRANKFURTER = "https://api.frankfurter.dev/v1"
_TIMEOUT_S = 8

_cache: dict[tuple[str, date], Decimal] = {}
_lock = threading.Lock()


def eur_rate(currency: str, on: date) -> Decimal | None:
    """Return the EUR value of one unit of *currency* on *on*, or ``None`` if unavailable."""
    cur = (currency or "").strip().upper()
    if not cur:
        return None
    if cur == "EUR":
        return Decimal("1")

    key = (cur, on)
    with _lock:
        hit = _cache.get(key)
    if hit is not None:
        return hit

    url = f"{_FRANKFURTER}/{on.isoformat()}?from={cur}&to=EUR"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "finamt/1.0"})
        with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as resp:
            data = json.loads(resp.read())
        raw = (data.get("rates") or {}).get("EUR")
        rate = Decimal(str(raw)) if raw is not None else None
    except Exception:
        return None

    if rate is None or rate <= 0:
        return None
    with _lock:
        _cache[key] = rate
    return rate
