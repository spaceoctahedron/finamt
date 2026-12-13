"""Unit tests for the EÜR E77 (``EUER``) XML builder and the EÜR + ESt submit flow."""

from __future__ import annotations

from decimal import Decimal

import pytest
from lxml import etree

from finamt.tax.elster import ElsterConfig, ElsterXMLBuilder, SubmissionResult
from finamt.tax.est import ESTInput, generate_est
from finamt.tax.euer_xml import EUERUnsupportedError, unsupported_euer
from finamt.tax.eur import EUREntry, EURAsset, EURReport

D = Decimal
YEAR = 2025


def _inp(**kw) -> ESTInput:
    base = dict(
        first_name="Ada",
        last_name="Muster",
        tax_id="12345678995",
        street="Hauptstr.",
        house_number="1",
        postal_code="10115",
        city="Berlin",
        freiber_beruf="Softwareentwicklerin",
        bundesland_kz="11",
    )
    base.update(kw)
    return ESTInput(**base)


def _cfg() -> ElsterConfig:
    return ElsterConfig(
        cert_path="/dev/null",
        cert_password="",
        steuernummer="1121081508150",
        finanzamt_nr="1121",
        bundesland_kz="11",
        hersteller_id="40036",
    )


def _lines(**kw: str) -> EURReport:
    rep = EURReport(year=YEAR)
    for fid, amount in kw.items():
        rep.line(fid).add(EUREntry("r", f"{YEAR}-03-01", "V", "x", None, D(amount)))
    return rep


def _build(eur: EURReport, inp: ESTInput | None = None) -> etree._Element:
    xml = ElsterXMLBuilder(_cfg()).build_euer(eur, inp or _inp(), year=YEAR, use_test=True)
    return etree.fromstring(xml)


def _e77(root: etree._Element) -> etree._Element:
    return next(el for el in root.iter() if etree.QName(el).localname == "E77")


def _names(parent: etree._Element) -> list[str]:
    return [etree.QName(c).localname for c in parent]


def _text(root: etree._Element, local: str) -> list[str]:
    return [el.text for el in root.iter() if etree.QName(el).localname == local]


def _path(root: etree._Element, local: str) -> str:
    el = next(e for e in root.iter() if etree.QName(e).localname == local)
    parts = []
    while el is not None and etree.QName(el).localname != "E77":
        parts.append(etree.QName(el).localname)
        el = el.getparent()
    return "/".join(reversed(parts))


class TestEnvelope:
    def test_header_and_namespace(self):
        root = _build(_lines(E6000401="1000.00"))
        ns = {"e": "http://www.elster.de/elsterxml/schema/v11"}
        assert root.find(".//e:DatenArt", ns).text == "EUER"
        assert root.find(".//e:Verfahren", ns).text == "ElsterErklaerung"
        e77 = _e77(root)
        assert etree.QName(e77).namespace.endswith(f"/euer/e77/v{YEAR}")
        assert e77.get("version") == str(YEAR)

    def test_vorsatz_last_without_id(self):
        root = _build(_lines(E6000401="1000.00"))
        e77 = _e77(root)
        assert _names(e77) == ["EUER", "Vorsatz"]
        assert _text(root, "Unterfallart") == ["77"]
        assert _text(root, "Zeitraum") == [str(YEAR)]
        assert _text(root, "StNr") == ["1121081508150"]
        # ERiC rejects the Identifikationsnummer in the EUER Vorsatz (rule 10079).
        assert _text(root, "ID") == []

    def test_euer_child_order(self):
        euer = next(e for e in _e77(_build(_lines(E6000401="1000.00"))) if etree.QName(e).localname == "EUER")
        assert _names(euer) == ["Allg", "BEin", "BAus", "Ermittlung_Gewinn", "Zus_Angabe_EinzelUntern"]

    def test_allg_for_freelancer(self):
        root = _build(_lines(E6000401="1000.00"))
        assert _text(root, "E6000016") == ["Muster"]
        assert _text(root, "E6000011") == ["Ada"]
        assert _text(root, "E6000017") == ["Softwareentwicklerin"]
        assert _text(root, "E6000602") == ["140"]  # freie Berufe
        assert _text(root, "E6000603") == ["3"]  # selbständige Arbeit
        assert _text(root, "E6000019") == ["2"]  # no Grundstücke entnommen/veräußert


class TestAmounts:
    def test_paths_and_money_format(self):
        root = _build(_lines(E6000401="50000.00", E6000601="9500.50", E6004405="1234.56", E6004101="70.00"))
        assert _path(root, "E6000401") == "EUER/BEin/USt_StPflicht/Sum/E6000401"
        assert _text(root, "E6000601") == ["9500,50"]
        assert _path(root, "E6004405") == "EUER/BAus/Sonst_unbeschraenkt/EDV/Sum/E6004405"
        # finamt books only the deductible part of Bewirtung → "abziehbar" branch.
        assert _path(root, "E6004102") == "EUER/BAus/Beschr_abziehbar/Abziehbar/Bewirtung/Sum/E6004102"

    def test_totals_and_profit(self):
        root = _build(_lines(E6000401="1000.00", E6000601="190.00", E6004901="300.00", E6005001="57.00"))
        assert _text(root, "E6001201") == ["1190,00"]
        assert _text(root, "E6005301") == ["357,00"]
        assert _text(root, "E6005501") == ["1190,00"]
        assert _text(root, "E6005601") == ["357,00"]
        for line in ("E6006801", "E6007002", "E6007202"):
            assert _text(root, line) == ["833,00"]

    def test_loss_is_negative(self):
        root = _build(_lines(E6000401="100.00", E6004901="350.00"))
        assert _text(root, "E6007202") == ["-250,00"]

    def test_entnahmen_einlagen_always_present(self):
        root = _build(_lines(E6000401="100.00"))
        assert _text(root, "E6006601") == ["0,00"]
        assert _text(root, "E6006701") == ["0,00"]

    def test_entnahmen_einlagen_values(self):
        root = _build(_lines(E6000401="100.00", E6006601="50.00", E6006701="10.00"))
        assert _text(root, "E6006601") == ["50,00"]
        assert _text(root, "E6006701") == ["10,00"]

    def test_zero_lines_are_omitted(self):
        root = _build(_lines(E6000401="100.00", E6004901="0.00"))
        assert _text(root, "E6004901") == []

    def test_bein_baus_order_follows_schema(self):
        root = _build(
            _lines(
                E6000501="10.00",
                E6000401="10.00",
                E6005001="1.00",
                E6004001="2.00",
                E6006003="3.00",
                E6002101="4.00",
            )
        )
        euer = next(e for e in _e77(root) if etree.QName(e).localname == "EUER")
        bein = next(c for c in euer if etree.QName(c).localname == "BEin")
        baus = next(c for c in euer if etree.QName(c).localname == "BAus")
        assert _names(bein) == ["USt_StPflicht", "USt_StFrei", "GesamtSum"]
        assert _names(baus) == ["AfA", "Sonst_unbeschraenkt", "Beschr_abziehbar", "KFZ_u_Fahrtkosten", "Summe_BAus"]


class TestAssets:
    def _eur_with_assets(self) -> EURReport:
        rep = _lines(E6000401="9000.00", E6002101="1600.00")
        rep.assets.append(
            EURAsset("a", "2025-02-10", "Apple", "computer", D("1500"), 1, D("1500"), D("0"), D("0"))
        )
        rep.assets.append(
            EURAsset("b", "2024-06-10", "Ikea", "machinery", D("2000"), 10, D("100"), D("80"), D("1820"))
        )
        return rep

    def test_aveuer_after_euer_before_vorsatz(self):
        e77 = _e77(_build(self._eur_with_assets()))
        assert _names(e77) == ["EUER", "AVEUER", "Vorsatz"]

    def test_buckets_and_columns(self):
        root = _build(self._eur_with_assets())
        assert _text(root, "E6007331") == ["Apple computer"]  # Büro
        assert _text(root, "E6007351") == ["Ikea machinery"]  # Andere
        assert _text(root, "E6007346") == ["10.02.2025"]
        # Zugang only for the asset bought in the report year
        assert _text(root, "E6007336") == ["1500,00"]
        assert _text(root, "E6007356") == ["0,00"]
        # Buchwert zu Beginn: only for the older asset
        assert _text(root, "E6007354") == ["1920,00"]
        assert _text(root, "E6007364") == ["1820,00"]

    def test_afa_total(self):
        root = _build(self._eur_with_assets())
        assert _text(root, "E6007372") == ["1600,00"]

    def test_no_assets_no_aveuer(self):
        assert "AVEUER" not in _names(_e77(_build(_lines(E6000401="1.00"))))


class TestValidation:
    def test_requires_name_address_tax_id(self):
        with pytest.raises(ValueError, match="name"):
            _build(_lines(E6000401="1.00"), _inp(first_name=""))
        with pytest.raises(ValueError, match="street"):
            _build(_lines(E6000401="1.00"), _inp(street=""))
        with pytest.raises(ValueError, match="Identifikationsnummer"):
            _build(_lines(E6000401="1.00"), _inp(tax_id="123"))

    def test_asset_sales_are_rejected(self):
        eur = _lines(E6000801="500.00")
        assert unsupported_euer(eur) == ["Veräußerung / Entnahme von Anlagevermögen"]
        with pytest.raises(EUERUnsupportedError, match="Anlagevermögen"):
            _build(eur)

    def test_gewerbe_is_rejected(self):
        with pytest.raises(EUERUnsupportedError, match="Gewerbliche"):
            _build(_lines(E6000401="1.00"), _inp(income_type="G"))


class TestSubmitFlow:
    """POST /tax/est/submit: EÜR first, ESt second, both validated up front."""

    class FakeClient:
        calls: list[str] = []
        fail: set[str] = set()

        def __init__(self, *a, **kw):
            pass

        def _res(self, name: str, send: bool) -> SubmissionResult:
            self.calls.append(f"{'submit' if send else 'validate'}_{name}")
            if f"{'submit' if send else 'validate'}_{name}" in self.fail:
                return SubmissionResult(success=False, error_code="X1", error_message=f"{name} broken")
            return SubmissionResult(success=True, telenummer="TN-" + name if send else None)

        def validate_euer(self, *a, **kw):
            return self._res("euer", False)

        def submit_euer(self, *a, **kw):
            return self._res("euer", True)

        def validate_est(self, *a, **kw):
            return self._res("est", False)

        def submit_est(self, *a, **kw):
            return self._res("est", True)

    @pytest.fixture()
    def ctx(self, tmp_path, monkeypatch):
        from fastapi.testclient import TestClient

        import finamt.tax.elster as elster_mod
        import finamt.ui.api as api

        self.FakeClient.calls = []
        self.FakeClient.fail = set()
        monkeypatch.setattr(elster_mod, "ElsterEricClient", self.FakeClient)
        monkeypatch.setenv("FINAMT_ERIC_HOME", str(tmp_path))
        inp = _inp()
        eur = _lines(E6000401="1000.00", E6004901="200.00")
        monkeypatch.setattr(
            api, "_est_report", lambda *a, **kw: (eur, generate_est(eur.gewinn, inp, YEAR))
        )
        c = TestClient(api.app)
        db = str(tmp_path / "finamt.db")
        r = c.put(
            "/taxpayer",
            params={"db": db},
            json={"name": "Ada Muster", "street": "Hauptstr. 1", "postcode": "10115",
                  "city": "Berlin", "tax_number": "21/815/08150"},
        )
        assert r.status_code == 200
        body = {"year": YEAR, "cert_path": "/tmp/x.pfx", "use_test": True}
        return c, db, body, eur

    def test_validate_only_checks_both(self, ctx):
        c, db, body, _ = ctx
        d = c.post("/tax/est/submit", params={"db": db}, json={**body, "validate_only": True}).json()
        assert d["success"] and d["euer_attached"]
        assert self.FakeClient.calls == ["validate_euer", "validate_est"]

    def test_submit_sends_euer_then_est(self, ctx):
        c, db, body, _ = ctx
        d = c.post("/tax/est/submit", params={"db": db}, json=body).json()
        assert d["success"]
        assert self.FakeClient.calls == ["validate_euer", "validate_est", "submit_euer", "submit_est"]
        assert d["parts"]["euer"]["telenummer"] == "TN-euer"
        assert d["telenummer"] == "TN-est"

    def test_production_is_no_longer_blocked(self, ctx):
        c, db, body, _ = ctx
        r = c.post("/tax/est/submit", params={"db": db}, json={**body, "use_test": False})
        assert r.status_code == 200 and r.json()["success"]
        subs = c.get("/submissions", params={"db": db}).json()["submissions"]
        assert sorted(s["type"] for s in subs) == ["est", "euer"]

    def test_euer_validation_failure_sends_nothing(self, ctx):
        c, db, body, _ = ctx
        self.FakeClient.fail = {"validate_euer"}
        d = c.post("/tax/est/submit", params={"db": db}, json=body).json()
        assert not d["success"] and d["error_message"].startswith("Anlage EÜR:")
        assert not any(call.startswith("submit") for call in self.FakeClient.calls)

    def test_est_send_failure_after_euer_is_reported(self, ctx):
        c, db, body, _ = ctx
        self.FakeClient.fail = {"submit_est"}
        d = c.post("/tax/est/submit", params={"db": db}, json=body).json()
        assert not d["success"]
        assert "already transmitted" in d["error_message"]

    def test_empty_euer_is_skipped(self, ctx, monkeypatch):
        import finamt.ui.api as api

        c, db, body, _ = ctx
        inp = _inp()
        empty = EURReport(year=YEAR)
        monkeypatch.setattr(api, "_est_report", lambda *a, **kw: (empty, generate_est(0, inp, YEAR)))
        d = c.post("/tax/est/submit", params={"db": db}, json=body).json()
        assert d["success"] and not d["euer_attached"]
        assert self.FakeClient.calls == ["validate_est", "submit_est"]

    def test_xml_preview_part_euer(self, ctx):
        c, db, body, _ = ctx
        r = c.post("/tax/est/xml", params={"db": db}, json={**body, "part": "euer"})
        assert r.status_code == 200 and b"<E77" in r.content
        assert c.post("/tax/est/xml", params={"db": db}, json={**body, "part": "x"}).status_code == 422
