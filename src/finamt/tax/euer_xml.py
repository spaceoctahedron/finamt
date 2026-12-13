"""
finamt.tax.euer_xml
~~~~~~~~~~~~~~~~~~~
ERiC ``EUER`` (form E77, Anlage EÜR) payload builder for
:class:`finamt.tax.eur.EURReport`.

The Anlage EÜR is a separate ERiC data type (``DatenArt`` ``EUER``,
``Unterfallart`` 77).  It is sent as its own transmission with the same
Steuernummer, Identifikationsnummer and Veranlagungszeitraum as the
Einkommensteuererklärung (``ESt``/E10), which is how the Finanzamt joins the two.

Element ids and the element order follow the ERiC schema documentation
(``E77-2025``).  Covered sections:

==============  =================================================================
EUER/Allg       Name, address, Art der Tätigkeit, Rechtsform, Einkunftsart
EUER/BEin       Betriebseinnahmen
EUER/BAus       Betriebsausgaben
EUER/Ermittlung_Gewinn   Übertrag + steuerpflichtiger Gewinn / Verlust
EUER/Zus_Angabe_EinzelUntern   Entnahmen / Einlagen
AVEUER          Anlageverzeichnis (bewegliche Wirtschaftsgüter)
Vorsatz         Steuernummer / Identifikationsnummer / Veranlagungsjahr
==============  =================================================================

Not covered — the builder raises :class:`EUERUnsupportedError` instead of
dropping figures silently: Veräußerung/Entnahme von Anlagevermögen (needs the
Abgang columns of the Anlageverzeichnis) and gewerbliche Einkünfte.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from lxml import etree

from .est import ESTInput
from .eur import EURAsset, EURReport

_CENT = Decimal("0.01")
_ZERO = Decimal("0")

#: EUER_CType fields in schema order: ``(finamt/ERiC line id, path below EUER)``.
#: A line id is the id of the *Sum* element (or of the plain element).
_LINES: tuple[tuple[str, str], ...] = (
    # --- Betriebseinnahmen ---------------------------------------------------
    ("E6000101", "BEin/Kleinunternehmer/Sum/E6000101"),
    ("E6000401", "BEin/USt_StPflicht/Sum/E6000401"),
    ("E6000501", "BEin/USt_StFrei/Sum/E6000501"),
    ("E6000601", "BEin/USt_Vereinnahmt_Unentgeltl/Sum/E6000601"),
    ("E6000701", "BEin/USt_Erstattet_Verrechnet/Sum/E6000701"),
    ("E6000801", "BEin/Anlagevermoegen/Sum/E6000801"),
    # --- Betriebsausgaben ------------------------------------------------------
    ("E6001601", "BAus/Ware_Rohstoff_Hilfsstoff/Sum/E6001601"),
    ("E6001701", "BAus/Fremdleistung/Sum/E6001701"),
    ("E6002101", "BAus/AfA/E6002101"),
    ("E6002301", "BAus/AfA/Wirtschaftsgut_geringwertig/Sum/E6002301"),
    ("E6003201", "BAus/Raumkosten_u_sonst/Miete_Pacht/Sum/E6003201"),
    ("E6003301", "BAus/Raumkosten_u_sonst/Sonst_Aufw_betr_Grund/Sum/E6003301"),
    ("E6003901", "BAus/Sonst_unbeschraenkt/Kommunikation/Sum/E6003901"),
    ("E6004004", "BAus/Sonst_unbeschraenkt/Auswertstaetigkeit/Sum/E6004004"),
    ("E6004003", "BAus/Sonst_unbeschraenkt/Fortbildung/Sum/E6004003"),
    ("E6004801", "BAus/Sonst_unbeschraenkt/Rechtsberatung_StB_Buchf/Sum/E6004801"),
    ("E6004402", "BAus/Sonst_unbeschraenkt/Beitrag_Gebuehr_Abgabe_Versicherung/Sum/E6004402"),
    ("E6004405", "BAus/Sonst_unbeschraenkt/EDV/Sum/E6004405"),
    ("E6004408", "BAus/Sonst_unbeschraenkt/Arbeitsmittel/Sum/E6004408"),
    ("E6004411", "BAus/Sonst_unbeschraenkt/Abfall/Sum/E6004411"),
    ("E6004501", "BAus/Sonst_unbeschraenkt/Werbung/Sum/E6004501"),
    ("E6004303", "BAus/Sonst_unbeschraenkt/Schuldzins_Uebrige/Sum/E6004303"),
    ("E6005001", "BAus/Sonst_unbeschraenkt/Vorsteuer/Sum/E6005001"),
    ("E6005101", "BAus/Sonst_unbeschraenkt/USt/Sum/E6005101"),
    ("E6004901", "BAus/Sonst_unbeschraenkt/Sonst_unbeschr_abziehbar/Sum/E6004901"),
    # finamt books only the deductible part of Geschenke / Bewirtung.
    ("E6004001", "BAus/Beschr_abziehbar/Abziehbar/Geschenke/Sum/E6004002"),
    ("E6004101", "BAus/Beschr_abziehbar/Abziehbar/Bewirtung/Sum/E6004102"),
    ("E6005002", "BAus/Beschr_abziehbar/Abziehbar/Verpflegung/Sum/E6005002"),
    ("E6005801", "BAus/KFZ_u_Fahrtkosten/Leasing/Sum/E6005801"),
    ("E6005903", "BAus/KFZ_u_Fahrtkosten/Steuer_Versicherung_Maut/Sum/E6005903"),
    ("E6006003", "BAus/KFZ_u_Fahrtkosten/Sonst/Sum/E6006003"),
    # --- Entnahmen / Einlagen --------------------------------------------------
    ("E6006601", "Zus_Angabe_EinzelUntern/Entnahme_Einlage/Entnahme/Sum/E6006601"),
    ("E6006701", "Zus_Angabe_EinzelUntern/Entnahme_Einlage/Einlage/Sum/E6006701"),
)

#: Lines that ERiC requires even when they are zero (plausibility rule on § 4 Abs. 4a EStG).
_MANDATORY_LINES = ("E6006601", "E6006701")

#: Anlageverzeichnis columns per bucket of ``Bewegliche_WG``:
#: element ids of (Bezeichnung, Datum, AK, Buchwert Beginn, Zugang, Sonder-AfA, AfA,
#: Abgang, Buchwert Ende) in ``Einz`` and of (AK, Beginn, Zugang, Sonder, AfA, Abgang,
#: Ende) in ``Sum``.
_ASSET_BUCKETS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "Buero": (
        (
            "E6007331",
            "E6007346",
            "E6007332",
            "E6007334",
            "E6007336",
            "E6007338",
            "E6007340",
            "E6007342",
            "E6007344",
        ),
        ("E6007333", "E6007335", "E6007337", "E6007339", "E6007341", "E6007343", "E6007345"),
    ),
    "Andere": (
        (
            "E6007351",
            "E6007366",
            "E6007352",
            "E6007354",
            "E6007356",
            "E6007358",
            "E6007360",
            "E6007362",
            "E6007364",
        ),
        ("E6007353", "E6007355", "E6007357", "E6007359", "E6007361", "E6007363", "E6007365"),
    ),
}

#: ``equipment`` subcategories booked as office equipment, everything else as "Andere".
_OFFICE_SUBCATEGORIES = {"computer", "furniture", "office", "software"}

#: Rechtsform "Angehörige(r) der freien Berufe", Einkunftsart "Selbständige Arbeit".
_RECHTSFORM_FREIBERUF = "140"
_EINKUNFTSART_SELBSTAENDIG = "3"
_BETRIEBSINHABER_PERSON_A = "1"


class EUERUnsupportedError(ValueError):
    """The EÜR contains data the E77 builder cannot transmit yet."""


def unsupported_euer(report: EURReport, inputs: ESTInput | None = None) -> list[str]:
    """Names of the booked data that this builder does not transmit (yet)."""
    out: list[str] = []
    sold = report.einnahmen_lines.get("E6000801")
    if sold and sold.amount:
        out.append("Veräußerung / Entnahme von Anlagevermögen")
    if inputs is not None and inputs.income_type == "G":
        out.append("Gewerbliche Einkünfte")
    return out


def _money(v: Decimal) -> str:
    return str(v.quantize(_CENT, rounding=ROUND_HALF_UP)).replace(".", ",")


def _date(iso: str) -> str | None:
    try:
        return date.fromisoformat(iso[:10]).strftime("%d.%m.%Y")
    except ValueError:
        return None


class _Tree:
    """Tiny helper: add ``a/b/c`` paths below a parent, reusing existing path prefixes."""

    def __init__(self, ns: str) -> None:
        self._ns = ns
        self._cache: dict[tuple[etree._Element, str], etree._Element] = {}

    def tag(self, name: str) -> str:
        return f"{{{self._ns}}}{name}"

    def child(self, parent: etree._Element, name: str) -> etree._Element:
        key = (parent, name)
        el = self._cache.get(key)
        if el is None:
            el = etree.SubElement(parent, self.tag(name))
            self._cache[key] = el
        return el

    def put(self, parent: etree._Element, path: str, text: str | None = None) -> etree._Element:
        el = parent
        for part in path.split("/"):
            el = self.child(el, part)
        if text is not None:
            el.text = text
        return el

    def new(self, parent: etree._Element, name: str, text: str | None = None) -> etree._Element:
        """Always add a fresh child (repeating elements such as ``Einz``)."""
        el = etree.SubElement(parent, self.tag(name))
        if text is not None:
            el.text = text
        return el


def build_e77(
    nd: etree._Element,
    eur: EURReport,
    inputs: ESTInput,
    year: int,
    steuernr: str,
    *,
    fallback_name: str = "",
    fallback_street: str = "",
    fallback_postal_code: str = "",
    fallback_city: str = "",
) -> None:
    """Append the ``E77`` element for *eur* to the Nutzdaten element *nd*."""
    missing = unsupported_euer(eur, inputs)
    if missing:
        raise EUERUnsupportedError(
            "These entries cannot be transmitted via ERiC yet: "
            + ", ".join(missing)
            + ". Remove them or file the Anlage EÜR in ELSTER manually."
        )
    if not (inputs.first_name and inputs.last_name):
        raise ValueError("The Anlage EÜR requires first and last name of the taxpayer.")
    if not (inputs.street and inputs.postal_code and inputs.city):
        raise ValueError("The Anlage EÜR requires the taxpayer's street, postal code and city.")
    if not inputs.tax_id or len(inputs.tax_id) != 11 or not inputs.tax_id.isdigit():
        raise ValueError("The Anlage EÜR requires the 11-digit Identifikationsnummer (tax ID).")

    ns = f"http://finkonsens.de/elster/elstererklaerung/euer/e77/v{year}"
    tree = _Tree(ns)
    root = etree.SubElement(nd, tree.tag("E77"), nsmap={None: ns}, version=str(year))
    euer = tree.child(root, "EUER")

    # ── Allg ──────────────────────────────────────────────────────────────────
    allg = tree.child(euer, "Allg")
    tree.new(allg, "E6000016", inputs.last_name[:999])
    tree.new(allg, "E6000011", inputs.first_name[:999])
    street = f"{inputs.street} {inputs.house_number}".strip()
    tree.new(allg, "E6000023", street[:30])
    tree.new(allg, "E6000024", inputs.postal_code[:5])
    tree.new(allg, "E6000025", inputs.city[:29])
    tree.new(
        allg,
        "E6000017",
        (inputs.freiber_beruf or inputs.profession or "Freiberufliche Tätigkeit")[:25],
    )
    tree.new(allg, "E6000602", _RECHTSFORM_FREIBERUF)
    tree.new(allg, "E6000603", _EINKUNFTSART_SELBSTAENDIG)
    tree.new(allg, "E6000604", _BETRIEBSINHABER_PERSON_A)
    # Plausibility rule 600050: a statement on entnommene/veräußerte Grundstücke is required
    # (2 = Nein).  Sales of real estate are not part of finamt's EÜR.
    tree.new(allg, "E6000019", "2")

    # ── BEin / BAus / Zus_Angabe ───────────────────────────────────────────────
    totals = eur.field_totals()
    # Entnahmen / Einlagen are mandatory (§ 4 Abs. 4a Satz 6 EStG) — also as 0,00.
    for line_id in _MANDATORY_LINES:
        totals.setdefault(line_id, _ZERO)
    for line_id, path in _LINES:
        amount = totals.get(line_id)
        if amount is not None and (amount or line_id in _MANDATORY_LINES):
            tree.put(euer, path, _money(amount))

    # Gesamtsummen sit at the end of BEin / BAus in the schema; build them in order.
    tree.put(euer, "BEin/GesamtSum/E6001201", _money(eur.total_einnahmen))
    tree.put(euer, "BAus/Summe_BAus/E6005301", _money(eur.total_ausgaben))

    # ── Ermittlung_Gewinn ──────────────────────────────────────────────────────
    gewinn = eur.gewinn
    tree.put(euer, "Ermittlung_Gewinn/Uebertrag/E6005501", _money(eur.total_einnahmen))
    tree.put(euer, "Ermittlung_Gewinn/Uebertrag/E6005601", _money(eur.total_ausgaben))
    tree.put(euer, "Ermittlung_Gewinn/Korrektur_GuV/E6006801", _money(gewinn))
    tree.put(euer, "Ermittlung_Gewinn/Stpfl_GuV/E6007002", _money(gewinn))
    tree.put(euer, "Ermittlung_Gewinn/Stpfl_GuV/E6007202", _money(gewinn))

    # Sections that are built out of schema order above must be re-sorted.
    _reorder(euer, tree)

    # ── AVEUER (Anlageverzeichnis) ────────────────────────────────────────────
    if eur.assets:
        _build_aveuer(root, tree, eur.assets, year)

    # ── Vorsatz (must be last) ────────────────────────────────────────────────
    vor = tree.child(root, "Vorsatz")
    tree.new(vor, "Unterfallart", "77")
    tree.new(vor, "Vorgang", "01")
    tree.new(vor, "StNr", steuernr)
    # No ID: ERiC rejects the Identifikationsnummer in the EUER Vorsatz (rule 10079).
    tree.new(vor, "Zeitraum", str(year))
    tree.new(
        vor, "AbsName", (f"{inputs.first_name} {inputs.last_name}".strip() or fallback_name)[:45]
    )
    tree.new(vor, "AbsStr", (street or fallback_street)[:30])
    tree.new(vor, "AbsPlz", (inputs.postal_code or fallback_postal_code)[:5])
    tree.new(vor, "AbsOrt", (inputs.city or fallback_city)[:29])
    tree.new(vor, "Copyright", "finamt")
    tree.new(vor, "OrdNrArt", "S")
    tree.new(tree.new(vor, "Rueckuebermittlung"), "Bescheid", "2")


#: Order of the direct children of ``EUER``.
_EUER_ORDER = (
    "Abw_Zeitraum",
    "Allg",
    "BEin",
    "BAus",
    "Ermittlung_Gewinn",
    "Erg_Angabe",
    "Zus_Angabe_EinzelUntern",
    "Steuerberater",
)

#: Order of the direct children of ``BEin`` / ``BAus`` that finamt can produce.
_BEIN_ORDER = (
    "Kleinunternehmer",
    "USt_StPflicht",
    "USt_StFrei",
    "USt_Vereinnahmt_Unentgeltl",
    "USt_Erstattet_Verrechnet",
    "Anlagevermoegen",
    "GesamtSum",
)
_BAUS_ORDER = (
    "Ware_Rohstoff_Hilfsstoff",
    "Fremdleistung",
    "AfA",
    "Raumkosten_u_sonst",
    "Sonst_unbeschraenkt",
    "Beschr_abziehbar",
    "KFZ_u_Fahrtkosten",
    "Summe_BAus",
)


def _local(el: etree._Element) -> str:
    return etree.QName(el).localname


def _sort_children(parent: etree._Element | None, order: Sequence[str]) -> None:
    if parent is None:
        return
    kids = list(parent)
    kids.sort(key=lambda k: order.index(_local(k)) if _local(k) in order else len(order))
    for k in kids:
        parent.remove(k)
    for k in kids:
        parent.append(k)


def _reorder(euer: etree._Element, tree: _Tree) -> None:
    """Make the child order of ``EUER`` / ``BEin`` / ``BAus`` match the schema."""
    _sort_children(euer, _EUER_ORDER)
    for name, order in (("BEin", _BEIN_ORDER), ("BAus", _BAUS_ORDER)):
        node = euer.find(tree.tag(name))
        _sort_children(node, order)


def _bucket(asset: EURAsset) -> str:
    return "Buero" if (asset.subcategory or "").lower() in _OFFICE_SUBCATEGORIES else "Andere"


def _build_aveuer(root: etree._Element, tree: _Tree, assets: Sequence[EURAsset], year: int) -> None:
    av = tree.child(root, "AVEUER")
    bew = tree.child(av, "Bewegliche_WG")
    total_afa = _ZERO

    for bucket in ("Buero", "Andere"):
        rows = [a for a in assets if _bucket(a) == bucket]
        if not rows:
            continue
        einz_ids, sum_ids = _ASSET_BUCKETS[bucket]
        node = tree.child(bew, bucket)
        sums = [_ZERO] * 7  # AK, Beginn, Zugang, Sonder, AfA, Abgang, Ende
        for a in rows:
            d = _date(a.date)
            bought_this_year = a.date[:4] == str(year)
            zugang = a.cost if bought_this_year else _ZERO
            beginn = _ZERO if bought_this_year else a.cost - a.afa_before
            einz = tree.new(node, "Einz")
            label = " ".join(x for x in (a.vendor, a.subcategory) if x) or "Anlagegut"
            vals = (
                label[:999],
                d,
                _money(a.cost),
                _money(beginn),
                _money(zugang),
                None,
                _money(a.afa_year),
                None,
                _money(a.book_value_end),
            )
            for el_id, val in zip(einz_ids, vals, strict=True):
                if val is not None:
                    tree.new(einz, el_id, val)
            for i, v in enumerate(
                (a.cost, beginn, zugang, _ZERO, a.afa_year, _ZERO, a.book_value_end)
            ):
                sums[i] += v
            total_afa += a.afa_year
        sm = tree.new(node, "Sum")
        for i, el_id in enumerate(sum_ids):
            if i in (3, 5):  # Sonderabschreibung, Abgang: not used
                continue
            tree.new(sm, el_id, _money(sums[i]))

    gs = tree.child(bew, "GesamtSum")
    tree.new(gs, "E6007372", _money(total_afa))
