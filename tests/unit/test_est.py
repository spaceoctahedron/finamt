"""Unit tests for finamt.tax.est (Einkommensteuer)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from finamt.tax.est import (
    YEAR_PARAMS,
    ESTChild,
    ESTInput,
    generate_est,
    params_for,
    soli_amount,
    tarif,
)

D = Decimal


@pytest.mark.parametrize("year", sorted(YEAR_PARAMS))
class TestTarif:
    def test_zero_up_to_grundfreibetrag(self, year):
        p = YEAR_PARAMS[year]
        assert tarif(D(p.grundfreibetrag), p) == 0
        assert tarif(D(1), p) == 0

    def test_starts_above_grundfreibetrag(self, year):
        p = YEAR_PARAMS[year]
        assert tarif(D(p.grundfreibetrag + 1000), p) > 0

    def test_monotone_and_continuous_at_zone_edges(self, year):
        p = YEAR_PARAMS[year]
        for edge in (p.zone2_end, p.zone3_end, p.zone4_end):
            below, above = tarif(D(edge), p), tarif(D(edge + 1), p)
            assert 0 <= above - below <= 2  # no jump between the zones

    def test_top_rate_zone(self, year):
        p = YEAR_PARAMS[year]
        a, b = tarif(D(400_000), p), tarif(D(500_000), p)
        assert b - a == 45_000  # 45 % Reichensteuer


def test_tarif_2025_reference_values():
    p = YEAR_PARAMS[2025]
    assert tarif(D(12_096), p) == 0
    assert tarif(D(50_000), p) == 10_691
    assert tarif(D(100_000), p) == 31_088  # 0.42 * 100000 - 10911.92


def test_params_fallback_flag():
    assert params_for(2025)[1] is True
    assert params_for(2031)[1] is False
    assert params_for(2031)[0] is YEAR_PARAMS[max(YEAR_PARAMS)]


def test_soli_freigrenze_and_milderung():
    p = YEAR_PARAMS[2025]
    assert soli_amount(D(19_950), p) == 0
    # inside the Milderungszone: 11.9 % of the excess, below 5.5 % of the tax
    assert soli_amount(D(20_000), p) == D("5.95")
    # far above: full 5.5 %
    assert soli_amount(D(50_000), p) == D("2750.00")


class TestGenerate:
    def test_profit_only(self):
        r = generate_est(D(40_000), ESTInput(), 2025)
        assert r.eink_selbstaendig == 40_000
        assert r.gesamtbetrag_einkuenfte == 40_000
        # only the Sonderausgaben-Pauschbetrag (36 EUR) applies
        assert r.sonderausgaben_total == 36
        assert r.zve == 39_964
        assert r.est_festgesetzt == tarif(D(39_964), YEAR_PARAMS[2025])
        assert r.kirchensteuer == 0
        assert r.remaining == r.summe_steuer  # nothing paid yet

    def test_loss_gives_no_tax(self):
        r = generate_est(D(-5_000), ESTInput(), 2025)
        assert r.zve == 0
        assert r.est_festgesetzt == 0
        assert r.summe_steuer == 0
        assert "loss_from_eur" in r.warning_codes

    def test_vorsorge_deduction(self):
        inp = ESTInput(rv_beitraege=5_000, kv_beitraege=3_600, pv_beitraege=800, sonstige_vorsorge=500)
        r = generate_est(D(50_000), inp, 2025)
        assert r.altersvorsorge == 5_000
        assert r.kv_pv_basis == 4_400
        # basis KV/PV already exceed the 2.800 cap → no extra deduction
        assert r.sonstige_vorsorge_abziehbar == 0
        assert r.vorsorge_total == 9_400

    def test_sonstige_vorsorge_up_to_cap(self):
        inp = ESTInput(kv_beitraege=1_000, sonstige_vorsorge=3_000)
        r = generate_est(D(30_000), inp, 2025)
        assert r.kv_pv_basis == 1_000
        assert r.sonstige_vorsorge_abziehbar == 1_800  # 2.800 cap − 1.000 basis

    def test_krankengeld_reduction(self):
        inp = ESTInput(kv_beitraege=5_000, kv_krankengeld_anteil=5_000)
        r = generate_est(D(30_000), inp, 2025)
        assert r.kv_pv_basis == 4_800  # −4 %

    def test_altersvorsorge_capped(self):
        r = generate_est(D(100_000), ESTInput(rv_beitraege=40_000), 2025)
        assert r.altersvorsorge == YEAR_PARAMS[2025].altersvorsorge_hoechstbetrag

    def test_church_tax_rates(self):
        berlin = ESTInput(religion="ev", bundesland_kz="11")
        bayern = ESTInput(religion="rk", bundesland_kz="09")
        assert berlin.kirchensteuer_rate == D("0.09")
        assert bayern.kirchensteuer_rate == D("0.08")
        r = generate_est(D(60_000), berlin, 2025)
        assert r.kirchensteuer == (r.est_tarif * D("0.09")).quantize(D("0.01"))

    def test_employment_income_and_credit(self):
        inp = ESTInput(brutto_lohn=30_000, lohnsteuer=3_000, lohn_soli=0)
        r = generate_est(D(10_000), inp, 2025)
        assert r.eink_nichtselbstaendig == 30_000 - 1_230  # Arbeitnehmer-Pauschbetrag
        assert r.anrechenbar == 3_000
        assert r.remaining == r.summe_steuer - 3_000

    def test_prepayments_reduce_remaining(self):
        base = generate_est(D(50_000), ESTInput(), 2025)
        paid = generate_est(D(50_000), ESTInput(vorauszahlungen=2_000), 2025)
        assert paid.remaining == base.remaining - 2_000

    def test_spenden_are_limited_to_20_percent(self):
        r = generate_est(D(10_000), ESTInput(spenden=5_000), 2025)
        assert r.spenden_abziehbar == 2_000
        assert "spenden_limited" in r.warning_codes

    def test_agb_below_zumutbare_belastung(self):
        r = generate_est(D(40_000), ESTInput(agb_betrag=1_000), 2025)
        assert r.agb_zumutbar > 1_000
        assert r.agb_abziehbar == 0

    def test_agb_above_zumutbare_belastung(self):
        r = generate_est(D(40_000), ESTInput(agb_betrag=5_000), 2025)
        # 5 % of 15.340 + 6 % of 24.660 = 767 + 1479.60
        assert r.agb_zumutbar == D("2246.60")
        assert r.agb_abziehbar == D("2753.40")

    def test_rental_income(self):
        r = generate_est(D(0), ESTInput(vermietung_einnahmen=12_000, vermietung_werbungskosten=4_000), 2025)
        assert r.eink_vermietung == 8_000

    def test_kapital_abgeltungsteuer_with_credit(self):
        r = generate_est(D(0), ESTInput(kap_ertraege=3_000, kap_steuer_einbehalten=0), 2025)
        # 25 % of (3.000 − 1.000) = 500, + 5.5 % Soli = 527.50
        assert r.abgeltungsteuer == D("527.50")
        assert r.remaining == D("527.50")
        withheld = generate_est(D(0), ESTInput(kap_ertraege=3_000, kap_steuer_einbehalten=527.50), 2025)
        assert withheld.remaining == 0
        assert "kap_simplified" in withheld.warning_codes

    def test_alleinerziehend_entlastungsbetrag(self):
        kids = [ESTChild(share=D(1)), ESTChild(share=D(1))]
        r = generate_est(D(50_000), ESTInput(alleinerziehend=True, children=kids), 2025)
        assert r.entlastungsbetrag == 4_260 + 240

    def test_alleinerziehend_without_child_is_ignored(self):
        r = generate_est(D(50_000), ESTInput(alleinerziehend=True), 2025)
        assert r.entlastungsbetrag == 0
        assert "alleinerziehend_without_child" in r.warning_codes

    def test_kinder_guenstigerpruefung(self):
        # high income: the Freibetrag beats Kindergeld → Kindergeld is added back
        kid = [ESTChild(share=D("0.5"))]
        high = generate_est(D(150_000), ESTInput(children=kid), 2025)
        assert high.kinder_guenstiger is True
        assert high.est_festgesetzt == high.est_tarif + high.kindergeld
        # low income: Kindergeld is better
        low = generate_est(D(20_000), ESTInput(children=kid), 2025)
        assert low.kinder_guenstiger is False
        assert low.est_festgesetzt == low.est_tarif

    def test_unknown_year_warns(self):
        r = generate_est(D(10_000), ESTInput(), 2040)
        assert "tariff_year_fallback" in r.warning_codes

    def test_to_dict_roundtrip(self):
        inp = ESTInput(first_name="Ada", children=[ESTChild(first_name="Bo")])
        r = generate_est(D(10_000), inp, 2025)
        d = r.to_dict()
        assert d["year"] == 2025
        assert d["inputs"]["first_name"] == "Ada"
        assert ESTInput.from_dict(d["inputs"]).children[0].first_name == "Bo"
        assert "Einkommensteuer 2025" in r.summary()

    def test_from_dict_accepts_german_decimal_strings(self):
        inp = ESTInput.from_dict({"spenden": "1.234,50", "religion": "bogus"})
        assert inp.spenden == D("1234.50")
        assert inp.religion == "none"
