"""
finamt.tax.eur
~~~~~~~~~~~~~~
Einnahmen-Überschuss-Rechnung (EÜR) — German income-surplus statement.

Applicable to:
  - Sole traders (Einzelunternehmer)
  - Freelancers (Freiberufler)
  - Partnerships (Personengesellschaften) below the bookkeeping threshold
  - NOT for GmbH / UG — those require a Bilanz (double-entry)

Legal basis: § 4 Abs. 3 EStG
Form:        Anlage EÜR (annual attachment to the Einkommensteuererklärung)

Cash principle (Zufluss-/Abfluss-Prinzip, § 11 EStG):
  Revenue is recognised when received, expenses when paid.
  This module trusts that ``receipt_date`` reflects the payment date.

Line identifiers
----------------
Every figure is booked on a line of the Anlage EÜR.  Lines are identified by the
ERiC element id of the ``EUER`` data type (e.g. ``E6000401``) — the ids are taken
from the ERiC schema documentation (``E77-2025``), so the report can later be
turned into an ELSTER XML document without a second mapping step.  The printed
form's *Zeilennummern* are not part of that schema and are deliberately not
guessed here.

How the numbers are built
-------------------------
* **VAT is part of the EÜR.**  A Regelbesteuerer books received output VAT as a
  Betriebseinnahme (``E6000601``) and paid input VAT as a Betriebsausgabe
  (``E6005001``); VAT refunds / payments to the Finanzamt are booked as
  ``E6000701`` / ``E6005101``.  The net effect over time is neutral — only the
  VAT *timing* shifts the profit.
* **Kleinunternehmer (§ 19 UStG)** charge no VAT and cannot claim input VAT:
  all revenue is booked gross on ``E6000101``, expenses are booked gross.
* **Private use** (``private_use_share``): only the business share of an expense
  is deducted.
* **Anlagevermögen:** equipment up to 800 € (net) is a GWG and deducted in the
  year of purchase (§ 6 Abs. 2 EStG).  Computer hardware/software has a useful
  life of one year (BMF-Schreiben vom 22.02.2022) and is written off
  immediately.  Other equipment is depreciated linearly, month-accurate, over an
  *assumed* useful life — verify against the AfA-Tabelle.
* **Foreign currency:** receipts in another currency are converted to EUR with
  the rate of the receipt date (``fx_rate`` callable, see
  :func:`finamt.tax.fx.eur_rate`) and listed under ``converted``.  Without a
  rate they are listed under ``excluded`` (``fx_rate_unavailable``).
* **Not part of the profit:** income tax, trade tax, donations, health
  insurance and shareholder loans are listed under ``excluded``; owner
  withdrawals / contributions are shown as memo lines (``Entnahmen`` /
  ``Einlagen``).

DISCLAIMER:
  The category mapping is provided for guidance only.  Always verify against the
  current official Anlage EÜR form and consult a tax advisor (Steuerberater)
  before filing.

Usage::

    from finamt.storage import get_repository
    from finamt.tax.eur import generate_eur
    from finamt.tax.fx import eur_rate

    with get_repository() as repo:
        receipts = list(repo.list_all())          # prior years feed the AfA
    report = generate_eur(receipts, 2025, fx_rate=eur_rate)
    print(report.summary())
    report.to_json("eur_2025.json")
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from ..models import ReceiptData

_ZERO = Decimal("0")
_TWO = Decimal("0.01")

#: ``(currency, date) -> EUR per 1 unit`` (``None`` when no rate is available).
FxRate = Callable[[str, date], "Decimal | float | None"]

#: Upper limit (net) for a geringwertiges Wirtschaftsgut — § 6 Abs. 2 EStG.
GWG_LIMIT = Decimal("800.00")

#: Share of Bewirtungsaufwendungen that is deductible — § 4 Abs. 5 Nr. 2 EStG.
BEWIRTUNG_DEDUCTIBLE = Decimal("0.70")

#: Assumed useful life (years) per ``equipment`` subcategory. Assumptions, not
#: official AfA-Tabelle values — surfaced to the user as a warning.
ASSUMED_USEFUL_LIFE_YEARS: dict[str, int] = {
    "computer": 1,  # BMF 22.02.2022: Computerhardware / Software → 1 Jahr
    "furniture": 13,
    "machinery": 10,
    "tools": 5,
}
DEFAULT_USEFUL_LIFE_YEARS = 5


def _r(d: Decimal) -> Decimal:
    return d.quantize(_TWO, rounding=ROUND_HALF_UP)


def _to_date(dt: date | datetime) -> date:
    return dt.date() if isinstance(dt, datetime) else dt


# ---------------------------------------------------------------------------
# Anlage EÜR line catalogue (ERiC data type EUER, form year 2025)
# ---------------------------------------------------------------------------

EINNAHMEN = "einnahmen"
AUSGABEN = "ausgaben"
MEMO = "memo"


@dataclass(frozen=True)
class EURField:
    """One line of the Anlage EÜR."""

    field_id: str  # ERiC element id
    section: str  # einnahmen | ausgaben | memo
    label: str
    note: str | None = None


_FIELD_DEFS: tuple[EURField, ...] = (
    # --- Betriebseinnahmen -------------------------------------------------
    EURField(
        "E6000101",
        EINNAHMEN,
        "Betriebseinnahmen als Kleinunternehmer (§ 19 Abs. 1 UStG)",
    ),
    EURField(
        "E6000401",
        EINNAHMEN,
        "Umsatzsteuerpflichtige Betriebseinnahmen",
        "Netto, ohne Umsatzsteuer.",
    ),
    EURField(
        "E6000501",
        EINNAHMEN,
        "Umsatzsteuerfreie / nicht steuerbare Betriebseinnahmen",
    ),
    EURField(
        "E6000601",
        EINNAHMEN,
        "Vereinnahmte Umsatzsteuer",
        "Die auf Ausgangsrechnungen ausgewiesene Umsatzsteuer ist Betriebseinnahme.",
    ),
    EURField(
        "E6000701",
        EINNAHMEN,
        "Vom Finanzamt erstattete Umsatzsteuer",
    ),
    EURField(
        "E6000801",
        EINNAHMEN,
        "Veräußerung oder Entnahme von Anlagevermögen",
    ),
    # --- Betriebsausgaben --------------------------------------------------
    EURField("E6001601", AUSGABEN, "Waren, Rohstoffe und Hilfsstoffe einschließlich Nebenkosten"),
    EURField("E6001701", AUSGABEN, "Bezogene Fremdleistungen"),
    EURField(
        "E6002101",
        AUSGABEN,
        "AfA auf bewegliche Wirtschaftsgüter",
        "Nutzungsdauern sind Annahmen — mit der AfA-Tabelle abgleichen.",
    ),
    EURField(
        "E6002301",
        AUSGABEN,
        "Aufwendungen für geringwertige Wirtschaftsgüter (§ 6 Abs. 2 EStG)",
        "Anschaffungskosten bis 800 € netto.",
    ),
    EURField("E6003201", AUSGABEN, "Miete / Pacht für Geschäftsräume"),
    EURField(
        "E6003301",
        AUSGABEN,
        "Sonstige Aufwendungen für betrieblich genutzte Grundstücke",
    ),
    EURField("E6003901", AUSGABEN, "Aufwendungen für Telekommunikation"),
    EURField(
        "E6004001",
        AUSGABEN,
        "Geschenke",
        "Nur bis 50 € netto je Empfänger und Jahr abziehbar (§ 4 Abs. 5 Nr. 1 EStG).",
    ),
    EURField("E6004003", AUSGABEN, "Fortbildungskosten (ohne Reisekosten)"),
    EURField("E6004004", AUSGABEN, "Übernachtungs- und Reisenebenkosten bei Geschäftsreisen"),
    EURField(
        "E6004101",
        AUSGABEN,
        "Bewirtungsaufwendungen (70 % abziehbar)",
        "Nur 70 % der Aufwendungen sind abziehbar (§ 4 Abs. 5 Nr. 2 EStG).",
    ),
    EURField("E6004303", AUSGABEN, "Übrige Schuldzinsen"),
    EURField(
        "E6004402",
        AUSGABEN,
        "Beiträge, Gebühren, Abgaben und Versicherungen (ohne Gebäude und Kfz)",
    ),
    EURField("E6004405", AUSGABEN, "Laufende EDV-Kosten"),
    EURField("E6004408", AUSGABEN, "Arbeitsmittel (z. B. Bürobedarf, Porto, Fachliteratur)"),
    EURField("E6004411", AUSGABEN, "Kosten für Abfallbeseitigung und Entsorgung"),
    EURField("E6004501", AUSGABEN, "Werbekosten"),
    EURField("E6004801", AUSGABEN, "Kosten für Rechts- und Steuerberatung, Buchführung"),
    EURField("E6004901", AUSGABEN, "Übrige unbeschränkt abziehbare Betriebsausgaben"),
    EURField("E6005001", AUSGABEN, "Gezahlte und nach § 15 UStG abziehbare Vorsteuerbeträge"),
    EURField("E6005002", AUSGABEN, "Verpflegungsmehraufwendungen"),
    EURField("E6005101", AUSGABEN, "An das Finanzamt gezahlte und ggf. verrechnete Umsatzsteuer"),
    EURField("E6005801", AUSGABEN, "Kfz — Leasingkosten"),
    EURField("E6005903", AUSGABEN, "Kfz — Steuern, Versicherungen und Maut"),
    EURField(
        "E6006003",
        AUSGABEN,
        "Sonstige tatsächliche Fahrtkosten (z. B. Kfz-Betriebskosten, Bahn, Flug)",
    ),
    # --- Memo (not part of the profit) -------------------------------------
    EURField("E6006601", MEMO, "Entnahmen einschließlich Sach-, Leistungs- und Nutzungsentnahmen"),
    EURField("E6006701", MEMO, "Einlagen einschließlich Sach-, Leistungs- und Nutzungseinlagen"),
)

FIELDS: dict[str, EURField] = {f.field_id: f for f in _FIELD_DEFS}
_FIELD_ORDER: dict[str, int] = {f.field_id: i for i, f in enumerate(_FIELD_DEFS)}

# ---------------------------------------------------------------------------
# Mapping: receipt category / subcategory → expense line
# ---------------------------------------------------------------------------

_EXPENSE_BY_CATEGORY: dict[str, str] = {
    "material": "E6001601",
    "products": "E6001601",
    "services": "E6001701",
    "software": "E6004405",
    "licensing": "E6004901",
    "telecommunication": "E6003901",
    "travel": "E6004004",
    "car": "E6006003",
    "education": "E6004003",
    "utilities": "E6003301",
    "insurance": "E6004402",
    "financial": "E6004901",
    "office": "E6004408",
    "marketing": "E6004501",
    "public_fees": "E6004402",
    "other": "E6004901",
}

_EXPENSE_BY_SUBCATEGORY: dict[tuple[str, str], str] = {
    ("services", "legal"): "E6004801",
    ("services", "accounting"): "E6004801",
    ("services", "notary"): "E6004801",
    ("licensing", "software_licenses"): "E6004405",
    ("travel", "transport"): "E6006003",
    ("travel", "per_diem"): "E6005002",
    ("travel", "meals"): "E6004101",
    ("car", "insurance"): "E6005903",
    ("car", "leasing"): "E6005801",
    ("education", "books"): "E6004408",
    ("utilities", "waste"): "E6004411",
    ("insurance", "vehicle"): "E6005903",
    ("insurance", "property"): "E6003301",
    ("financial", "interest"): "E6004303",
    ("financial", "loan_costs"): "E6004303",
    ("office", "rent"): "E6003201",
    ("office", "coworking"): "E6003201",
    ("office", "storage"): "E6003201",
    ("office", "cleaning"): "E6003301",
    ("office", "security"): "E6003301",
    ("marketing", "gifts"): "E6004001",
    ("other", "membership_fees"): "E6004402",
}

#: (category, subcategory | None) → reason why the receipt is not a Betriebsausgabe.
#: ``None`` as subcategory matches the whole category.
_NOT_DEDUCTIBLE: dict[tuple[str, str | None], str] = {
    ("donations", None): "donation",
    ("insurance", "health"): "private_insurance",
}

#: Excluded reasons used for tax_settlement / capital_movement receipts.
_REASON_FX_UNAVAILABLE = "fx_rate_unavailable"
_REASON_INCOME_TAX = "income_tax"
_REASON_TRADE_TAX = "trade_tax"
_REASON_OTHER_TAX = "other_tax"
_REASON_CAPITAL = "capital_other"


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class EUREntry:
    """One receipt's contribution to a line."""

    receipt_id: str
    date: str  # ISO
    vendor: str | None
    category: str
    subcategory: str | None
    amount: Decimal
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "receipt_id": self.receipt_id,
            "date": self.date,
            "vendor": self.vendor,
            "category": self.category,
            "subcategory": self.subcategory,
            "amount": str(self.amount),
            "note": self.note,
        }


@dataclass
class EURLinie:
    """Aggregated amount on one Anlage EÜR line."""

    field_id: str
    label: str
    section: str = AUSGABEN
    amount: Decimal = field(default_factory=Decimal)
    count: int = 0
    note: str | None = None
    entries: list[EUREntry] = field(default_factory=list)

    def add(self, entry: EUREntry) -> None:
        self.amount += entry.amount
        self.count += 1
        self.entries.append(entry)

    def to_dict(self) -> dict:
        return {
            "field_id": self.field_id,
            "label": self.label,
            "section": self.section,
            "note": self.note,
            "amount": str(self.amount),
            "count": self.count,
            "entries": [e.to_dict() for e in self.entries],
        }


@dataclass
class EURExcluded:
    """A receipt that is deliberately not part of the profit calculation."""

    reason: str
    receipt_id: str
    date: str
    vendor: str | None
    category: str
    subcategory: str | None
    amount: Decimal
    currency: str = "EUR"

    def to_dict(self) -> dict:
        return {
            "reason": self.reason,
            "receipt_id": self.receipt_id,
            "date": self.date,
            "vendor": self.vendor,
            "category": self.category,
            "subcategory": self.subcategory,
            "amount": str(self.amount),
            "currency": self.currency,
        }


@dataclass
class EURConverted:
    """A foreign-currency receipt converted to EUR with the rate of its date."""

    receipt_id: str
    date: str
    vendor: str | None
    currency: str
    amount: Decimal  # original currency
    rate: Decimal  # EUR per 1 unit of ``currency``
    amount_eur: Decimal

    def to_dict(self) -> dict:
        return {
            "receipt_id": self.receipt_id,
            "date": self.date,
            "vendor": self.vendor,
            "currency": self.currency,
            "amount": str(self.amount),
            "rate": str(self.rate),
            "amount_eur": str(self.amount_eur),
        }


@dataclass
class EURAsset:
    """A depreciable asset (> GWG limit) — basis for the Anlage AVEÜR."""

    receipt_id: str
    date: str
    vendor: str | None
    subcategory: str | None
    cost: Decimal
    useful_life_years: int
    afa_year: Decimal
    afa_before: Decimal  # cumulative AfA of earlier years
    book_value_end: Decimal

    def to_dict(self) -> dict:
        return {
            "receipt_id": self.receipt_id,
            "date": self.date,
            "vendor": self.vendor,
            "subcategory": self.subcategory,
            "cost": str(self.cost),
            "useful_life_years": self.useful_life_years,
            "afa_year": str(self.afa_year),
            "afa_before": str(self.afa_before),
            "book_value_end": str(self.book_value_end),
        }


# ---------------------------------------------------------------------------
# EÜR Report
# ---------------------------------------------------------------------------


@dataclass
class EURReport:
    """
    Einnahmen-Überschuss-Rechnung for one fiscal year.

    ``gewinn > 0``  → profit (taxable)
    ``gewinn < 0``  → loss (deductible against other income)
    """

    year: int
    kleinunternehmer: bool = False
    einnahmen_lines: dict[str, EURLinie] = field(default_factory=dict)
    ausgaben_lines: dict[str, EURLinie] = field(default_factory=dict)
    memo_lines: dict[str, EURLinie] = field(default_factory=dict)
    excluded: list[EURExcluded] = field(default_factory=list)
    assets: list[EURAsset] = field(default_factory=list)
    converted: list[EURConverted] = field(default_factory=list)
    skipped_count: int = 0

    # ------------------------------------------------------------------
    # Line access
    # ------------------------------------------------------------------

    def _bucket(self, section: str) -> dict[str, EURLinie]:
        return {
            EINNAHMEN: self.einnahmen_lines,
            AUSGABEN: self.ausgaben_lines,
            MEMO: self.memo_lines,
        }[section]

    def line(self, field_id: str) -> EURLinie:
        """Return (creating on first use) the line for *field_id*."""
        f = FIELDS[field_id]
        bucket = self._bucket(f.section)
        if field_id not in bucket:
            bucket[field_id] = EURLinie(
                field_id=field_id, label=f.label, section=f.section, note=f.note
            )
        return bucket[field_id]

    @staticmethod
    def _ordered(lines: dict[str, EURLinie]) -> list[EURLinie]:
        return sorted(lines.values(), key=lambda ln: _FIELD_ORDER[ln.field_id])

    # ------------------------------------------------------------------
    # Aggregated totals
    # ------------------------------------------------------------------

    @property
    def total_einnahmen(self) -> Decimal:
        """Summe Betriebseinnahmen (including received output VAT)."""
        return _r(sum((ln.amount for ln in self.einnahmen_lines.values()), _ZERO))

    @property
    def total_ausgaben(self) -> Decimal:
        """Summe Betriebsausgaben (including paid input VAT)."""
        return _r(sum((ln.amount for ln in self.ausgaben_lines.values()), _ZERO))

    @property
    def gewinn(self) -> Decimal:
        """Betriebsgewinn / -verlust (§ 4 Abs. 3 EStG) = Einnahmen − Ausgaben."""
        return _r(self.total_einnahmen - self.total_ausgaben)

    def field_totals(self) -> dict[str, Decimal]:
        """Amount per ERiC element id — input for the ELSTER XML."""
        out: dict[str, Decimal] = {}
        for bucket in (self.einnahmen_lines, self.ausgaben_lines, self.memo_lines):
            for fid, ln in bucket.items():
                out[fid] = _r(ln.amount)
        return dict(sorted(out.items(), key=lambda kv: _FIELD_ORDER[kv[0]]))

    def warnings(self) -> list[dict]:
        """Machine-readable hints for the user: ``[{"code": ..., "count": n}]``."""
        out: list[dict] = []

        def add(code: str, count: int) -> None:
            if count:
                out.append({"code": code, "count": count})

        def count_of(fid: str) -> int:
            ln = self.ausgaben_lines.get(fid)
            return ln.count if ln else 0

        add(
            "fx_unavailable",
            sum(1 for x in self.excluded if x.reason == _REASON_FX_UNAVAILABLE),
        )
        add("fx_converted", len(self.converted))
        add("skipped", self.skipped_count)
        add("afa_assumed", sum(1 for a in self.assets if a.useful_life_years > 1))
        add("bewirtung", count_of("E6004101"))
        add("geschenke", count_of("E6004001"))
        return out

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "year": self.year,
            "kleinunternehmer": self.kleinunternehmer,
            "skipped_count": self.skipped_count,
            "total_einnahmen": str(self.total_einnahmen),
            "total_ausgaben": str(self.total_ausgaben),
            "gewinn": str(self.gewinn),
            "field_totals": {k: str(v) for k, v in self.field_totals().items()},
            "einnahmen": [ln.to_dict() for ln in self._ordered(self.einnahmen_lines)],
            "ausgaben": [ln.to_dict() for ln in self._ordered(self.ausgaben_lines)],
            "memo": [ln.to_dict() for ln in self._ordered(self.memo_lines)],
            "excluded": [x.to_dict() for x in self.excluded],
            "assets": [a.to_dict() for a in self.assets],
            "converted": [c.to_dict() for c in self.converted],
            "warnings": self.warnings(),
        }

    def to_json(self, path: str | Path | None = None) -> str:
        raw = json.dumps(self.to_dict(), indent=2, ensure_ascii=False)
        if path:
            Path(path).write_text(raw, encoding="utf-8")
        return raw

    def summary(self) -> str:
        W = 72
        div = "─" * W

        def row(label: str, amount: Decimal, fid: str = "") -> str:
            return f"  {fid:<9} {label[:44]:<44} {amount:>12.2f} EUR"

        lines = [
            "=" * W,
            f"  Einnahmen-Überschuss-Rechnung — {self.year}",
            "  (§ 4 Abs. 3 EStG)" + ("  ·  Kleinunternehmer" if self.kleinunternehmer else ""),
            "=" * W,
            "  BETRIEBSEINNAHMEN",
            div,
        ]
        for ln in self._ordered(self.einnahmen_lines):
            lines.append(row(f"{ln.label} ({ln.count})", ln.amount, ln.field_id))
        lines += [
            row("Summe Betriebseinnahmen", self.total_einnahmen),
            div,
            "  BETRIEBSAUSGABEN",
            div,
        ]
        for ln in self._ordered(self.ausgaben_lines):
            lines.append(row(f"{ln.label} ({ln.count})", ln.amount, ln.field_id))
        lines += [
            row("Summe Betriebsausgaben", self.total_ausgaben),
            "═" * W,
            row("GEWINN" if self.gewinn >= 0 else "VERLUST", self.gewinn),
            "=" * W,
        ]
        for ln in self._ordered(self.memo_lines):
            lines.append(row(f"{ln.label} ({ln.count})", ln.amount, ln.field_id))
        lines += [
            "  ⚠  Zuordnungen sind Richtwerte — vor Abgabe mit dem aktuellen",
            "     Anlage-EÜR-Formular und dem Steuerberater abgleichen.",
            "=" * W,
        ]
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _business_amounts(r: ReceiptData) -> tuple[Decimal, Decimal, Decimal]:
    """Return ``(net, vat, gross)`` of the business share of *r*."""
    share = Decimal("1") - Decimal(str(r.private_use_share or 0))
    gross = _r((r.total_amount or _ZERO) * share)
    net, vat = r.business_net, r.business_vat
    if net is None or vat is None:
        # No usable VAT information: treat the whole amount as net.
        return gross, _ZERO, gross
    return _r(net), _r(vat), gross


def _useful_life(subcategory: str | None) -> int:
    return ASSUMED_USEFUL_LIFE_YEARS.get(subcategory or "", DEFAULT_USEFUL_LIFE_YEARS)


def _afa_cumulative(cost: Decimal, start: date, life_years: int, through_year: int) -> Decimal:
    """Linear, month-accurate AfA accumulated up to the end of *through_year*."""
    total_months = life_years * 12
    start_idx = start.year * 12 + start.month - 1  # month of acquisition counts fully
    elapsed = max(0, min(total_months, (through_year + 1) * 12 - start_idx))
    return _r(cost * Decimal(elapsed) / Decimal(total_months))


def _expense_field(category: str, subcategory: str | None) -> str:
    if subcategory:
        hit = _EXPENSE_BY_SUBCATEGORY.get((category, subcategory))
        if hit:
            return hit
    return _EXPENSE_BY_CATEGORY.get(category, "E6004901")


def _not_deductible_reason(category: str, subcategory: str | None) -> str | None:
    return _NOT_DEDUCTIBLE.get((category, subcategory)) or _NOT_DEDUCTIBLE.get((category, None))


# ---------------------------------------------------------------------------
# Generator
# ---------------------------------------------------------------------------


def generate_eur(
    receipts: Iterable[ReceiptData],
    year: int,
    *,
    kleinunternehmer: bool = False,
    fx_rate: FxRate | None = None,
) -> EURReport:
    """
    Compute the EÜR figures for the calendar year *year*.

    Pass **all** receipts of the project, not only those of *year*: equipment
    bought in earlier years is still depreciated in *year*.  Receipts of other
    years never contribute to the cash-based figures.

    Skipped (``skipped_count``): receipts without a date, or of *year* without
    an amount.
    Excluded (``excluded``): receipts that are valid but not part of the profit,
    e.g. income tax, donations, foreign-currency receipts without a rate.

    ``fx_rate(currency, on_date)`` returns the EUR value of one unit of
    *currency* on the receipt date (or ``None``).  Foreign-currency receipts are
    converted with it and listed under ``converted``; without ``fx_rate`` (or
    without a rate) they are excluded.

    ``kleinunternehmer=True`` books everything gross: no VAT lines, expenses
    include the VAT that cannot be reclaimed.
    """
    report = EURReport(year=year, kleinunternehmer=kleinunternehmer)

    for r in receipts:
        if r.receipt_date is None:
            report.skipped_count += 1
            continue
        d = _to_date(r.receipt_date)
        if d.year > year:
            continue

        category = str(r.category) if r.category else "other"
        sub = (r.subcategory or "").strip() or None
        currency = (getattr(r, "currency", None) or "EUR").upper()
        in_year = d.year == year

        if not r.total_amount:
            if in_year:
                report.skipped_count += 1
            continue

        is_prior_asset = (not in_year) and r.is_purchase and category == "equipment"
        if not in_year and not is_prior_asset:
            # Only depreciable assets of earlier years matter.
            continue

        if currency != "EUR":
            converted = _convert_to_eur(r, d, currency, fx_rate)
            if converted is None:
                _exclude(report, r, d, category, sub, _REASON_FX_UNAVAILABLE, currency)
                continue
            r, record = converted
            report.converted.append(record)

        if is_prior_asset:
            _book_asset(report, r, d, sub, kleinunternehmer)
            continue

        if category == "tax_settlement":
            _book_tax_settlement(report, r, d, sub)
        elif category == "capital_movement":
            _book_capital_movement(report, r, d, sub)
        elif r.is_purchase:
            _book_purchase(report, r, d, category, sub, kleinunternehmer)
        else:
            _book_sale(report, r, d, category, sub, kleinunternehmer)

    _finalise(report)
    return report


# ---------------------------------------------------------------------------
# Booking helpers
# ---------------------------------------------------------------------------


def _convert_to_eur(
    r: ReceiptData, d: date, currency: str, fx_rate: FxRate | None
) -> tuple[ReceiptData, EURConverted] | None:
    """Return a EUR copy of *r* (rate of the receipt date) and its record, or ``None``."""
    if fx_rate is None:
        return None
    try:
        raw = fx_rate(currency, d)
        rate = Decimal(str(raw)) if raw is not None else None
    except Exception:
        return None
    if rate is None or rate <= 0:
        return None

    original = r.total_amount or _ZERO
    c = copy.copy(r)
    c.total_amount = _r(original * rate)
    c.vat_amount = _r(r.vat_amount * rate) if r.vat_amount is not None else None
    c.einfuhr_vat = _r(r.einfuhr_vat * rate) if r.einfuhr_vat is not None else None
    c.currency = "EUR"
    # Shown on every entry booked from this receipt (see _entry).
    c._fx_note = f"{currency} {_r(original)} @ {rate.normalize():f}"  # type: ignore[attr-defined]
    record = EURConverted(
        receipt_id=r.id,
        date=d.isoformat(),
        vendor=r.vendor,
        currency=currency,
        amount=_r(original),
        rate=rate,
        amount_eur=c.total_amount,
    )
    return c, record


def _entry(
    r: ReceiptData, d: date, category: str, sub: str | None, amount: Decimal, note: str = ""
) -> EUREntry:
    fx_note = getattr(r, "_fx_note", "")
    return EUREntry(
        receipt_id=r.id,
        date=d.isoformat(),
        vendor=r.vendor,
        category=category,
        subcategory=sub,
        amount=_r(amount),
        note=" · ".join(x for x in (note, fx_note) if x),
    )


def _exclude(
    report: EURReport,
    r: ReceiptData,
    d: date,
    category: str,
    sub: str | None,
    reason: str,
    currency: str = "EUR",
) -> None:
    report.excluded.append(
        EURExcluded(
            reason=reason,
            receipt_id=r.id,
            date=d.isoformat(),
            vendor=r.vendor,
            category=category,
            subcategory=sub,
            amount=_r(r.total_amount or _ZERO),
            currency=currency,
        )
    )


def _book_sale(
    report: EURReport,
    r: ReceiptData,
    d: date,
    category: str,
    sub: str | None,
    kleinunternehmer: bool,
) -> None:
    net, vat, gross = _business_amounts(r)

    if kleinunternehmer:
        target = "E6000801" if category in ("equipment", "car") else "E6000101"
        report.line(target).add(_entry(r, d, category, sub, gross))
        return

    if category in ("equipment", "car"):
        target = "E6000801"
    elif (r.vat_percentage or _ZERO) > 0 or vat > 0:
        target = "E6000401"
    else:
        target = "E6000501"

    report.line(target).add(_entry(r, d, category, sub, net))
    if vat:
        report.line("E6000601").add(_entry(r, d, category, sub, vat))


def _book_purchase(
    report: EURReport,
    r: ReceiptData,
    d: date,
    category: str,
    sub: str | None,
    kleinunternehmer: bool,
) -> None:
    reason = _not_deductible_reason(category, sub)
    if reason:
        _exclude(report, r, d, category, sub, reason)
        return

    if category == "equipment":
        _book_asset(report, r, d, sub, kleinunternehmer)
        return

    net, vat, gross = _business_amounts(r)
    einfuhr = _r(r.einfuhr_vat or _ZERO)

    if kleinunternehmer:
        cost, input_vat = gross + einfuhr, _ZERO
    else:
        cost, input_vat = net, vat + einfuhr

    target = _expense_field(category, sub)
    note = ""
    if target == "E6004101":  # Bewirtung: only 70 % deductible
        cost = _r(cost * BEWIRTUNG_DEDUCTIBLE)
        note = "70 %"
    report.line(target).add(_entry(r, d, category, sub, cost, note))
    if input_vat:
        report.line("E6005001").add(_entry(r, d, category, sub, input_vat))


def _book_asset(
    report: EURReport,
    r: ReceiptData,
    d: date,
    sub: str | None,
    kleinunternehmer: bool,
) -> None:
    """Equipment purchase made in ``d.year`` ≤ report year: GWG, immediate write-off or linear AfA."""
    net, vat, gross = _business_amounts(r)
    einfuhr = _r(r.einfuhr_vat or _ZERO)
    year = report.year
    in_year = d.year == year

    if kleinunternehmer:
        cost, input_vat = gross + einfuhr, _ZERO
    else:
        cost, input_vat = net, vat + einfuhr

    # Input VAT is a cash outflow of the purchase year, independent of the AfA.
    if in_year and input_vat:
        report.line("E6005001").add(_entry(r, d, "equipment", sub, input_vat))

    if cost <= GWG_LIMIT:
        if in_year:
            report.line("E6002301").add(_entry(r, d, "equipment", sub, cost, "GWG"))
        return

    life = _useful_life(sub)
    if life == 1:
        before = _ZERO if in_year else cost
        afa_year = cost if in_year else _ZERO
    else:
        before = _afa_cumulative(cost, d, life, year - 1)
        afa_year = _afa_cumulative(cost, d, life, year) - before

    if afa_year > 0:
        report.line("E6002101").add(_entry(r, d, "equipment", sub, afa_year, f"AfA {life} J."))
    if in_year or afa_year > 0:
        report.assets.append(
            EURAsset(
                receipt_id=r.id,
                date=d.isoformat(),
                vendor=r.vendor,
                subcategory=sub,
                cost=cost,
                useful_life_years=life,
                afa_year=afa_year,
                afa_before=before,
                book_value_end=_r(cost - before - afa_year),
            )
        )


def _book_tax_settlement(report: EURReport, r: ReceiptData, d: date, sub: str | None) -> None:
    amount = abs(_r(r.total_amount or _ZERO))
    if sub == "vat_refund":
        report.line("E6000701").add(_entry(r, d, "tax_settlement", sub, amount))
    elif sub == "vat_payment":
        report.line("E6005101").add(_entry(r, d, "tax_settlement", sub, amount))
    elif sub == "income_tax":
        _exclude(report, r, d, "tax_settlement", sub, _REASON_INCOME_TAX)
    elif sub == "trade_tax":
        _exclude(report, r, d, "tax_settlement", sub, _REASON_TRADE_TAX)
    else:
        _exclude(report, r, d, "tax_settlement", sub, _REASON_OTHER_TAX)


def _book_capital_movement(report: EURReport, r: ReceiptData, d: date, sub: str | None) -> None:
    amount = abs(_r(r.total_amount or _ZERO))
    if sub == "withdrawal":
        report.line("E6006601").add(_entry(r, d, "capital_movement", sub, amount))
    elif sub == "owner_equity":
        report.line("E6006701").add(_entry(r, d, "capital_movement", sub, amount))
    else:
        _exclude(report, r, d, "capital_movement", sub, _REASON_CAPITAL)


def _finalise(report: EURReport) -> None:
    """Round all aggregates and sort entries chronologically."""
    for bucket in (report.einnahmen_lines, report.ausgaben_lines, report.memo_lines):
        for ln in bucket.values():
            ln.amount = _r(ln.amount)
            ln.entries.sort(key=lambda e: (e.date, e.receipt_id))
    report.excluded.sort(key=lambda x: (x.date, x.receipt_id))
    report.assets.sort(key=lambda a: (a.date, a.receipt_id))
    report.converted.sort(key=lambda c: (c.date, c.receipt_id))
