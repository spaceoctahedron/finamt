"""
finamt.tax.est
~~~~~~~~~~~~~~
Einkommensteuer (ESt) — German income tax return of a natural person (form E10).

Scope of this module
--------------------
The EÜR profit (:mod:`finamt.tax.eur`) is the *Anlage S* (freelancer) / *Anlage G*
(trade) income.  On top of it the taxpayer can enter:

* employment income (Anlage N) with the withheld wage tax,
* capital income (Anlage KAP) taxed at the 25 % Abgeltungsteuer,
* rental income (Anlage V, net),
* Vorsorgeaufwendungen (§ 10 EStG), Spenden, Kirchensteuer paid (Sonderausgaben),
* außergewöhnliche Belastungen (§ 33 EStG), Entlastungsbetrag für Alleinerziehende,
* children (Kinderfreibetrag / Kindergeld, Günstigerprüfung § 31 EStG),
* Vorauszahlungen.

Only **Einzelveranlagung** (single person, Grundtabelle) is supported.  Joint
assessment (Splittingtabelle) is deliberately not part of this version.

Everything is computed with :class:`~decimal.Decimal`.  Tariff constants are kept
per assessment year in :data:`YEAR_PARAMS`; an unknown year falls back to the
newest known one and raises the warning ``tariff_year_fallback``.

DISCLAIMER:
  The calculation is a *preview*.  The Finanzamt's assessment is authoritative and
  can differ (Altersentlastungsbetrag, Verlustvortrag per year, § 35a, § 34
  Fünftelregelung, ... are not modelled).  Consult a tax advisor before filing.

Usage::

    from finamt.tax.est import ESTInput, generate_est

    inp = ESTInput(first_name="Ada", last_name="Muster", religion="none",
                   rv_beitraege=4_000, kv_beitraege=3_200, pv_beitraege=700)
    report = generate_est(gewinn=45_000, inputs=inp, year=2025)
    print(report.summary())
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields
from datetime import date, datetime
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from pathlib import Path

_ZERO = Decimal("0")
_ONE = Decimal("1")
_CENT = Decimal("0.01")

#: Länderkennzeichen with 8 % Kirchensteuer (Bayern, Baden-Württemberg); others 9 %.
KIST_8_PERCENT_STATES = frozenset({"08", "09", "28", "9"})
KIST_RATE_DEFAULT = Decimal("0.09")
KIST_RATE_8 = Decimal("0.08")

SOLI_RATE = Decimal("0.055")
SOLI_MILDERUNG = Decimal("0.119")
ABGELTUNG_RATE = Decimal("0.25")
SPARER_PAUSCHBETRAG = Decimal("1000")
SONDERAUSGABEN_PAUSCHBETRAG = Decimal("36")
SPENDEN_MAX_SHARE = Decimal("0.20")

#: Religion keys → ERiC ``Enum_Religionsschluessel`` code (E0100402).
RELIGION_CODES: dict[str, str] = {
    "none": "11",
    "rk": "03",
    "ev": "02",
    "ak": "04",
    "other": "10",
}


def _r2(d: Decimal) -> Decimal:
    return d.quantize(_CENT, rounding=ROUND_HALF_UP)


def _floor(d: Decimal) -> Decimal:
    return d.quantize(_ONE, rounding=ROUND_DOWN)


def _dec(v: object) -> Decimal:
    if isinstance(v, Decimal):
        return v
    if v is None or v == "":
        return _ZERO
    if isinstance(v, str):
        v = v.strip().replace(" ", "")
        if "," in v:
            v = v.replace(".", "").replace(",", ".")
    return Decimal(str(v))


# ---------------------------------------------------------------------------
# Year parameters
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class YearParams:
    """Tariff and allowance constants of one assessment year (§ 32a EStG et al.)."""

    grundfreibetrag: int
    zone2_end: int  # last zvE of the first progression zone
    zone3_end: int
    zone4_end: int
    y_div: int  # zvE offset of zone 2 (= grundfreibetrag)
    z_off: int  # zvE offset of zone 3
    z2: tuple[str, str]  # (a, b) in (a*y + b)*y
    z3: tuple[str, str, str]  # (a, b, c) in (a*z + b)*z + c
    z4: tuple[str, str]  # (rate, constant) rate*x - constant
    z5: tuple[str, str]
    arbeitnehmer_pauschbetrag: int
    altersvorsorge_hoechstbetrag: int
    soli_freigrenze: int
    kinderfreibetrag_both: int  # Kinderfreibetrag + BEA-Freibetrag, both parents
    kindergeld_month: int
    entlastungsbetrag_alleinerz: int
    entlastungsbetrag_je_weiteres_kind: int


YEAR_PARAMS: dict[int, YearParams] = {
    2024: YearParams(
        grundfreibetrag=11_784,
        zone2_end=17_005,
        zone3_end=66_760,
        zone4_end=277_825,
        y_div=11_784,
        z_off=17_005,
        z2=("954.80", "1400"),
        z3=("181.19", "2397", "991.21"),
        z4=("0.42", "10636.31"),
        z5=("0.45", "18971.06"),
        arbeitnehmer_pauschbetrag=1_230,
        altersvorsorge_hoechstbetrag=27_566,
        soli_freigrenze=18_130,
        kinderfreibetrag_both=6_384 + 2_928,
        kindergeld_month=250,
        entlastungsbetrag_alleinerz=4_260,
        entlastungsbetrag_je_weiteres_kind=240,
    ),
    2025: YearParams(
        grundfreibetrag=12_096,
        zone2_end=17_443,
        zone3_end=68_480,
        zone4_end=277_825,
        y_div=12_096,
        z_off=17_443,
        z2=("932.30", "1400"),
        z3=("176.64", "2397", "1015.13"),
        z4=("0.42", "10911.92"),
        z5=("0.45", "19246.67"),
        arbeitnehmer_pauschbetrag=1_230,
        altersvorsorge_hoechstbetrag=29_344,
        soli_freigrenze=19_950,
        kinderfreibetrag_both=6_672 + 2_928,
        kindergeld_month=255,
        entlastungsbetrag_alleinerz=4_260,
        entlastungsbetrag_je_weiteres_kind=240,
    ),
}


def params_for(year: int) -> tuple[YearParams, bool]:
    """Return ``(params, exact)``; *exact* is ``False`` for the fallback to the newest year."""
    if year in YEAR_PARAMS:
        return YEAR_PARAMS[year], True
    known = sorted(YEAR_PARAMS)
    return YEAR_PARAMS[known[-1] if year > known[-1] else known[0]], False


def tarif(zve: Decimal, p: YearParams) -> Decimal:
    """Einkommensteuer Grundtabelle (§ 32a Abs. 1 EStG) for a *whole-euro* zvE; result in whole euros."""
    x = _floor(max(zve, _ZERO))
    if x <= p.grundfreibetrag:
        return _ZERO
    if x <= p.zone2_end:
        y = (x - p.y_div) / Decimal(10_000)
        t = (Decimal(p.z2[0]) * y + Decimal(p.z2[1])) * y
    elif x <= p.zone3_end:
        z = (x - p.z_off) / Decimal(10_000)
        t = (Decimal(p.z3[0]) * z + Decimal(p.z3[1])) * z + Decimal(p.z3[2])
    elif x <= p.zone4_end:
        t = Decimal(p.z4[0]) * x - Decimal(p.z4[1])
    else:
        t = Decimal(p.z5[0]) * x - Decimal(p.z5[1])
    return _floor(t)


def soli_amount(est: Decimal, p: YearParams) -> Decimal:
    """Solidaritätszuschlag with Freigrenze and Milderungszone (§ 3 SolZG)."""
    if est <= p.soli_freigrenze:
        return _ZERO
    return _r2(min(est * SOLI_RATE, (est - p.soli_freigrenze) * SOLI_MILDERUNG))


# ---------------------------------------------------------------------------
# Input
# ---------------------------------------------------------------------------


@dataclass
class ESTChild:
    """A child for Kinderfreibetrag / Kindergeld.

    ``share`` is the part of the child's allowances assigned to the taxpayer:
    ``0.5`` (both parents) or ``1`` (single parent / transferred).
    """

    first_name: str = ""
    birth_date: str = ""  # TT.MM.JJJJ or ISO
    tax_id: str = ""  # 11-digit Identifikationsnummer
    months: int = 12  # months with Kindergeld claim in the year
    share: Decimal = field(default_factory=lambda: Decimal("0.5"))

    def __post_init__(self) -> None:
        self.share = _dec(self.share)
        self.months = max(0, min(12, int(self.months or 0)))

    @classmethod
    def from_dict(cls, d: dict) -> ESTChild:
        return cls(
            first_name=str(d.get("first_name") or ""),
            birth_date=str(d.get("birth_date") or ""),
            tax_id=str(d.get("tax_id") or ""),
            months=int(d.get("months") if d.get("months") not in (None, "") else 12),
            share=_dec(d.get("share") if d.get("share") not in (None, "") else "0.5"),
        )


_MONEY_FIELDS = (
    "brutto_lohn",
    "lohnsteuer",
    "lohn_soli",
    "lohn_kirchensteuer",
    "werbungskosten",
    "kap_ertraege",
    "kap_steuer_einbehalten",
    "vermietung_einnahmen",
    "vermietung_werbungskosten",
    "rv_beitraege",
    "rv_arbeitgeber",
    "kv_beitraege",
    "kv_krankengeld_anteil",
    "pv_beitraege",
    "kv_zuschuss",
    "sonstige_vorsorge",
    "spenden",
    "kirchensteuer_gezahlt",
    "kirchensteuer_erstattet",
    "agb_betrag",
    "verlustvortrag",
    "vorauszahlungen",
)

_BOOL_FIELDS = ("alleinerziehend", "kv_private")

_TEXT_FIELDS = (
    "first_name",
    "last_name",
    "tax_id",
    "birth_date",
    "profession",
    "street",
    "house_number",
    "postal_code",
    "city",
    "religion",
    "bundesland_kz",
    "iban",
    "freiber_beruf",
    "income_type",
    "steuerklasse",
)


@dataclass
class ESTInput:
    """Everything the ESt needs besides the EÜR profit.  All amounts in EUR for the year."""

    # --- Person A (Mantelbogen) -------------------------------------------------
    first_name: str = ""
    last_name: str = ""
    tax_id: str = ""  # 11-digit Identifikationsnummer
    birth_date: str = ""  # TT.MM.JJJJ or ISO
    profession: str = ""
    street: str = ""
    house_number: str = ""
    postal_code: str = ""
    city: str = ""
    religion: str = "none"  # none | rk | ev | ak | other
    bundesland_kz: str = ""  # decides 8 % / 9 % Kirchensteuer
    iban: str = ""
    # --- Anlage S / G ---------------------------------------------------------------
    freiber_beruf: str = ""  # Berufsbezeichnung für Anlage S
    income_type: str = "S"  # "S" freiberuflich | "G" gewerblich
    # --- Anlage N ---------------------------------------------------------------
    steuerklasse: str = "1"  # 1-6 as printed on the Lohnsteuerbescheinigung
    brutto_lohn: Decimal = _ZERO
    lohnsteuer: Decimal = _ZERO
    lohn_soli: Decimal = _ZERO
    lohn_kirchensteuer: Decimal = _ZERO
    werbungskosten: Decimal = _ZERO
    # --- Anlage KAP -------------------------------------------------------------
    kap_ertraege: Decimal = _ZERO
    kap_steuer_einbehalten: Decimal = _ZERO  # KapESt + Soli + KiSt already withheld
    # --- Anlage V (net, single object) ------------------------------------------------
    vermietung_einnahmen: Decimal = _ZERO
    vermietung_werbungskosten: Decimal = _ZERO
    # --- Vorsorgeaufwendungen (§ 10 EStG) -----------------------------------------------
    rv_beitraege: Decimal = _ZERO  # GRV / Basisrente, own contributions
    rv_arbeitgeber: Decimal = _ZERO  # employer share (reduces the deduction)
    kv_beitraege: Decimal = _ZERO  # Basisabsicherung Krankenversicherung
    kv_krankengeld_anteil: Decimal = _ZERO  # part of kv with Krankengeld claim (−4 %)
    pv_beitraege: Decimal = _ZERO  # Pflegeversicherung
    kv_zuschuss: Decimal = _ZERO  # refunds / Zuschüsse for KV+PV
    kv_private: bool = False  # private (PKV) instead of gesetzliche Krankenversicherung
    sonstige_vorsorge: Decimal = _ZERO  # Haftpflicht, BU, Arbeitslosen..., etc.
    # --- Sonderausgaben / außergewöhnliche Belastungen ----------------------------------
    spenden: Decimal = _ZERO
    kirchensteuer_gezahlt: Decimal = _ZERO
    kirchensteuer_erstattet: Decimal = _ZERO
    agb_betrag: Decimal = _ZERO  # außergewöhnliche Belastungen before zumutbare Belastung
    # --- Misc ---------------------------------------------------------------------
    alleinerziehend: bool = False
    verlustvortrag: Decimal = _ZERO
    vorauszahlungen: Decimal = _ZERO
    children: list[ESTChild] = field(default_factory=list)

    def __post_init__(self) -> None:
        for name in _MONEY_FIELDS:
            setattr(self, name, _dec(getattr(self, name)))
        self.children = [c if isinstance(c, ESTChild) else ESTChild.from_dict(c) for c in self.children]
        if self.religion not in RELIGION_CODES:
            self.religion = "none"
        if self.income_type not in ("S", "G"):
            self.income_type = "S"
        if str(self.steuerklasse) not in ("1", "2", "3", "4", "5", "6"):
            self.steuerklasse = "1"
        self.steuerklasse = str(self.steuerklasse)

    @classmethod
    def from_dict(cls, d: dict | None) -> ESTInput:
        d = d or {}
        kwargs: dict = {}
        for f in fields(cls):
            if f.name not in d:
                continue
            v = d[f.name]
            if f.name == "children":
                kwargs[f.name] = [ESTChild.from_dict(c) for c in (v or [])]
            elif f.name in _BOOL_FIELDS:
                kwargs[f.name] = bool(v)
            elif f.name in _TEXT_FIELDS:
                kwargs[f.name] = str(v or "")
            else:
                kwargs[f.name] = _dec(v)
        return cls(**kwargs)

    def to_dict(self) -> dict:
        out: dict = {}
        for f in fields(self):
            v = getattr(self, f.name)
            if f.name == "children":
                out[f.name] = [
                    {
                        "first_name": c.first_name,
                        "birth_date": c.birth_date,
                        "tax_id": c.tax_id,
                        "months": c.months,
                        "share": str(c.share),
                    }
                    for c in v
                ]
            elif isinstance(v, Decimal):
                out[f.name] = str(v)
            else:
                out[f.name] = v
        return out

    @property
    def kirchensteuer_rate(self) -> Decimal:
        if self.religion == "none":
            return _ZERO
        kz = (self.bundesland_kz or "").strip()
        return KIST_RATE_8 if kz in KIST_8_PERCENT_STATES else KIST_RATE_DEFAULT


def parse_date(value: str) -> date | None:
    """Parse ``TT.MM.JJJJ`` or ISO ``JJJJ-MM-TT``."""
    v = (value or "").strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


@dataclass
class ESTReport:
    """Result of :func:`generate_est`.  Positive ``remaining`` → still owed."""

    year: int
    inputs: ESTInput
    gewinn: Decimal = _ZERO  # EÜR profit
    # Einkünfte
    eink_selbstaendig: Decimal = _ZERO
    eink_nichtselbstaendig: Decimal = _ZERO
    eink_vermietung: Decimal = _ZERO
    summe_einkuenfte: Decimal = _ZERO
    entlastungsbetrag: Decimal = _ZERO
    gesamtbetrag_einkuenfte: Decimal = _ZERO
    # Sonderausgaben
    altersvorsorge: Decimal = _ZERO
    kv_pv_basis: Decimal = _ZERO
    sonstige_vorsorge_abziehbar: Decimal = _ZERO
    vorsorge_total: Decimal = _ZERO
    kirchensteuer_sa: Decimal = _ZERO
    spenden_abziehbar: Decimal = _ZERO
    sonstige_sa_total: Decimal = _ZERO
    sonderausgaben_total: Decimal = _ZERO
    # agB
    agb_zumutbar: Decimal = _ZERO
    agb_abziehbar: Decimal = _ZERO
    # Einkommen / zvE
    einkommen: Decimal = _ZERO
    kinderfreibetrag: Decimal = _ZERO
    kindergeld: Decimal = _ZERO
    kinder_guenstiger: bool = False
    zve: Decimal = _ZERO
    # Steuer
    est_tarif: Decimal = _ZERO  # on zvE (with Kinderfreibetrag when günstiger)
    est_festgesetzt: Decimal = _ZERO  # est_tarif (+ Kindergeld when Freibetrag applied)
    soli: Decimal = _ZERO
    kirchensteuer: Decimal = _ZERO
    abgeltungsteuer: Decimal = _ZERO  # KapESt + Soli + KiSt on Anlage KAP
    summe_steuer: Decimal = _ZERO
    anrechenbar: Decimal = _ZERO
    remaining: Decimal = _ZERO
    avg_rate: Decimal = _ZERO
    warning_codes: list[str] = field(default_factory=list)

    @property
    def has_liability(self) -> bool:
        return self.remaining > 0

    def warnings(self) -> list[dict]:
        return [{"code": c} for c in self.warning_codes]

    def to_dict(self) -> dict:
        d: dict = {"year": self.year, "inputs": self.inputs.to_dict()}
        for f in fields(self):
            if f.name in ("year", "inputs", "warning_codes"):
                continue
            v = getattr(self, f.name)
            d[f.name] = str(v) if isinstance(v, Decimal) else v
        d["warnings"] = self.warnings()
        return d

    def to_json(self, path: str | Path | None = None) -> str:
        s = json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
        if path is not None:
            Path(path).write_text(s, encoding="utf-8")
        return s

    def summary(self) -> str:
        def row(label: str, v: Decimal) -> str:
            return f"  {label:<38}{v:>14.2f} EUR"

        lines = [
            f"Einkommensteuer {self.year} (Einzelveranlagung)",
            "-" * 56,
            row("Einkünfte aus selbständiger Arbeit", self.eink_selbstaendig),
            row("Einkünfte aus nichtselbständiger Arbeit", self.eink_nichtselbstaendig),
            row("Einkünfte aus Vermietung", self.eink_vermietung),
            row("Gesamtbetrag der Einkünfte", self.gesamtbetrag_einkuenfte),
            row("Sonderausgaben", self.sonderausgaben_total),
            row("Außergewöhnliche Belastungen", self.agb_abziehbar),
            row("Zu versteuerndes Einkommen", self.zve),
            row("Einkommensteuer (festgesetzt)", self.est_festgesetzt),
            row("Solidaritätszuschlag", self.soli),
            row("Kirchensteuer", self.kirchensteuer),
            row("Abgeltungsteuer (Anlage KAP)", self.abgeltungsteuer),
            row("Anrechenbar (Vorauszahlungen, Lohnsteuer)", self.anrechenbar),
            "-" * 56,
        ]
        if self.remaining > 0:
            lines.append(row("Nachzahlung", self.remaining))
        elif self.remaining < 0:
            lines.append(row("Erstattung", -self.remaining))
        else:
            lines.append(row("Saldo", _ZERO))
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Calculation
# ---------------------------------------------------------------------------


def _zumutbare_belastung(gdE: Decimal, n_children: int) -> Decimal:
    """Zumutbare Belastung § 33 Abs. 3 EStG for a single person, staggered (BFH 06.06.2017)."""
    if n_children >= 3:
        pct = (Decimal("0.01"), Decimal("0.01"), Decimal("0.02"))
    elif n_children >= 1:
        pct = (Decimal("0.02"), Decimal("0.03"), Decimal("0.04"))
    else:
        pct = (Decimal("0.05"), Decimal("0.06"), Decimal("0.07"))
    g = max(gdE, _ZERO)
    b1, b2 = Decimal("15340"), Decimal("51130")
    part1 = min(g, b1)
    part2 = min(max(g - b1, _ZERO), b2 - b1)
    part3 = max(g - b2, _ZERO)
    return _r2(part1 * pct[0] + part2 * pct[1] + part3 * pct[2])


def generate_est(
    gewinn: Decimal | float | int | str,
    inputs: ESTInput | None = None,
    year: int = 2025,
) -> ESTReport:
    """
    Compute the Einkommensteuer preview.

    Parameters
    ----------
    gewinn:
        Profit / loss from the EÜR (``EURReport.gewinn``) — Anlage S (or G).
    inputs:
        Further taxpayer data, see :class:`ESTInput`.
    year:
        Assessment year (Veranlagungszeitraum).
    """
    inp = inputs or ESTInput()
    p, exact = params_for(year)
    gewinn = _r2(_dec(gewinn))
    rep = ESTReport(year=year, inputs=inp, gewinn=gewinn)
    if not exact:
        rep.warning_codes.append("tariff_year_fallback")

    # -- Einkünfte ------------------------------------------------------------------
    rep.eink_selbstaendig = gewinn
    wk = max(inp.werbungskosten, Decimal(p.arbeitnehmer_pauschbetrag)) if inp.brutto_lohn > 0 else _ZERO
    rep.eink_nichtselbstaendig = _r2(inp.brutto_lohn - wk) if inp.brutto_lohn > 0 else _ZERO
    rep.eink_vermietung = _r2(inp.vermietung_einnahmen - inp.vermietung_werbungskosten)
    rep.summe_einkuenfte = _r2(
        rep.eink_selbstaendig + rep.eink_nichtselbstaendig + rep.eink_vermietung
    )

    n_children = len(inp.children)
    if inp.alleinerziehend and n_children > 0:
        rep.entlastungsbetrag = Decimal(
            p.entlastungsbetrag_alleinerz + (n_children - 1) * p.entlastungsbetrag_je_weiteres_kind
        )
    elif inp.alleinerziehend:
        rep.warning_codes.append("alleinerziehend_without_child")
    rep.gesamtbetrag_einkuenfte = _r2(rep.summe_einkuenfte - rep.entlastungsbetrag)
    gdE = rep.gesamtbetrag_einkuenfte

    # -- Vorsorgeaufwendungen -----------------------------------------------------------
    own_rv = inp.rv_beitraege
    hoechst = Decimal(p.altersvorsorge_hoechstbetrag)
    rep.altersvorsorge = _r2(
        max(min(own_rv + inp.rv_arbeitgeber, hoechst) - inp.rv_arbeitgeber, _ZERO)
    )
    kv = max(inp.kv_beitraege - inp.kv_krankengeld_anteil * Decimal("0.04"), _ZERO)
    rep.kv_pv_basis = _r2(max(kv + inp.pv_beitraege - inp.kv_zuschuss, _ZERO))
    cap = Decimal(1900) if (inp.kv_zuschuss > 0 or inp.brutto_lohn > 0) else Decimal(2800)
    both = min(rep.kv_pv_basis + inp.sonstige_vorsorge, cap)
    rep.sonstige_vorsorge_abziehbar = _r2(max(both - rep.kv_pv_basis, _ZERO))
    rep.vorsorge_total = _r2(
        rep.altersvorsorge + rep.kv_pv_basis + rep.sonstige_vorsorge_abziehbar
    )

    # -- Übrige Sonderausgaben ---------------------------------------------------------
    rep.kirchensteuer_sa = _r2(max(inp.kirchensteuer_gezahlt - inp.kirchensteuer_erstattet, _ZERO))
    spenden_cap = _r2(max(gdE, _ZERO) * SPENDEN_MAX_SHARE)
    rep.spenden_abziehbar = _r2(min(inp.spenden, spenden_cap))
    if inp.spenden > spenden_cap:
        rep.warning_codes.append("spenden_limited")
    rep.sonstige_sa_total = _r2(
        max(rep.kirchensteuer_sa + rep.spenden_abziehbar, SONDERAUSGABEN_PAUSCHBETRAG)
    )
    rep.sonderausgaben_total = _r2(rep.vorsorge_total + rep.sonstige_sa_total)

    # -- außergewöhnliche Belastungen ----------------------------------------------------
    if inp.agb_betrag > 0:
        rep.agb_zumutbar = _zumutbare_belastung(gdE, n_children)
        rep.agb_abziehbar = _r2(max(inp.agb_betrag - rep.agb_zumutbar, _ZERO))

    # -- Einkommen / zvE ----------------------------------------------------------------
    rep.einkommen = _r2(
        gdE - rep.sonderausgaben_total - rep.agb_abziehbar - inp.verlustvortrag
    )
    zve_plain = _floor(max(rep.einkommen, _ZERO))
    est_plain = tarif(zve_plain, p)

    kfb = _ZERO
    kg = _ZERO
    for c in inp.children:
        frac = Decimal(c.months) / Decimal(12)
        kfb += Decimal(p.kinderfreibetrag_both) * c.share * frac
        # the Kindergeld share follows the allowance share (0.5 → half, 1 → all)
        kg += Decimal(p.kindergeld_month) * c.months * c.share
    kg = _r2(kg)
    rep.kinderfreibetrag = _r2(kfb)
    rep.kindergeld = kg

    zve_with = _floor(max(rep.einkommen - rep.kinderfreibetrag, _ZERO))
    est_with = tarif(zve_with, p)
    if n_children and (est_plain - est_with) > kg:
        rep.kinder_guenstiger = True
        rep.zve = zve_with
        rep.est_tarif = est_with
        rep.est_festgesetzt = _r2(est_with + kg)
    else:
        rep.zve = zve_plain
        rep.est_tarif = est_plain
        rep.est_festgesetzt = est_plain

    # Soli / Kirchensteuer are always based on the tax *with* Kinderfreibeträge
    bemessung = est_with if n_children else est_plain
    rep.soli = soli_amount(bemessung, p)
    k = inp.kirchensteuer_rate
    rep.kirchensteuer = _r2(bemessung * k) if k else _ZERO

    # -- Kapitalerträge (Abgeltungsteuer) ---------------------------------------------------
    if inp.kap_ertraege > 0:
        base = max(inp.kap_ertraege - SPARER_PAUSCHBETRAG, _ZERO)
        est_k = _r2(base * ABGELTUNG_RATE / (_ONE + ABGELTUNG_RATE * k))
        soli_k = _r2(est_k * SOLI_RATE)
        kist_k = _r2(est_k * k)
        rep.abgeltungsteuer = _r2(est_k + soli_k + kist_k)

    rep.summe_steuer = _r2(
        rep.est_festgesetzt + rep.soli + rep.kirchensteuer + rep.abgeltungsteuer
    )
    rep.anrechenbar = _r2(
        inp.vorauszahlungen
        + inp.lohnsteuer
        + inp.lohn_soli
        + inp.lohn_kirchensteuer
        + inp.kap_steuer_einbehalten
    )
    rep.remaining = _r2(rep.summe_steuer - rep.anrechenbar)
    if rep.zve > 0:
        rep.avg_rate = (rep.est_tarif / rep.zve).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    # -- hints --------------------------------------------------------------------------
    if inp.income_type == "G":
        rep.warning_codes.append("gewerbe_no_gewst_credit")
    if inp.kap_ertraege > 0:
        rep.warning_codes.append("kap_simplified")
    if gewinn < 0:
        rep.warning_codes.append("loss_from_eur")
    return rep
