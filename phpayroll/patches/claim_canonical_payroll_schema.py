# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Claim canonical payroll schema and classify historical run types.

post_model_sync

The earlier patch set_payroll_voucher_run_type_default is already recorded on
production and returns without writing when run_type is missing. This patch
does not depend on it running again.

It does not rename vouchers, recompute amounts, or rebuild deductions.
"""

from __future__ import unicode_literals

import frappe
from frappe import _

from phpayroll.ph_payroll.migration_classify import classify_historical_voucher
from phpayroll.ph_payroll.payroll_ownership import (
	CANONICAL_MODULE,
	CANONICAL_PAYROLL_DOCTYPES,
	DEDUCTION_COLUMNS,
	PAYROLL_ITEM_COLUMNS,
	PAYROLL_VOUCHER_COLUMNS,
	restore_standard_permissions,
)


def execute():
	restore_standard_permissions()
	_require_ownership()
	_require_columns()
	before = _baseline()
	summary = _classify_run_types()
	after = _baseline()
	_assert_unchanged(before, after)
	_print_summary(summary, before)
	if summary["prerequisites_failed"]:
		frappe.throw(summary["message"])


def _require_ownership():
	for name in CANONICAL_PAYROLL_DOCTYPES:
		if not frappe.db.exists("DocType", name):
			frappe.throw(_("Canonical DocType {0} is missing after schema sync.").format(name))
		module = frappe.db.get_value("DocType", name, "module")
		if module != CANONICAL_MODULE:
			frappe.throw(
				_("DocType {0} is owned by {1}. PH Payroll must own it before classification.").format(
					name, module
				)
			)
	deduction_field = frappe.db.get_value(
		"DocField",
		{"parent": "Payroll Voucher", "fieldname": "deductions"},
		"options",
	)
	if deduction_field != "Payroll Voucher Deductions":
		frappe.throw(_("Payroll Voucher.deductions is not linked to Payroll Voucher Deductions."))


def _require_columns():
	missing = []
	for column in PAYROLL_VOUCHER_COLUMNS:
		if not frappe.db.has_column("Payroll Voucher", column):
			missing.append("Payroll Voucher." + column)
	for column in PAYROLL_ITEM_COLUMNS:
		if not frappe.db.has_column("Payroll Item", column):
			missing.append("Payroll Item." + column)
	for column in DEDUCTION_COLUMNS:
		if not frappe.db.has_column("Payroll Voucher Deductions", column):
			missing.append("Payroll Voucher Deductions." + column)
	if missing:
		frappe.throw(
			_("Payroll schema is missing columns after sync: {0}").format(", ".join(missing))
		)


def _baseline():
	vouchers = frappe.db.sql(
		"""
		SELECT COUNT(*) AS records,
			COALESCE(SUM(total_basic_pay), 0) AS basic_pay,
			COALESCE(SUM(net_pay), 0) AS net_pay,
			COALESCE(SUM(total_overtime_pay), 0) AS overtime_pay,
			COALESCE(SUM(total_holiday_pay), 0) AS holiday_pay,
			COALESCE(SUM(total_incentive), 0) AS incentive,
			COALESCE(SUM(less_cash_advance), 0) AS cash_advance
		FROM `tabPayroll Voucher`
		""",
		as_dict=True,
	)[0]
	items = frappe.db.sql("SELECT COUNT(*) FROM `tabPayroll Item`")[0][0]
	deductions = frappe.db.sql(
		"""
		SELECT COUNT(*) AS records, COALESCE(SUM(amount), 0) AS amount
		FROM `tabPayroll Voucher Deductions`
		""",
		as_dict=True,
	)[0]
	orphans = frappe.db.sql(
		"""
		SELECT COUNT(*)
		FROM `tabPayroll Voucher Deductions` child
		LEFT JOIN `tabPayroll Voucher` parent ON parent.name = child.parent
		WHERE parent.name IS NULL
		"""
	)[0][0]
	return {
		"vouchers": vouchers,
		"items": items,
		"deductions": deductions,
		"orphan_deductions": orphans,
	}


def _assert_unchanged(before, after):
	if before["items"] != after["items"]:
		frappe.throw(_("Payroll Item count changed during run-type classification."))
	if before["deductions"]["records"] != after["deductions"]["records"]:
		frappe.throw(_("Payroll deduction count changed during run-type classification."))
	if abs(float(before["deductions"]["amount"]) - float(after["deductions"]["amount"])) > 0.001:
		frappe.throw(_("Payroll deduction amounts changed during run-type classification."))
	for field in ("records", "basic_pay", "net_pay", "overtime_pay", "holiday_pay", "incentive", "cash_advance"):
		if abs(float(before["vouchers"][field]) - float(after["vouchers"][field])) > 0.001:
			frappe.throw(_("Payroll Voucher {0} changed during run-type classification.").format(field))


def _classify_run_types():
	rows = frappe.db.sql(
		"""
		SELECT name, run_type, thirteenth_month_pay, total_basic_pay, total_overtime_pay,
			total_holiday_pay, total_incentive, total_night_diff_pay
		FROM `tabPayroll Voucher`
		""",
		as_dict=True,
	)
	summary = {
		"examined": len(rows),
		"preserved": 0,
		"set_regular": 0,
		"set_13th": 0,
		"set_special": 0,
		"set_review": 0,
		"review": [],
		"prerequisites_failed": False,
		"message": "",
	}
	for row in rows:
		decision = classify_historical_voucher(
			row.name,
			row.run_type,
			thirteenth_month_pay=row.thirteenth_month_pay,
			total_basic_pay=row.total_basic_pay,
			total_overtime_pay=row.total_overtime_pay,
			total_holiday_pay=row.total_holiday_pay,
			total_incentive=row.total_incentive,
			total_night_diff_pay=row.total_night_diff_pay,
		)
		if decision["action"] == "preserve":
			summary["preserved"] += 1
			continue
		if decision["action"] == "review":
			summary["review"].append({"name": row.name, "reason": decision["reason"]})
			if (row.run_type or "") != "Review":
				frappe.db.sql(
					"""
					UPDATE `tabPayroll Voucher`
					SET run_type = 'Review'
					WHERE name = %s AND IFNULL(run_type, '') IN ('', 'Regular')
					""",
					row.name,
				)
				summary["set_review"] += 1
			continue
		if (row.run_type or "") == decision["run_type"]:
			summary["preserved"] += 1
			continue
		frappe.db.sql(
			"""
			UPDATE `tabPayroll Voucher`
			SET run_type = %s
			WHERE name = %s AND IFNULL(run_type, '') IN ('', 'Regular')
			""",
			(decision["run_type"], row.name),
		)
		if decision["run_type"] == "Regular":
			summary["set_regular"] += 1
		elif decision["run_type"] == "13th Month":
			summary["set_13th"] += 1
		elif decision["run_type"] == "Special":
			summary["set_special"] += 1
	return summary


def _print_summary(summary, baseline):
	print("PH Payroll canonical schema classification")
	print("  vouchers examined: {0}".format(summary["examined"]))
	print("  preserved run types: {0}".format(summary["preserved"]))
	print("  set Regular: {0}".format(summary["set_regular"]))
	print("  set 13th Month: {0}".format(summary["set_13th"]))
	print("  set Special: {0}".format(summary["set_special"]))
	print("  set Review: {0}".format(summary["set_review"]))
	print("  needs review: {0}".format(len(summary["review"])))
	for row in summary["review"]:
		print("    review {0}: {1}".format(row["name"], row["reason"]))
	print("  voucher records: {0}".format(baseline["vouchers"]["records"]))
	print("  payroll items: {0}".format(baseline["items"]))
	print(
		"  deduction rows: {0}; stored amount sum: {1}; orphan deductions: {2}".format(
			baseline["deductions"]["records"],
			baseline["deductions"]["amount"],
			baseline["orphan_deductions"],
		)
	)
