"""
finamt.tax.est_xml
~~~~~~~~~~~~~~~~~~
ERiC ``ESt`` (form E10) payload builder for :class:`finamt.tax.est.ESTReport`.

Element ids and the element order follow the ERiC schema documentation
(``E10-2025``).  Covered sections of the E10:

======  ==========================================================
ESt1A   Mantelbogen: Person A, Bankverbindung
S       Anlage S (Gewinn aus selbständiger Arbeit, from the EÜR)
N       Anlage N (summed Lohnsteuerbescheinigung, Steuerklasse 1-5)
SA      Sonderausgaben: Kirchensteuer, Spenden (Inland)
VOR     Vorsorgeaufwand: RV, KV, PV, sonstige Vorsorge
Vorsatz Absender / Steuernummer / Veranlagungsjahr
======  ==========================================================

Not covered yet — the builder raises :class:`ESTUnsupportedError` instead of
dropping the figures silently: Anlage G, Kind, KAP, V, AgB, Entlastungsbetrag
für Alleinerziehende and Verlustvortrag.  Joint assessment is out of scope.
"""

from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from lxml import etree

from .est import RELIGION_CODES, ESTReport, parse_date

_CENT = Decimal("0.01")


class ESTUnsupportedError(ValueError):
    """The return contains data the E10 builder cannot transmit yet."""


def unsupported_sections(report: ESTReport) -> list[str]:
    """Names of the entered data that this builder does not transmit (yet)."""
    inp = report.inputs
    out: list[str] = []
    if inp.income_type == "G":
        out.append("Anlage G")
    if inp.children:
        out.append("Kind")
    if inp.kap_ertraege > 0 or inp.kap_steuer_einbehalten > 0:
        out.append("Anlage KAP")
    if inp.vermietung_einnahmen > 0 or inp.vermietung_werbungskosten > 0:
        out.append("Anlage V")
    if inp.agb_betrag > 0:
        out.append("Außergewöhnliche Belastungen")
    if inp.alleinerziehend:
        out.append("Entlastungsbetrag für Alleinerziehende")
    if inp.verlustvortrag > 0:
        out.append("Verlustvortrag")
    return out


def _whole(v: Decimal) -> str:
    return str(int(v.to_integral_value(rounding=ROUND_DOWN)))


def _whole_round(v: Decimal) -> str:
    return str(int(v.quantize(Decimal("1"), rounding=ROUND_HALF_UP)))


def _money(v: Decimal) -> str:
    return str(v.quantize(_CENT, rounding=ROUND_HALF_UP)).replace(".", ",")


def _date(value: str) -> str | None:
    d = parse_date(value)
    return d.strftime("%d.%m.%Y") if d else None


def build_e10(
    nd: etree._Element,
    report: ESTReport,
    year: int,
    steuernr: str,
    *,
    fallback_name: str = "",
    fallback_street: str = "",
    fallback_postal_code: str = "",
    fallback_city: str = "",
) -> None:
    """Append the ``E10`` element for *report* to the Nutzdaten element *nd*."""
    missing = unsupported_sections(report)
    if missing:
        raise ESTUnsupportedError(
            "These entries cannot be transmitted via ERiC yet: "
            + ", ".join(missing)
            + ". Remove them or file this part in ELSTER manually."
        )
    inp = report.inputs
    if not (inp.first_name and inp.last_name):
        raise ValueError("ESt requires first and last name of the taxpayer.")
    if not (inp.street and inp.postal_code and inp.city):
        raise ValueError("ESt requires the taxpayer's street, postal code and city.")
    if not inp.tax_id or len(inp.tax_id) != 11 or not inp.tax_id.isdigit():
        raise ValueError("ESt requires the 11-digit Identifikationsnummer (tax ID).")

    ns = f"http://finkonsens.de/elster/elstererklaerung/est/e10/v{year}"

    def e(tag: str) -> str:
        return f"{{{ns}}}{tag}"

    def sub(parent: etree._Element, tag: str, text: str | None = None) -> etree._Element:
        el = etree.SubElement(parent, e(tag))
        if text is not None:
            el.text = text
        return el

    root = etree.SubElement(nd, e("E10"), nsmap={None: ns}, version=str(year))

    # ── ESt1A (Mantelbogen) ─────────────────────────────────────────────────
    mantel = sub(root, "ESt1A")
    sub(sub(mantel, "Art_Erkl"), "E0100001", "X")
    allg = sub(mantel, "Allg")
    a = sub(allg, "A")
    # The Identifikationsnummer (E0100081) is carried by Vorsatz/ID; ERiC rejects it here.
    bd = _date(inp.birth_date)
    if bd:
        sub(a, "E0100401", bd)
    sub(a, "E0100201", inp.last_name[:25])
    sub(a, "E0100301", inp.first_name[:25])
    sub(a, "E0100402", RELIGION_CODES[inp.religion])
    if inp.profession:
        sub(a, "E0100403", inp.profession[:25])
    sub(a, "E0101104", inp.street[:25])
    if inp.house_number:
        sub(a, "E0101206", inp.house_number[:4])
    sub(a, "E0100601", inp.postal_code[:5])
    sub(a, "E0100602", inp.city[:25])
    bv = sub(allg, "BV")
    if inp.iban:
        sub(bv, "E0102102", inp.iban.replace(" ", "").upper()[:34])
        sub(sub(bv, "Kto_Inh"), "E0101601", "X")
    else:
        sub(bv, "E0102002", "X")

    # ── SA (Sonderausgaben) ───────────────────────────────────────────────────
    kist = int(inp.kirchensteuer_gezahlt.to_integral_value(rounding=ROUND_DOWN))
    kist_back = int(inp.kirchensteuer_erstattet.to_integral_value(rounding=ROUND_DOWN))
    spenden = int(inp.spenden.to_integral_value(rounding=ROUND_DOWN))
    if kist > 0 or kist_back > 0 or spenden > 0:
        sa = sub(root, "SA")
        if kist > 0 or kist_back > 0:
            kst = sub(sa, "KiSt")
            if kist > 0:
                sub(sub(sub(kst, "Gezahlt"), "Sum"), "E0107601", str(kist))
            if kist_back > 0:
                sub(sub(kst, "Erstattet"), "E0107602", str(kist_back))
        if spenden > 0:
            zuw = sub(sa, "Zuw")
            sp = sub(zuw, "Sp_MB")
            inl = sub(sp, "Foerd_st_beg_Zw_Inl")
            einz = sub(inl, "Einz")
            sub(einz, "E0108102", "Spenden")
            sub(einz, "E0108103", str(spenden))
            sub(sub(inl, "Sum_Best"), "E0108105", str(spenden))

    # ── S (Anlage S) ──────────────────────────────────────────────────────────
    s = sub(root, "S")
    sub(s, "Person", "PersonA")
    gewinn = sub(s, "Gewinn")
    ft = sub(gewinn, "Freiber_T")
    sub(ft, "E0803101", (inp.freiber_beruf or inp.profession or "Freiberufliche Tätigkeit")[:999])
    sub(ft, "E0803202", _whole(report.gewinn))

    # ── N (Anlage N) ──────────────────────────────────────────────────────────
    if inp.brutto_lohn > 0:
        n = sub(root, "N")
        sub(n, "Person", "PersonA")
        arbl = sub(n, "ArbL")
        einz = sub(arbl, "LStB_1_5_Einz")
        sub(einz, "E0200204", _money(inp.brutto_lohn))
        sub(einz, "E0200304", _money(inp.lohnsteuer))
        sub(einz, "E0200404", _money(inp.lohn_soli))
        sub(einz, "E0200504", _money(inp.lohn_kirchensteuer))
        sm = sub(arbl, "LStB_1_5_Sum")
        sub(sm, "E0200002", inp.steuerklasse)
        sub(sm, "E0200201", _whole_round(inp.brutto_lohn))
        sub(sm, "E0200301", _money(inp.lohnsteuer))
        sub(sm, "E0200401", _money(inp.lohn_soli))
        sub(sm, "E0200501", _money(inp.lohn_kirchensteuer))
        extra_wk = int(inp.werbungskosten.to_integral_value(rounding=ROUND_DOWN))
        if extra_wk > 0:
            wk = sub(n, "Wk")
            ww = sub(wk, "Weitere_Wk")
            so = sub(ww, "Sonst")
            sub(so, "E0205405", "Werbungskosten")
            sub(so, "E0205406", str(extra_wk))
            sub(sub(ww, "Sum"), "E0204803", str(extra_wk))

    # ── VOR (Vorsorgeaufwand) ─────────────────────────────────────────────────
    _build_vor(root, report, sub)

    # ── Vorsatz (must be last) ────────────────────────────────────────────────
    vor = sub(root, "Vorsatz")
    sub(vor, "Unterfallart", "10")
    sub(vor, "Vorgang", "01")
    sub(vor, "StNr", steuernr)
    sub(vor, "ID", inp.tax_id)
    sub(vor, "Zeitraum", str(year))
    sub(vor, "AbsName", (f"{inp.first_name} {inp.last_name}".strip() or fallback_name)[:45])
    sub(vor, "AbsStr", (f"{inp.street} {inp.house_number}".strip() or fallback_street)[:30])
    sub(vor, "AbsPlz", (inp.postal_code or fallback_postal_code)[:5])
    sub(vor, "AbsOrt", (inp.city or fallback_city)[:29])
    sub(vor, "Copyright", "finamt")
    sub(vor, "OrdNrArt", "S")
    sub(sub(vor, "Rueckuebermittlung"), "Bescheid", "2")


def _build_vor(root: etree._Element, report: ESTReport, sub) -> None:
    inp = report.inputs
    rv = int(inp.rv_beitraege.to_integral_value(rounding=ROUND_DOWN))
    rv_ag = int(inp.rv_arbeitgeber.to_integral_value(rounding=ROUND_DOWN))
    kv = int(inp.kv_beitraege.to_integral_value(rounding=ROUND_DOWN))
    kv_kg = int(inp.kv_krankengeld_anteil.to_integral_value(rounding=ROUND_DOWN))
    pv = int(inp.pv_beitraege.to_integral_value(rounding=ROUND_DOWN))
    zusch = int(inp.kv_zuschuss.to_integral_value(rounding=ROUND_DOWN))
    sonst = int(inp.sonstige_vorsorge.to_integral_value(rounding=ROUND_DOWN))
    if not any((rv, rv_ag, kv, pv, zusch, sonst)):
        return

    vor = sub(root, "VOR")
    if rv or rv_ag:
        av = sub(vor, "AVor")
        sub(av, "Person", "PersonA")
        if rv_ag:
            # employee share and employer share as printed on the Lohnsteuerbescheinigung
            sub(av, "E2000401", str(rv))
            sub(av, "E2000801", str(rv_ag))
        else:
            sub(av, "E2000601", str(rv))

    employee = inp.brutto_lohn > 0
    if (kv or pv or zusch) and not inp.kv_private:
        g = sub(vor, "Beitr_g_KV_PV_Inl")
        sub(g, "Person", "PersonA")
        if employee:
            an = sub(g, "AN")
            if kv:
                sub(an, "E2001203", str(kv))
            if kv_kg:
                sub(an, "E2001405", str(kv_kg))
            if pv:
                sub(an, "E2001505", str(pv))
        else:
            ap = sub(g, "And_Pers")
            if kv:
                sub(ap, "E2001805", str(kv))
            if kv_kg:
                sub(ap, "E2002005", str(kv_kg))
            if pv:
                sub(ap, "E2002105", str(pv))
            if zusch:
                sub(ap, "E2002402", str(zusch))
    elif kv or pv:
        p = sub(vor, "Beitr_p_KV_PV_Inl")
        sub(p, "Person", "PersonA")
        if kv:
            sub(p, "E2003104", str(kv))
        if pv:
            sub(p, "E2003202", str(pv))
        if zusch:
            sub(p, "E2003402", str(zusch))

    if sonst:
        w = sub(vor, "Weit_Sons_VorAW")
        a_b = sub(w, "A_B_LP")
        rvo = sub(a_b, "RV_o_WR_o_AV")
        einz = sub(rvo, "Einz")
        sub(einz, "E2002001", "Sonstige Vorsorgeaufwendungen")
        sub(einz, "E2002002", str(sonst))
        sub(sub(rvo, "Sum"), "E2002003", str(sonst))
