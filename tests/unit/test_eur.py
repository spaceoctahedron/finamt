"""
tests/unit/test_eur.py
~~~~~~~~~~~~~~~~~~~~~~
Tests for finamt.tax.eur — generate_eur, EURReport, EURLinie.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from decimal import Decimal

from finamt.models import Counterparty, ReceiptCategory, ReceiptData, ReceiptType
from finamt.tax.eur import FIELDS, EURLinie, EURReport, generate_eur

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

YEAR = 2025


def _receipt(
    *,
    receipt_date: datetime | date | None = datetime(YEAR, 6, 15),
    total: str | None = "119.00",
    vat: str | None = "19.00",
    category: str = "software",
    subcategory: str | None = None,
    receipt_type: str = "purchase",
    currency: str = "EUR",
    private_use_share: str = "0",
    einfuhr_vat: str | None = None,
) -> ReceiptData:
    return ReceiptData(
        raw_text=f"Test receipt {uuid.uuid4()}",
        receipt_type=ReceiptType(receipt_type),
        counterparty=Counterparty(name="Test GmbH"),
        receipt_date=receipt_date,  # type: ignore[arg-type]
        total_amount=Decimal(total) if total else None,
        vat_amount=Decimal(vat) if vat else None,
        currency=currency,
        category=ReceiptCategory(category),
        subcategory=subcategory,
        private_use_share=Decimal(private_use_share),
        einfuhr_vat=Decimal(einfuhr_vat) if einfuhr_vat else None,
    )


def _sale(total: str = "119.00", vat: str | None = "19.00", **kw) -> ReceiptData:
    return _receipt(receipt_type="sale", category="services", total=total, vat=vat, **kw)


def _amount(report: EURReport, field_id: str) -> Decimal:
    for bucket in (report.einnahmen_lines, report.ausgaben_lines, report.memo_lines):
        if field_id in bucket:
            return bucket[field_id].amount
    return Decimal("0")


# ---------------------------------------------------------------------------
# Catalogue / data classes
# ---------------------------------------------------------------------------


class TestCatalogue:
    def test_field_ids_follow_eric_schema(self):
        assert all(fid.startswith("E60") and len(fid) == 8 for fid in FIELDS)

    def test_every_field_has_known_section(self):
        assert {f.section for f in FIELDS.values()} <= {"einnahmen", "ausgaben", "memo"}


class TestEURLinie:
    def test_to_dict_contains_required_keys(self):
        d = EURLinie(field_id="E6004405", label="EDV").to_dict()
        for key in ("field_id", "label", "section", "amount", "count", "entries", "note"):
            assert key in d

    def test_default_amounts_zero(self):
        ln = EURLinie(field_id="E6004901", label="Other")
        assert ln.amount == Decimal("0")
        assert ln.count == 0


# ---------------------------------------------------------------------------
# EURReport
# ---------------------------------------------------------------------------


class TestEURReport:
    def test_gewinn_empty_report(self):
        assert EURReport(year=YEAR).gewinn == Decimal("0")

    def test_gewinn_is_einnahmen_minus_ausgaben(self):
        r = EURReport(year=YEAR)
        r.einnahmen_lines["E6000401"] = EURLinie("E6000401", "Rev", amount=Decimal("500.00"))
        r.ausgaben_lines["E6004405"] = EURLinie("E6004405", "Sw", amount=Decimal("200.00"))
        assert r.gewinn == Decimal("300.00")

    def test_loss_is_negative(self):
        r = EURReport(year=YEAR)
        r.ausgaben_lines["E6004405"] = EURLinie("E6004405", "Sw", amount=Decimal("50.00"))
        assert r.gewinn == Decimal("-50.00")

    def test_to_dict_structure(self):
        d = EURReport(year=YEAR).to_dict()
        assert d["year"] == YEAR
        for key in ("gewinn", "total_einnahmen", "total_ausgaben", "einnahmen", "ausgaben"):
            assert key in d
        assert d["warnings"] == []

    def test_to_json_roundtrip_and_file(self, tmp_path):
        p = tmp_path / "eur.json"
        raw = EURReport(year=YEAR).to_json(p)
        assert json.loads(raw)["year"] == YEAR
        assert json.loads(p.read_text())["year"] == YEAR

    def test_summary_mentions_year(self):
        assert str(YEAR) in EURReport(year=YEAR).summary()


# ---------------------------------------------------------------------------
# Sales
# ---------------------------------------------------------------------------


class TestSales:
    def test_taxable_sale_net_and_output_vat(self):
        report = generate_eur([_sale("595.00", "95.00")], YEAR)
        assert _amount(report, "E6000401") == Decimal("500.00")
        assert _amount(report, "E6000601") == Decimal("95.00")

    def test_vat_free_sale(self):
        report = generate_eur([_sale("200.00", "0")], YEAR)
        assert _amount(report, "E6000501") == Decimal("200.00")
        assert "E6000601" not in report.einnahmen_lines

    def test_equipment_sale_is_anlagenverkauf(self):
        r = _receipt(receipt_type="sale", category="equipment", total="119.00", vat="19.00")
        report = generate_eur([r], YEAR)
        assert _amount(report, "E6000801") == Decimal("100.00")

    def test_kleinunternehmer_books_gross(self):
        report = generate_eur([_sale("119.00", "19.00")], YEAR, kleinunternehmer=True)
        assert _amount(report, "E6000101") == Decimal("119.00")
        assert "E6000401" not in report.einnahmen_lines
        assert "E6000601" not in report.einnahmen_lines


# ---------------------------------------------------------------------------
# Purchases
# ---------------------------------------------------------------------------


class TestPurchases:
    def test_net_expense_and_input_vat(self):
        report = generate_eur([_receipt(category="software")], YEAR)
        assert _amount(report, "E6004405") == Decimal("100.00")
        assert _amount(report, "E6005001") == Decimal("19.00")

    def test_kleinunternehmer_expense_is_gross_without_vorsteuer(self):
        report = generate_eur([_receipt(category="software")], YEAR, kleinunternehmer=True)
        assert _amount(report, "E6004405") == Decimal("119.00")
        assert "E6005001" not in report.ausgaben_lines

    def test_einfuhr_vat_counts_as_vorsteuer(self):
        r = _receipt(category="material", total="100.00", vat="0", einfuhr_vat="19.00")
        report = generate_eur([r], YEAR)
        assert _amount(report, "E6005001") == Decimal("19.00")

    def test_private_use_deducts_business_share_only(self):
        r = _receipt(category="telecommunication", private_use_share="0.5")
        report = generate_eur([r], YEAR)
        assert _amount(report, "E6003901") == Decimal("50.00")
        assert _amount(report, "E6005001") == Decimal("9.50")

    def test_multiple_receipts_accumulate(self):
        report = generate_eur([_receipt(), _receipt()], YEAR)
        line = report.ausgaben_lines["E6004405"]
        assert line.amount == Decimal("200.00")
        assert line.count == 2
        assert len(line.entries) == 2

    def test_missing_vat_info_treats_total_as_net(self):
        r = _receipt(category="other", total="80.00", vat=None)
        report = generate_eur([r], YEAR)
        assert _amount(report, "E6004901") == Decimal("80.00")

    def test_category_mapping(self):
        cases = {
            "material": "E6001601",
            "services": "E6001701",
            "telecommunication": "E6003901",
            "education": "E6004003",
            "marketing": "E6004501",
            "public_fees": "E6004402",
            "other": "E6004901",
        }
        for cat, fid in cases.items():
            report = generate_eur([_receipt(category=cat)], YEAR)
            assert fid in report.ausgaben_lines, cat

    def test_subcategory_mapping(self):
        cases = [
            ("services", "legal", "E6004801"),
            ("office", "rent", "E6003201"),
            ("car", "leasing", "E6005801"),
            ("car", "fuel", "E6006003"),
            ("travel", "accommodation", "E6004004"),
            ("travel", "per_diem", "E6005002"),
            ("financial", "interest", "E6004303"),
            ("marketing", "gifts", "E6004001"),
            ("education", "books", "E6004408"),
        ]
        for cat, sub, fid in cases:
            report = generate_eur([_receipt(category=cat, subcategory=sub)], YEAR)
            assert fid in report.ausgaben_lines, (cat, sub)

    def test_bewirtung_only_70_percent(self):
        r = _receipt(category="travel", subcategory="meals", total="119.00", vat="19.00")
        report = generate_eur([r], YEAR)
        assert _amount(report, "E6004101") == Decimal("70.00")
        assert {"code": "bewirtung", "count": 1} in report.warnings()


# ---------------------------------------------------------------------------
# Anlagevermögen
# ---------------------------------------------------------------------------


class TestAssets:
    def test_gwg_is_deducted_immediately(self):
        r = _receipt(category="equipment", subcategory="tools", total="476.00", vat="76.00")
        report = generate_eur([r], YEAR)
        assert _amount(report, "E6002301") == Decimal("400.00")
        assert report.assets == []

    def test_gwg_limit_is_net(self):
        # 800 € net (952 € gross) is still a GWG
        r = _receipt(category="equipment", subcategory="tools", total="952.00", vat="152.00")
        assert "E6002301" in generate_eur([r], YEAR).ausgaben_lines

    def test_computer_is_written_off_in_year_of_purchase(self):
        r = _receipt(category="equipment", subcategory="computer", total="2380.00", vat="380.00")
        report = generate_eur([r], YEAR)
        assert _amount(report, "E6002101") == Decimal("2000.00")
        assert report.assets[0].book_value_end == Decimal("0.00")

    def test_linear_afa_in_purchase_year_is_month_accurate(self):
        # 1300 net, 13 years, bought July → 6 months → 1300 * 6 / 156 = 50
        r = _receipt(
            receipt_date=datetime(YEAR, 7, 15),
            category="equipment",
            subcategory="furniture",
            total="1547.00",
            vat="247.00",
        )
        report = generate_eur([r], YEAR)
        assert _amount(report, "E6002101") == Decimal("50.00")
        asset = report.assets[0]
        assert asset.useful_life_years == 13
        assert asset.book_value_end == Decimal("1250.00")
        assert {"code": "afa_assumed", "count": 1} in report.warnings()

    def test_prior_year_asset_is_depreciated_in_report_year(self):
        r = _receipt(
            receipt_date=datetime(YEAR - 1, 7, 15),
            category="equipment",
            subcategory="furniture",
            total="1547.00",
            vat="247.00",
        )
        report = generate_eur([r], YEAR)
        assert _amount(report, "E6002101") == Decimal("100.00")  # full year
        assert report.assets[0].afa_before == Decimal("50.00")
        # purchase-year Vorsteuer must not be booked again
        assert "E6005001" not in report.ausgaben_lines

    def test_fully_depreciated_asset_is_ignored(self):
        r = _receipt(
            receipt_date=datetime(YEAR - 6, 1, 10),
            category="equipment",
            subcategory="tools",
            total="1190.00",
            vat="190.00",
        )
        report = generate_eur([r], YEAR)
        assert report.ausgaben_lines == {}
        assert report.assets == []

    def test_prior_year_computer_is_not_booked_again(self):
        r = _receipt(
            receipt_date=datetime(YEAR - 1, 3, 1),
            category="equipment",
            subcategory="computer",
            total="1190.00",
            vat="190.00",
        )
        assert generate_eur([r], YEAR).ausgaben_lines == {}

    def test_kleinunternehmer_gwg_limit_applies_to_gross(self):
        r = _receipt(category="equipment", subcategory="tools", total="952.00", vat="152.00")
        report = generate_eur([r], YEAR, kleinunternehmer=True)
        assert "E6002301" not in report.ausgaben_lines  # 952 € gross > 800 €
        assert "E6002101" in report.ausgaben_lines


# ---------------------------------------------------------------------------
# VAT settlements, owner movements, exclusions
# ---------------------------------------------------------------------------


class TestSettlementsAndExclusions:
    def test_vat_refund_is_betriebseinnahme(self):
        r = _receipt(
            receipt_type="sale",
            category="tax_settlement",
            subcategory="vat_refund",
            total="300.00",
            vat="0",
        )
        assert _amount(generate_eur([r], YEAR), "E6000701") == Decimal("300.00")

    def test_vat_payment_is_betriebsausgabe(self):
        r = _receipt(
            category="tax_settlement", subcategory="vat_payment", total="250.00", vat="0"
        )
        assert _amount(generate_eur([r], YEAR), "E6005101") == Decimal("250.00")

    def test_income_tax_is_excluded_from_profit(self):
        r = _receipt(category="tax_settlement", subcategory="income_tax", total="900.00", vat="0")
        report = generate_eur([r], YEAR)
        assert report.gewinn == Decimal("0")
        assert report.excluded[0].reason == "income_tax"

    def test_withdrawal_and_equity_are_memo_lines(self):
        w = _receipt(category="capital_movement", subcategory="withdrawal", total="500", vat="0")
        e = _receipt(category="capital_movement", subcategory="owner_equity", total="200", vat="0")
        report = generate_eur([w, e], YEAR)
        assert _amount(report, "E6006601") == Decimal("500.00")
        assert _amount(report, "E6006701") == Decimal("200.00")
        assert report.gewinn == Decimal("0")

    def test_donation_and_health_insurance_are_excluded(self):
        d = _receipt(category="donations", total="50.00", vat="0")
        h = _receipt(category="insurance", subcategory="health", total="300.00", vat="0")
        report = generate_eur([d, h], YEAR)
        assert {x.reason for x in report.excluded} == {"donation", "private_insurance"}
        assert report.ausgaben_lines == {}

    def test_foreign_currency_without_rate_is_excluded_with_warning(self):
        r = _receipt(currency="USD")
        report = generate_eur([r], YEAR)
        assert report.excluded[0].reason == "fx_rate_unavailable"
        assert report.excluded[0].currency == "USD"
        assert report.ausgaben_lines == {}
        assert {"code": "fx_unavailable", "count": 1} in report.warnings()

    def test_rate_lookup_returning_none_is_excluded(self):
        report = generate_eur([_receipt(currency="USD")], YEAR, fx_rate=lambda c, d: None)
        assert report.excluded[0].reason == "fx_rate_unavailable"

    def test_rate_lookup_raising_is_excluded(self):
        def boom(c, d):
            raise OSError("offline")

        report = generate_eur([_receipt(currency="USD")], YEAR, fx_rate=boom)
        assert report.excluded[0].reason == "fx_rate_unavailable"


# ---------------------------------------------------------------------------
# Foreign currency
# ---------------------------------------------------------------------------


class TestForeignCurrency:
    def test_purchase_is_converted_with_rate_of_receipt_date(self):
        seen: list[tuple[str, date]] = []

        def rate(cur: str, on: date) -> Decimal:
            seen.append((cur, on))
            return Decimal("0.5")

        r = _receipt(currency="USD", total="238.00", vat="38.00", category="software")
        report = generate_eur([r], YEAR, fx_rate=rate)
        assert seen == [("USD", date(YEAR, 6, 15))]
        # 238 USD * 0.5 = 119 EUR gross -> 100 net + 19 VAT
        assert _amount(report, "E6004405") == Decimal("100.00")
        assert _amount(report, "E6005001") == Decimal("19.00")
        assert report.excluded == []

    def test_conversion_is_recorded_and_noted_on_entries(self):
        r = _receipt(currency="USD", total="238.00", vat="38.00")
        report = generate_eur([r], YEAR, fx_rate=lambda c, d: Decimal("0.5"))
        rec = report.converted[0]
        assert (rec.currency, rec.amount, rec.rate, rec.amount_eur) == (
            "USD",
            Decimal("238.00"),
            Decimal("0.5"),
            Decimal("119.00"),
        )
        assert "USD 238.00 @ 0.5" in report.ausgaben_lines["E6004405"].entries[0].note
        assert {"code": "fx_converted", "count": 1} in report.warnings()
        assert report.to_dict()["converted"][0]["amount_eur"] == "119.00"

    def test_sale_is_converted(self):
        r = _sale("238.00", "38.00", currency="USD")
        report = generate_eur([r], YEAR, fx_rate=lambda c, d: 0.5)
        assert _amount(report, "E6000401") == Decimal("100.00")
        assert _amount(report, "E6000601") == Decimal("19.00")

    def test_original_receipt_is_not_modified(self):
        r = _receipt(currency="USD", total="238.00", vat="38.00")
        generate_eur([r], YEAR, fx_rate=lambda c, d: Decimal("0.5"))
        assert r.currency == "USD"
        assert r.total_amount == Decimal("238.00")
        assert r.vat_amount == Decimal("38.00")

    def test_prior_year_foreign_asset_is_converted_for_afa(self):
        r = _receipt(
            receipt_date=datetime(YEAR - 1, 7, 15),
            category="equipment",
            subcategory="furniture",
            currency="USD",
            total="3094.00",
            vat="494.00",
        )
        seen: list[date] = []

        def rate(cur: str, on: date) -> Decimal:
            seen.append(on)
            return Decimal("0.5")

        report = generate_eur([r], YEAR, fx_rate=rate)
        assert seen == [date(YEAR - 1, 7, 15)]
        # 3094 USD -> 1547 EUR gross -> 1300 net / 13 years = 100 per full year
        assert _amount(report, "E6002101") == Decimal("100.00")

    def test_prior_year_foreign_asset_without_rate_is_excluded(self):
        r = _receipt(
            receipt_date=datetime(YEAR - 1, 7, 15),
            category="equipment",
            subcategory="furniture",
            currency="USD",
        )
        report = generate_eur([r], YEAR)
        assert report.excluded[0].reason == "fx_rate_unavailable"

    def test_unrelated_prior_year_foreign_receipt_needs_no_lookup(self):
        calls: list[str] = []
        r = _receipt(receipt_date=datetime(YEAR - 1, 3, 1), currency="USD")
        report = generate_eur([r], YEAR, fx_rate=lambda c, d: calls.append(c))
        assert calls == []
        assert report.excluded == []
        assert report.converted == []

    def test_eur_receipts_never_trigger_a_lookup(self):
        calls: list[str] = []
        generate_eur([_receipt()], YEAR, fx_rate=lambda c, d: calls.append(c))
        assert calls == []


# ---------------------------------------------------------------------------
# Period handling
# ---------------------------------------------------------------------------


class TestPeriod:
    def test_empty_returns_zero_report(self):
        report = generate_eur([], YEAR)
        assert report.gewinn == Decimal("0")
        assert report.skipped_count == 0

    def test_no_date_is_skipped(self):
        report = generate_eur([_receipt(receipt_date=None)], YEAR)
        assert report.skipped_count == 1
        assert {"code": "skipped", "count": 1} in report.warnings()

    def test_no_amount_in_year_is_skipped(self):
        report = generate_eur([_receipt(total=None, vat=None)], YEAR)
        assert report.skipped_count == 1

    def test_other_years_are_ignored_silently(self):
        receipts = [
            _receipt(receipt_date=datetime(YEAR - 1, 12, 31)),
            _receipt(receipt_date=datetime(YEAR + 1, 1, 1)),
        ]
        report = generate_eur(receipts, YEAR)
        assert report.skipped_count == 0
        assert report.ausgaben_lines == {}

    def test_date_object_accepted(self):
        report = generate_eur([_receipt(receipt_date=date(YEAR, 3, 1))], YEAR)
        assert report.skipped_count == 0
        assert report.ausgaben_lines


# ---------------------------------------------------------------------------
# End to end profit
# ---------------------------------------------------------------------------


class TestGewinn:
    def test_vat_is_part_of_the_eur_but_cash_neutral(self):
        receipts = [
            _sale("1190.00", "190.00"),  # net 1000, VAT 190
            _receipt(category="software", total="357.00", vat="57.00"),  # net 300, VAT 57
        ]
        report = generate_eur(receipts, YEAR)
        assert report.total_einnahmen == Decimal("1190.00")  # 1000 + 190 USt
        assert report.total_ausgaben == Decimal("357.00")  # 300 + 57 Vorsteuer
        assert report.gewinn == Decimal("833.00")

    def test_without_vat_effect_after_settlement_gewinn_equals_net_difference(self):
        receipts = [
            _sale("1190.00", "190.00"),
            _receipt(category="software", total="357.00", vat="57.00"),
            # the resulting 133 € VAT liability is paid to the Finanzamt
            _receipt(category="tax_settlement", subcategory="vat_payment", total="133.00", vat="0"),
        ]
        assert generate_eur(receipts, YEAR).gewinn == Decimal("700.00")

    def test_field_totals_are_ordered_by_form(self):
        report = generate_eur([_sale(), _receipt()], YEAR)
        totals = report.field_totals()
        assert list(totals) == [f for f in FIELDS if f in totals]
        assert totals["E6000401"] == Decimal("100.00")

    def test_to_dict_is_json_serialisable(self):
        report = generate_eur([_sale(), _receipt()], YEAR)
        assert json.loads(json.dumps(report.to_dict()))["gewinn"] == str(report.gewinn)
