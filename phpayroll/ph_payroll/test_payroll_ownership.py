# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Source-level payroll ownership, migration, and 13th-month tests.

These tests do not open a Frappe site and do not write payroll documents.
"""

from __future__ import unicode_literals

import configparser
import json
import tempfile
import unittest
from pathlib import Path

from phpayroll.ph_payroll.migration_classify import classify_historical_voucher
from phpayroll.ph_payroll.payroll_ownership import CANONICAL_PAYROLL_DOCTYPES
from phpayroll.ph_payroll.thirteenth_month_calc import (
	RUN_13TH,
	RUN_BONUS,
	RUN_REGULAR,
	RUN_REVIEW,
	RUN_SPECIAL,
	bonus_gross,
	contribution_basic_amount,
	duplicate_employee_groups,
	generation_decision,
	gross_entitlement,
	is_legacy_regular_run_type,
	legacy_contribution_run_type_sql,
	legacy_regular_run_type_sql,
	regular_period_occupied_sql,
	marginal_withholding,
	outstanding_gross,
	project_employee,
	recompute_allowed,
	regular_overlap_blocks,
	taxable_excess,
)
from phpayroll.scripts.check_duplicate_payroll_doctypes import check

TRAIN_BRACKETS = [
	{"from": 0, "to": 250000, "fixed": 0, "rate": 0},
	{"from": 250000, "to": 400000, "fixed": 0, "rate": 15},
	{"from": 400000, "to": 800000, "fixed": 22500, "rate": 20},
	{"from": 800000, "to": 2000000, "fixed": 102500, "rate": 25},
	{"from": 2000000, "to": 8000000, "fixed": 402500, "rate": 30},
	{"from": 8000000, "to": 0, "fixed": 2202500, "rate": 35},
]


def employee(name="EMP-1", **kwargs):
	payload = {
		"name": name,
		"employee_name": kwargs.pop("employee_name", "Ana Cruz"),
		"status": "Active",
		"company": "Employer A",
		"reporting_branch": "Branch A",
		"date_of_joining": "2026-01-01",
		"relieving_date": None,
	}
	payload.update(kwargs)
	return payload


def voucher(name, basic, branch="Branch A", docstatus=1, run_type="Regular", item_date="2026-06-15", **kwargs):
	items = kwargs.pop("items", None)
	if items is None:
		items = [{"date": item_date, "basic_pay": basic, "overtime_pay": kwargs.pop("overtime_pay", 0)}]
	return {
		"name": name,
		"docstatus": docstatus,
		"run_type": run_type,
		"branch": branch,
		"company": kwargs.pop("company", "Employer A"),
		"date_from": kwargs.pop("date_from", "2026-06-01"),
		"date_to": kwargs.pop("date_to", "2026-06-30"),
		"total_basic_pay": kwargs.pop("total_basic_pay", basic),
		"items": items,
	}


def project(vouchers, prior=None, person=None, **kwargs):
	return project_employee(
		person or employee(),
		vouchers,
		prior or [],
		kwargs.pop("accrual_from", "2026-01-01"),
		kwargs.pop("accrual_to", "2026-12-31"),
		kwargs.pop("entitlement_year", 2026),
		include_special=kwargs.pop("include_special", False),
		components=kwargs.pop("components", ["basic_pay"]),
		exemption=kwargs.pop("exemption", 90000),
		tax_enabled=kwargs.pop("tax_enabled", False),
		brackets=kwargs.pop("brackets", None),
		ytd_taxable=kwargs.pop("ytd_taxable", 0),
		is_mwe=kwargs.pop("is_mwe", False),
		duplicate_ids=kwargs.pop("duplicate_ids", None),
		percent=kwargs.pop("percent", None),
		payment_run_type=kwargs.pop("payment_run_type", None),
		payment_field=kwargs.pop("payment_field", None),
		other_benefits=kwargs.pop("other_benefits", 0),
		other_taxable=kwargs.pop("other_taxable", 0),
	)


class TestEntitlementMath(unittest.TestCase):
	def test_known_basic_amounts(self):
		self.assertEqual(gross_entitlement(144000), 12000)
		self.assertEqual(gross_entitlement(72000), 6000)
		self.assertEqual(gross_entitlement(36000), 3000)
		self.assertEqual(gross_entitlement(100000), 8333.33)
		self.assertEqual(project([voucher("V", 144000)])["gross_entitlement"], 12000)
		self.assertEqual(project([voucher("V", 72000)])["gross_entitlement"], 6000)
		self.assertEqual(project([voucher("V", 36000)])["gross_entitlement"], 3000)
		self.assertEqual(project([voucher("V", 100000)])["gross_entitlement"], 8333.33)

	def test_basic_only_policy_excludes_overtime(self):
		row = project([voucher("V", 120000, overtime_pay=20000)])
		self.assertEqual(row["gross_entitlement"], 10000)
		self.assertEqual(row["submitted_basic"], 120000)

	def test_branch_transfer_same_employer(self):
		row = project([
			voucher("A", 60000, branch="Branch A"),
			voucher("B", 84000, branch="Branch B"),
		])
		self.assertEqual(row["submitted_basic"], 144000)
		self.assertEqual(row["gross_entitlement"], 12000)

	def test_prior_payment_reduces_outstanding(self):
		prior = [{
			"name": "TM-1",
			"run_type": "13th Month",
			"docstatus": 1,
			"date_from": "2026-01-01",
			"date_to": "2026-06-30",
			"thirteenth_month_pay": 5000,
			"net_pay": 5000,
		}]
		row = project([voucher("V", 144000)], prior)
		self.assertEqual(row["gross_entitlement"], 12000)
		self.assertEqual(row["prior_13th_month"], 5000)
		self.assertEqual(row["outstanding_gross"], 7000)
		self.assertEqual(outstanding_gross(12000, 5000), 7000)

	def test_cancelled_and_draft_and_thirteenth_are_excluded_from_base(self):
		row = project([
			voucher("paid", 144000),
			voucher("cancelled", 999999, docstatus=2),
			voucher("draft", 50000, docstatus=0),
			voucher("thirteenth", 80000, run_type="13th Month"),
		])
		self.assertEqual(row["submitted_basic"], 144000)
		self.assertEqual(row["draft_basic"], 50000)
		self.assertEqual(row["potential_draft_entitlement"], gross_entitlement(50000))
		self.assertEqual(row["gross_entitlement"], 12000)

	def test_special_payroll_is_excluded_unless_enabled(self):
		rows = [voucher("regular", 120000), voucher("special", 24000, run_type="Special")]
		self.assertEqual(project(rows)["submitted_basic"], 120000)
		self.assertEqual(project(rows, include_special=True)["submitted_basic"], 144000)

	def test_calendar_year_boundary_uses_earning_dates(self):
		row = project([
			voucher("old", 50000, item_date="2025-12-31", date_from="2025-12-16", date_to="2026-01-15"),
			voucher("new", 12000, item_date="2026-01-02", date_from="2025-12-16", date_to="2026-01-15"),
		])
		self.assertEqual(row["submitted_basic"], 12000)

	def test_manual_basic_is_not_added_twice(self):
		row = project([
			voucher(
				"manual",
				120000,
				total_basic_pay=120000,
				items=[{"date": "2026-06-15", "basic_pay": 120000, "overtime_pay": 20000}],
			)
		])
		self.assertEqual(row["gross_entitlement"], 10000)
		self.assertFalse(any(warning["code"] == "header_item_mismatch" for warning in row["warnings"]))

	def test_header_mismatch_is_flagged_and_items_win(self):
		row = project([
			voucher(
				"drift",
				120000,
				total_basic_pay=125000,
				items=[{"date": "2026-06-15", "basic_pay": 120000}],
			)
		])
		self.assertEqual(row["submitted_basic"], 120000)
		self.assertTrue(any(warning["code"] == "header_item_mismatch" for warning in row["warnings"]))

	def test_other_employer_is_not_combined(self):
		row = project([
			voucher("home", 60000, company="Employer A"),
			voucher("other", 84000, company="Employer B"),
		])
		self.assertEqual(row["submitted_basic"], 60000)
		self.assertTrue(any(warning["code"] == "mixed_employer" for warning in row["warnings"]))
		self.assertEqual(row["decision"], "skip_review")

	def test_separated_employee_is_flagged(self):
		row = project(
			[voucher("V", 36000)],
			person=employee(status="Left", relieving_date="2026-08-01"),
		)
		self.assertEqual(row["gross_entitlement"], 3000)
		self.assertTrue(any(warning["code"] == "separated_employee" for warning in row["warnings"]))

	def test_duplicate_identity_blocks_generation(self):
		row = project([voucher("V", 144000)], duplicate_ids=["EMP-2"])
		self.assertEqual(row["decision"], "skip_review")
		groups = duplicate_employee_groups([
			{"name": "EMP-1", "employee_name": "Juan Dela Cruz", "company": "Employer A"},
			{"name": "EMP-2", "employee_name": "Juan dela Cruz", "company": "Employer A"},
			{"name": "EMP-3", "employee_name": "Juan Dela Cruz", "company": "Employer B"},
		])
		self.assertEqual(len(groups), 1)
		self.assertEqual({row["name"] for row in groups[0]}, {"EMP-1", "EMP-2"})
		chained = duplicate_employee_groups([
			{"name": "A", "employee_name": "Ana Cruz", "company": "Employer A"},
			{"name": "C", "employee_name": "Ana Maria Santos Cruz", "company": "Employer A"},
			{"name": "B", "employee_name": "Ana Maria Cruz", "company": "Employer A"},
		])
		self.assertEqual(len(chained), 1)
		self.assertEqual({row["name"] for row in chained[0]}, {"A", "B", "C"})

	def test_zero_earnings(self):
		row = project([])
		self.assertEqual(row["gross_entitlement"], 0)
		self.assertEqual(row["decision"], "skip_settled")
		self.assertTrue(any(warning["code"] == "zero_eligible_earnings" for warning in row["warnings"]))

	def test_taxable_excess_is_not_an_entitlement_cap(self):
		self.assertEqual(taxable_excess(0, 12000, 90000), 0)
		self.assertEqual(taxable_excess(0, 100000, 90000), 10000)
		self.assertEqual(taxable_excess(95000, 10000, 90000), 10000)
		row = project(
			[voucher("V", 1200000)],
			tax_enabled=True,
			brackets=TRAIN_BRACKETS,
			ytd_taxable=250000,
		)
		self.assertEqual(row["gross_entitlement"], 100000)
		self.assertEqual(row["taxable_excess"], 10000)
		self.assertEqual(row["withholding"], 1500)
		self.assertEqual(row["estimated_net"], 98500)
		self.assertEqual(marginal_withholding(TRAIN_BRACKETS, 250000, 10000), 1500)

	def test_later_payment_uses_prior_taxable_excess(self):
		prior = {
			"name": "P",
			"docstatus": 1,
			"run_type": "13th Month",
			"date_from": "2026-01-01",
			"date_to": "2026-06-30",
			"thirteenth_month_pay": 10000,
			"taxable_income": 10000,
			"net_pay": 10000,
		}
		row = project(
			[voucher("V", 1200000)],
			prior=[prior],
			tax_enabled=True,
			brackets=TRAIN_BRACKETS,
			ytd_taxable=240000,
		)
		self.assertEqual(row["outstanding_gross"], 90000)
		self.assertEqual(row["taxable_excess"], 10000)
		self.assertEqual(row["withholding"], 1500)

	def test_preview_is_stable(self):
		vouchers = [voucher("V", 144000)]
		self.assertEqual(project(vouchers), project(vouchers))

	def test_missing_payroll_month_is_reported(self):
		row = project([voucher("june", 10000, item_date="2026-06-15")])
		codes = [warning["code"] for warning in row["warnings"]]
		self.assertIn("missing_payroll", codes)

	def test_bonus_percent_scales_one_month_of_included_earnings(self):
		self.assertEqual(bonus_gross(144000, 100), 12000)
		self.assertEqual(bonus_gross(144000, 50), 6000)
		self.assertEqual(bonus_gross(100000, 100), 8333.33)
		self.assertEqual(bonus_gross(120000, 10), 1000)
		self.assertEqual(bonus_gross(144000, 0), 0)
		self.assertEqual(bonus_gross(144000, -10), 0)
		row = project(
			[voucher("V", 144000)],
			percent=50,
			payment_run_type=RUN_BONUS,
			payment_field="bonus_pay",
		)
		self.assertEqual(row["gross_entitlement"], 6000)
		self.assertEqual(row["bonus_percent"], 50.0)
		self.assertEqual(row["outstanding_gross"], 6000)
		self.assertEqual(row["decision"], "create_draft")

	def test_prior_bonus_reduces_outstanding_and_13th_month_does_not(self):
		prior_bonus = {
			"name": "B-1",
			"run_type": "Bonus",
			"docstatus": 1,
			"date_from": "2026-01-01",
			"date_to": "2026-06-30",
			"bonus_pay": 3000,
			"net_pay": 3000,
		}
		prior_13th = {
			"name": "TM-1",
			"run_type": "13th Month",
			"docstatus": 1,
			"date_from": "2026-01-01",
			"date_to": "2026-12-15",
			"thirteenth_month_pay": 12000,
			"net_pay": 12000,
		}
		row = project(
			[voucher("V", 144000)],
			prior=[prior_bonus, prior_13th],
			percent=100,
			payment_run_type=RUN_BONUS,
			payment_field="bonus_pay",
			other_benefits=12000,
		)
		self.assertEqual(row["gross_entitlement"], 12000)
		self.assertEqual(row["prior_13th_month"], 3000)
		self.assertEqual(row["outstanding_gross"], 9000)
		self.assertEqual(row["taxable_excess"], 0)

	def test_bonus_earnings_are_not_part_of_the_13th_month_base(self):
		row = project([
			voucher("paid", 144000),
			voucher("bonus", 80000, run_type="Bonus"),
		])
		self.assertEqual(row["submitted_basic"], 144000)
		self.assertEqual(row["gross_entitlement"], 12000)
		self.assertIsNone(row["bonus_percent"])

	def test_paid_bonus_consumes_exemption_without_reducing_13th_month(self):
		row = project(
			[voucher("V", 1200000)],
			other_benefits=100000,
			tax_enabled=False,
		)
		self.assertEqual(row["gross_entitlement"], 100000)
		self.assertEqual(row["outstanding_gross"], 100000)
		self.assertEqual(row["taxable_excess"], 100000)
		self.assertEqual(row["withholding"], 0)

	def test_bonus_shares_the_13th_month_exemption(self):
		row = project(
			[voucher("V", 1200000)],
			percent=100,
			payment_run_type=RUN_BONUS,
			payment_field="bonus_pay",
			other_benefits=100000,
			other_taxable=10000,
			tax_enabled=True,
			brackets=TRAIN_BRACKETS,
			ytd_taxable=240000,
		)
		self.assertEqual(row["gross_entitlement"], 100000)
		self.assertEqual(row["taxable_excess"], 100000)
		self.assertEqual(row["withholding"], 15000)
		self.assertEqual(row["estimated_net"], 85000)


class TestSafetyDecisions(unittest.TestCase):
	def test_generation_does_not_duplicate_a_settled_period(self):
		self.assertEqual(generation_decision(7000, [], False, True), "skip_duplicate_period")
		self.assertEqual(generation_decision(7000, [], True, False), "update_draft")
		self.assertEqual(generation_decision(7000, ["duplicate_identity"], False, False), "skip_review")
		self.assertEqual(generation_decision(0, [], False, False), "skip_settled")
		self.assertEqual(generation_decision(7000, [], False, False), "create_draft")

	def test_recompute_cannot_cross_run_types_or_submitted_documents(self):
		self.assertFalse(recompute_allowed(1, RUN_13TH, RUN_13TH))
		self.assertFalse(recompute_allowed(0, RUN_13TH, RUN_REGULAR))
		self.assertTrue(recompute_allowed(0, RUN_13TH, RUN_13TH))
		self.assertTrue(recompute_allowed(0, RUN_BONUS, RUN_BONUS))
		self.assertFalse(recompute_allowed(0, RUN_BONUS, RUN_13TH))
		self.assertFalse(recompute_allowed(0, RUN_13TH, RUN_BONUS))
		self.assertTrue(recompute_allowed(0, "", RUN_REGULAR))
		self.assertFalse(recompute_allowed(0, RUN_REGULAR, RUN_13TH))
		self.assertFalse(recompute_allowed(0, RUN_SPECIAL, RUN_REGULAR))

	def test_blank_run_type_matches_regular(self):
		for value in (None, "", "Regular"):
			self.assertTrue(is_legacy_regular_run_type(value))
		self.assertFalse(is_legacy_regular_run_type("13th Month"))
		self.assertFalse(is_legacy_regular_run_type("Bonus"))
		self.assertFalse(is_legacy_regular_run_type("Special"))
		self.assertFalse(is_legacy_regular_run_type("Review"))
		regular_sql = legacy_regular_run_type_sql("run_type")
		self.assertIn("run_type = ''", regular_sql)
		self.assertIn("IS NULL", regular_sql)
		contribution_sql = legacy_contribution_run_type_sql("pv.run_type")
		self.assertIn("pv.run_type = ''", contribution_sql)
		self.assertNotIn("13th Month", contribution_sql)
		self.assertNotIn("Bonus", contribution_sql)

	def test_bonus_is_not_a_contribution_base(self):
		self.assertEqual(contribution_basic_amount([
			{"run_type": "Bonus", "docstatus": 1, "date_from": "2026-06-01", "date_to": "2026-06-30", "total_basic_pay": 50000},
			{"run_type": "13th Month", "docstatus": 1, "date_from": "2026-06-01", "date_to": "2026-06-30", "total_basic_pay": 40000},
			{"run_type": "Regular", "docstatus": 1, "date_from": "2026-06-01", "date_to": "2026-06-15", "total_basic_pay": 8000},
		], "2026-06-01", "2026-06-30"), 8000)

	def test_thirteenth_month_does_not_block_regular_payroll(self):
		self.assertFalse(regular_overlap_blocks(RUN_13TH))
		self.assertFalse(regular_overlap_blocks(RUN_BONUS))
		self.assertFalse(regular_overlap_blocks(RUN_SPECIAL))
		self.assertTrue(regular_overlap_blocks(RUN_REGULAR))
		self.assertTrue(regular_overlap_blocks(""))
		self.assertTrue(regular_overlap_blocks(RUN_REVIEW))
		self.assertIn("'Review'", regular_period_occupied_sql("run_type"))
		self.assertNotIn("Review", legacy_regular_run_type_sql("run_type"))

	def test_preview_function_does_not_write(self):
		source = Path(__file__).resolve().parents[1].joinpath(
			"ph_payroll", "thirteenth_month_run.py"
		).read_text()
		preview = source.split("def preview_13th_month", 1)[1].split("def generate_13th_month", 1)[0]
		for token in (".insert(", ".save(", "UPDATE ", "DELETE "):
			self.assertNotIn(token, preview)
		generate = source.split("def generate_13th_month", 1)[1].split("def populate_13th_month_voucher", 1)[0]
		self.assertIn("frappe.db.savepoint(savepoint)", generate)
		self.assertIn("frappe.db.rollback(save_point=savepoint)", generate)
		self.assertIn('"ph_13th_batch"', source)
		self.assertIn("FOR UPDATE", source)
		self.assertIn("get_user_permissions(frappe.session.user)", source)
		self.assertNotIn("get_user_permissions()", source)
		tax = source.split("def _tax_enabled", 1)[1].split("def _tax_brackets_for_employee", 1)[0]
		self.assertIn("get_withholding_config", tax)
		self.assertNotIn("get_single_value(", tax)
		settings = Path(__file__).resolve().parents[1].joinpath(
			"ph_payroll", "doctype", "payroll_settings", "payroll_settings.py"
		).read_text()
		defaults = settings.split("def get_defaults_for_13th_month", 1)[1]
		self.assertIn('getattr(doc, "enable_13th_month"', defaults)
		self.assertIn('getattr(doc, "include_special_in_13th_month_base"', defaults)
		self.assertNotIn("doc.enable_13th_month", defaults)
		withholding = settings.split("def get_withholding_config", 1)[1].split(
			"def get_defaults_for_13th_month", 1
		)[0]
		self.assertIn('getattr(doc, "income_tax_enabled"', withholding)
		self.assertNotIn("get_single_value(", withholding)
		bonus = Path(__file__).resolve().parents[1].joinpath("ph_payroll", "bonus_run.py").read_text()
		bonus_preview = bonus.split("def preview_bonus", 1)[1].split("def generate_bonus", 1)[0]
		for token in (".insert(", ".save(", "UPDATE ", "DELETE "):
			self.assertNotIn(token, bonus_preview)
		self.assertIn('"ph_bonus_batch"', bonus)
		self.assertIn("normalize_bonus_percent", bonus_preview)
		regular = Path(__file__).resolve().parents[1].joinpath(
			"ph_payroll", "doctype", "payroll_voucher", "payroll_voucher.py"
		).read_text()
		populate = regular.split("def populate_items", 1)[1].split("\ndef ", 1)[0]
		self.assertIn("voucher.run_type = RUN_TYPE_REGULAR", populate)
		self.assertIn("ORDER BY docstatus DESC, CASE WHEN IFNULL(run_type, '') IN ('', 'Regular') THEN 0", regular)

	def test_review_basic_uses_submitted_uncovered_days(self):
		window = ("2026-06-01", "2026-06-30")
		self.assertEqual(contribution_basic_amount([
			{"run_type": "Review", "docstatus": 1, "date_from": "2026-06-01", "date_to": "2026-06-15", "total_basic_pay": 8000},
		], *window), 8000)
		self.assertEqual(contribution_basic_amount([
			{"run_type": "Regular", "docstatus": 1, "date_from": "2026-06-01", "date_to": "2026-06-15", "total_basic_pay": 8000},
			{"run_type": "Review", "docstatus": 1, "date_from": "2026-06-01", "date_to": "2026-06-15", "total_basic_pay": 8000},
		], *window), 8000)
		self.assertEqual(contribution_basic_amount([
			{"run_type": "Regular", "docstatus": 0, "date_from": "2026-06-01", "date_to": "2026-06-15", "total_basic_pay": 9000},
			{"run_type": "Review", "docstatus": 1, "date_from": "2026-06-01", "date_to": "2026-06-15", "total_basic_pay": 8000},
		], *window), 8000)
		self.assertEqual(contribution_basic_amount([
			{"run_type": "Review", "docstatus": 0, "date_from": "2026-06-01", "date_to": "2026-06-15", "total_basic_pay": 8000},
			{"run_type": "Review", "docstatus": 2, "date_from": "2026-06-01", "date_to": "2026-06-15", "total_basic_pay": 8000},
		], *window), 0)
		partial = contribution_basic_amount([
			{"run_type": "Regular", "docstatus": 1, "date_from": "2026-06-01", "date_to": "2026-06-15", "total_basic_pay": 15000},
			{
				"run_type": "Review",
				"docstatus": 1,
				"date_from": "2026-06-01",
				"date_to": "2026-06-30",
				"total_basic_pay": 30000,
				"items": [
					{"date": "2026-06-10", "basic_pay": 15000},
					{"date": "2026-06-20", "basic_pay": 15000},
				],
			},
		], *window)
		self.assertEqual(partial, 30000)
		crossed = contribution_basic_amount([
			{
				"run_type": "Review",
				"docstatus": 1,
				"date_from": "2026-06-01",
				"date_to": "2026-06-30",
				"total_basic_pay": 30000,
				"items": [
					{"date": "2026-06-10", "basic_pay": 10000},
					{"date": "2026-06-20", "basic_pay": 20000},
				],
			},
		], "2026-06-01", "2026-06-16")
		self.assertEqual(crossed, 10000)
		current_cutoff = {
			"run_type": "Review",
			"docstatus": 1,
			"date_from": "2026-06-01",
			"date_to": "2026-06-30",
			"total_basic_pay": 30000,
			"items": [
				{"date": "2026-06-10", "basic_pay": 4000},
				{"date": "2026-06-16", "basic_pay": 5000},
				{"date": "2026-06-20", "basic_pay": 6000},
			],
		}
		self.assertEqual(contribution_basic_amount(
			[current_cutoff], "2026-06-01", "2026-06-30", skip_dates=["2026-06-16"]
		), 10000)
		self.assertEqual(contribution_basic_amount(
			[current_cutoff], "2026-06-01", "2026-06-30", skip_span=("2026-06-16", "2026-06-30")
		), 4000)
		header_only = {
			"run_type": "Review",
			"docstatus": 1,
			"date_from": "2026-06-01",
			"date_to": "2026-06-30",
			"total_basic_pay": 30000,
		}
		self.assertEqual(contribution_basic_amount(
			[header_only], "2026-06-01", "2026-06-30", skip_span=("2026-06-16", "2026-06-30")
		), 15000)
		self.assertEqual(contribution_basic_amount(
			[header_only], "2026-06-01", "2026-06-30", skip_dates=["2026-06-16"]
		), 29000)
		self.assertEqual(contribution_basic_amount(
			[{
				"run_type": "Review",
				"docstatus": 1,
				"date_from": "2026-06-16",
				"date_to": "2026-06-30",
				"total_basic_pay": 10000,
			}],
			"2026-06-01",
			"2026-06-30",
			skip_span=("2026-06-16", "2026-06-30"),
		), 0)

	def test_unsupported_run_type_is_rewritten_to_review(self):
		patch = Path(__file__).resolve().parents[1].joinpath(
			"patches", "claim_canonical_payroll_schema.py"
		).read_text()
		review_update = patch.split("SET run_type = 'Review'", 1)[1].split("continue", 1)[0]
		self.assertIn("!= 'Review'", review_update)
		self.assertNotIn("IN ('', 'Regular')", review_update)


class TestMigrationClassification(unittest.TestCase):
	def test_legacy_blank_without_thirteenth_evidence_is_regular(self):
		decision = classify_historical_voucher("EMP 2026-11-30", "", total_basic_pay=15000)
		self.assertEqual(decision["action"], "set")
		self.assertEqual(decision["run_type"], "Regular")

	def test_populated_run_type_is_preserved(self):
		for run_type in ("13th Month", "Bonus", "Special", "Review"):
			decision = classify_historical_voucher("legacy name", run_type, total_basic_pay=15000)
			self.assertEqual(decision["action"], "preserve")
			self.assertEqual(decision["run_type"], run_type)
		regular = classify_historical_voucher("legacy name", "Regular", total_basic_pay=15000)
		self.assertEqual(regular["action"], "preserve")

	def test_defaulted_regular_with_thirteenth_evidence_is_corrected(self):
		decision = classify_historical_voucher("legacy name", "Regular", thirteenth_month_pay=12000)
		self.assertEqual(decision["action"], "set")
		self.assertEqual(decision["run_type"], "13th Month")

	def test_thirteenth_month_evidence_is_not_marked_regular(self):
		decision = classify_historical_voucher("EMP 2026-12-15", "", thirteenth_month_pay=12000)
		self.assertEqual(decision["run_type"], "13th Month")

	def test_bonus_name_is_not_marked_regular(self):
		decision = classify_historical_voucher("EMP-2026-12-31-Bonus", "")
		self.assertEqual(decision["action"], "set")
		self.assertEqual(decision["run_type"], "Bonus")
		mixed = classify_historical_voucher("EMP-2026-12-31-Bonus", "", total_basic_pay=1000)
		self.assertEqual(mixed["action"], "review")

	def test_mixed_evidence_is_not_silently_classified(self):
		decision = classify_historical_voucher(
			"EMP 2026-12-15", "", thirteenth_month_pay=12000, total_basic_pay=1000
		)
		self.assertEqual(decision["action"], "review")
		self.assertEqual(decision["run_type"], "Review")

	def test_second_pass_does_not_reclassify(self):
		first = classify_historical_voucher("EMP 2026-11-30", "")
		second = classify_historical_voucher("EMP 2026-11-30", first["run_type"], total_basic_pay=15000)
		self.assertEqual(second["action"], "preserve")


class TestOwnershipCheck(unittest.TestCase):
	def test_patches_txt_keeps_section_headers_out_of_the_patch_list(self):
		# Frappe v16 parses patches.txt with ConfigParser. A file that starts
		# with a patch name raises MissingSectionHeaderError. Migrate then
		# runs every line, including the literal "[post_model_sync]", and
		# fails with App [post_model_sync] is not installed.
		patches_file = Path(__file__).resolve().parents[1] / "patches.txt"
		parser = configparser.ConfigParser(allow_no_value=True, delimiters="\n")
		parser.optionxform = str
		parsed = parser.read(patches_file)
		self.assertTrue(parsed)
		self.assertEqual(parser.sections(), ["pre_model_sync", "post_model_sync"])
		pre = list(parser["pre_model_sync"])
		post = list(parser["post_model_sync"])
		for header in ("[pre_model_sync]", "[post_model_sync]"):
			self.assertNotIn(header, pre)
			self.assertNotIn(header, post)
		self.assertEqual(
			post,
			[
				"phpayroll.patches.merge_hr_overtime_type",
				"phpayroll.patches.claim_canonical_payroll_schema",
			],
		)
		self.assertIn("phpayroll.patches.set_payroll_voucher_run_type_default", pre)
		self.assertIn("phpayroll.patches.backfill_payroll_holiday_rates", pre)
		self.assertIn("phpayroll.patches.fix_role_name_field", pre)
		self.assertNotIn("phpayroll.patches.claim_canonical_payroll_schema", pre)

	def test_detector_flags_a_duplicate_doctype(self):
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			ph = root / "ph"
			bz = root / "bz"
			self._write_doctype(ph, "Payroll Voucher", "PH Payroll")
			for name in CANONICAL_PAYROLL_DOCTYPES:
				if name != "Payroll Voucher":
					self._write_doctype(ph, name, "PH Payroll")
			self._write_doctype(bz, "Payroll Voucher", "Belizzo")
			errors = check(ph, bz)
			self.assertTrue(any("Payroll Voucher" in error and "Belizzo" in error for error in errors))

	def test_detector_accepts_a_single_owner(self):
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			ph = root / "ph"
			bz = root / "bz" / "belizzo" / "doctype" / "unrelated"
			bz.mkdir(parents=True)
			for name in CANONICAL_PAYROLL_DOCTYPES:
				self._write_doctype(ph, name, "PH Payroll")
			(bz / "unrelated.json").write_text(json.dumps({"doctype": "DocType", "name": "Cash Deposit", "module": "Belizzo"}))
			self.assertEqual(check(ph, root / "bz"), [])

	def _write_doctype(self, root, name, module):
		folder = root / "module" / "doctype" / name.lower().replace(" ", "_")
		folder.mkdir(parents=True, exist_ok=True)
		payload = {"doctype": "DocType", "name": name, "module": module}
		(folder / (name.lower().replace(" ", "_") + ".json")).write_text(json.dumps(payload))


if __name__ == "__main__":
	unittest.main()
