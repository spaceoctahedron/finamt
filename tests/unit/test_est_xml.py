"""Unit tests for the ESt E10 XML builder and the ESt API endpoints."""

from __future__ import annotations

from decimal import Decimal

import pytest
from lxml import etree

from finamt.tax.elster import ElsterConfig, ElsterXMLBuilder
from finamt.tax.est import ESTChild, ESTInput, generate_est
from finamt.tax.est_xml import ESTUnsupportedError, unsupported_sections

D = Decimal
YEAR = 2025


def _inp(**kw) -> ESTInput:
    base = dict(
        first_name="Ada",
        last_name="Muster",
        tax_id="12345678995",
        birth_date="01.02.1990",
        street="Hauptstr.",
        house_number="1",
        postal_code="10115",
        city="Berlin",
        religion="none",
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


def _build(report) -> etree._Element:
    xml = ElsterXMLBuilder(_cfg()).build_est(report, year=YEAR, use_test=True)
    return etree.fromstring(xml)


def _e10(root: etree._Element) -> etree._Element:
    return next(el for el in root.iter() if etree.QName(el).localname == "E10")


def _names(parent: etree._Element) -> list[str]:
    return [etree.QName(c).localname for c in parent]


def _text(root: etree._Element, local: str) -> list[str]:
    return [el.text for el in root.iter() if etree.QName(el).localname == local]


class TestEnvelope:
    def test_header_and_version(self):
        root = _build(generate_est(40_000, _inp(), YEAR))
        ns = {"e": "http://www.elster.de/elsterxml/schema/v11"}
        assert root.find(".//e:DatenArt", ns).text == "ESt"
        assert root.find(".//e:Verfahren", ns).text == "ElsterErklaerung"
        assert root.find(".//e:Testmerker", ns) is not None
        e10 = _e10(root)
        assert etree.QName(e10).namespace.endswith(f"/e10/v{YEAR}")
        assert e10.get("version") == str(YEAR)

    def test_section_order_and_vorsatz_last(self):
        inp = _inp(brutto_lohn=30_000, lohnsteuer=4_000, rv_beitraege=3_000, kv_beitraege=2_400,
                   pv_beitraege=500, spenden=100)
        e10 = _e10(_build(generate_est(10_000, inp, YEAR)))
        assert _names(e10) == ["ESt1A", "SA", "S", "N", "VOR", "Vorsatz"]

    def test_minimal_has_no_optional_sections(self):
        e10 = _e10(_build(generate_est(10_000, _inp(), YEAR)))
        assert _names(e10) == ["ESt1A", "S", "Vorsatz"]

    def test_gewinn_in_whole_euros(self):
        root = _build(generate_est(D("12345.99"), _inp(), YEAR))
        assert _text(root, "E0803202") == ["12345"]

    def test_loss_is_negative(self):
        root = _build(generate_est(D("-500"), _inp(), YEAR))
        assert _text(root, "E0803202") == ["-500"]

    def test_idnr_only_in_vorsatz(self):
        root = _build(generate_est(1_000, _inp(), YEAR))
        assert _text(root, "ID") == ["12345678995"]
        assert _text(root, "E0100081") == []

    def test_religion_code(self):
        root = _build(generate_est(1_000, _inp(religion="rk"), YEAR))
        assert _text(root, "E0100402") == ["03"]

    def test_iban_sets_account_holder(self):
        root = _build(generate_est(1_000, _inp(iban="de89 3704 0044 0532 0130 00"), YEAR))
        assert _text(root, "E0102102") == ["DE89370400440532013000"]
        assert _text(root, "E0102002") == []

    def test_employee_uses_an_block_and_money_format(self):
        inp = _inp(brutto_lohn="30000.5", lohnsteuer="4000.25", kv_beitraege=2_000, pv_beitraege=400)
        root = _build(generate_est(0, inp, YEAR))
        assert _text(root, "E0200204") == ["30000,50"]
        assert _text(root, "E0200304") == ["4000,25"]
        assert _text(root, "E2001203") == ["2000"]
        assert _text(root, "E2001805") == []

    def test_self_employed_uses_and_pers_block(self):
        root = _build(generate_est(20_000, _inp(kv_beitraege=3_000, pv_beitraege=600), YEAR))
        assert _text(root, "E2001805") == ["3000"]
        assert _text(root, "E2002105") == ["600"]

    def test_private_health_insurance_block(self):
        root = _build(generate_est(20_000, _inp(kv_beitraege=3_000, kv_private=True), YEAR))
        assert _text(root, "E2003104") == ["3000"]
        assert _text(root, "E2001805") == []

    def test_kirchensteuer_and_spenden(self):
        inp = _inp(religion="ev", kirchensteuer_gezahlt=500, kirchensteuer_erstattet=50, spenden=120)
        root = _build(generate_est(20_000, inp, YEAR))
        assert _text(root, "E0107601") == ["500"]
        assert _text(root, "E0107602") == ["50"]
        assert _text(root, "E0108103") == ["120"]
        assert _text(root, "E0108105") == ["120"]


class TestValidation:
    @pytest.mark.parametrize("missing", ["first_name", "last_name"])
    def test_requires_name(self, missing):
        with pytest.raises(ValueError, match="name"):
            _build(generate_est(1_000, _inp(**{missing: ""}), YEAR))

    def test_requires_address(self):
        with pytest.raises(ValueError, match="street"):
            _build(generate_est(1_000, _inp(street=""), YEAR))

    @pytest.mark.parametrize("tax_id", ["", "123", "1234567899x", "123456789012"])
    def test_requires_valid_tax_id(self, tax_id):
        with pytest.raises(ValueError, match="Identifikationsnummer"):
            _build(generate_est(1_000, _inp(tax_id=tax_id), YEAR))

    def test_bad_steuernummer(self):
        cfg = _cfg()
        cfg.steuernummer = ""
        cfg.bundesland_kz = ""
        with pytest.raises(ValueError, match="Steuernummer"):
            ElsterXMLBuilder(cfg).build_est(generate_est(1_000, _inp(), YEAR), year=YEAR)


class TestUnsupported:
    CASES = {
        "Anlage G": dict(income_type="G"),
        "Kind": dict(children=[ESTChild(first_name="K", birth_date="01.01.2020")]),
        "Anlage KAP": dict(kap_ertraege=2_000),
        "Anlage V": dict(vermietung_einnahmen=5_000),
        "Außergewöhnliche Belastungen": dict(agb_betrag=3_000),
        "Verlustvortrag": dict(verlustvortrag=1_000),
    }

    @pytest.mark.parametrize("name", sorted(CASES))
    def test_listed_and_rejected(self, name):
        report = generate_est(10_000, _inp(**self.CASES[name]), YEAR)
        assert name in unsupported_sections(report)
        with pytest.raises(ESTUnsupportedError, match=name):
            _build(report)

    def test_supported_data_not_listed(self):
        report = generate_est(10_000, _inp(brutto_lohn=1_000, spenden=50), YEAR)
        assert unsupported_sections(report) == []


class TestApi:
    @pytest.fixture()
    def client_db(self, tmp_path):
        from fastapi.testclient import TestClient

        from finamt.ui.api import app

        c = TestClient(app)
        db = str(tmp_path / "finamt.db")
        r = c.put(
            "/taxpayer",
            params={"db": db},
            json={"name": "Ada Muster", "street": "Hauptstr. 1", "postcode": "10115",
                  "city": "Berlin", "tax_number": "21/815/08150"},
        )
        assert r.status_code == 200
        return c, db

    def test_inputs_prefilled_from_taxpayer(self, client_db):
        c, db = client_db
        data = c.get("/tax/est/inputs", params={"year": YEAR, "db": db}).json()
        assert data["stored"] is False
        assert data["inputs"]["last_name"] == "Muster"
        assert data["inputs"]["first_name"] == "Ada"
        assert data["inputs"]["postal_code"] == "10115"

    def test_inputs_roundtrip_and_carry_over(self, client_db):
        c, db = client_db
        inp = c.get("/tax/est/inputs", params={"year": YEAR, "db": db}).json()["inputs"]
        inp.update(tax_id="12345678995", religion="ev", spenden="100")
        assert c.put("/tax/est/inputs", params={"db": db}, json={"year": YEAR, "inputs": inp}).status_code == 200
        again = c.get("/tax/est/inputs", params={"year": YEAR, "db": db}).json()
        assert again["stored"] and again["inputs"]["spenden"] == "100"
        nxt = c.get("/tax/est/inputs", params={"year": YEAR + 1, "db": db}).json()
        assert nxt["stored"] is False
        assert nxt["inputs"]["tax_id"] == "12345678995" and nxt["inputs"]["religion"] == "ev"
        assert nxt["inputs"]["spenden"] == "0"  # year-specific amounts do not carry over

    def test_calc_uses_posted_inputs(self, client_db):
        c, db = client_db
        r = c.post("/tax/est/calc", params={"db": db},
                   json={"year": YEAR, "inputs": {"brutto_lohn": "50000", "lohnsteuer": "7000"}})
        assert r.status_code == 200
        d = r.json()
        assert D(d["eink_nichtselbstaendig"]) > 0
        assert D(d["anrechenbar"]) == D("7000")
        assert d["unsupported_sections"] == []

    def test_calc_reports_unsupported(self, client_db):
        c, db = client_db
        d = c.post("/tax/est/calc", params={"db": db},
                   json={"year": YEAR, "inputs": {"kap_ertraege": "3000"}}).json()
        assert d["unsupported_sections"] == ["Anlage KAP"]

    def test_calc_rejects_garbage(self, client_db):
        c, db = client_db
        r = c.post("/tax/est/calc", params={"db": db},
                   json={"year": YEAR, "inputs": {"brutto_lohn": "abc"}})
        assert r.status_code == 422

    def test_xml_preview(self, client_db):
        c, db = client_db
        inp = {"first_name": "Ada", "last_name": "Muster", "street": "Hauptstr.", "postal_code": "10115",
               "city": "Berlin", "tax_id": "12345678995"}
        r = c.post("/tax/est/xml", params={"db": db}, json={"year": YEAR, "inputs": inp})
        assert r.status_code == 200
        assert b"<E10" in r.content

    def test_xml_preview_missing_tax_id_is_422(self, client_db):
        c, db = client_db
        r = c.post("/tax/est/xml", params={"db": db}, json={"year": YEAR})
        assert r.status_code == 422
        assert "Identifikationsnummer" in r.json()["detail"]
