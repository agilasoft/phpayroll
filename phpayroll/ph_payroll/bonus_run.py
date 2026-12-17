# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Bonus preview and draft voucher generation.

The accrual window, employer, branch, and included earnings match 13th month.
Bonus pay is that one-month amount multiplied by the entered percent. 100 pays
the same gross as 13th month. 50 pays half. Prior bonus payments reduce what
is still owed. 13th month already paid shares the tax exemption and does not
reduce the bonus itself.
"""

from __future__ import unicode_literals

from decimal import Decimal, ROUND_HALF_UP

import frappe
from frappe import _

from phpayroll.ph_payroll.thirteenth_month_calc import RUN_BONUS
from phpayroll.ph_payroll.thirteenth_month_run import (
	generate_13th_month,
	populate_13th_month_voucher,
	preview_13th_month,
)


def normalize_bonus_percent(value):
	text = "" if value is None else str(value).strip().rstrip("%")
	if not text:
		frappe.throw(_("Bonus percent is required."))
	try:
		rate = Decimal(text)
	except Exception:
		frappe.throw(_("Bonus percent must be a number."))
	rate = rate.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
	if rate <= 0 or rate > Decimal("1000"):
		frappe.throw(_("Bonus percent must be greater than 0 and at most 1000."))
	return rate


def bonus_spec(percent):
	return {
		"run_type": RUN_BONUS,
		"payment_field": "bonus_pay",
		"require_enabled": False,
		"percent": percent,
		"savepoint": "ph_bonus_batch",
		"label": "bonus",
	}


def preview_bonus(date_from, date_to, bonus_percent, branch=None, entitlement_year=None, only_employee=None, company=None):
	percent = normalize_bonus_percent(bonus_percent)
	return preview_13th_month(
		date_from,
		date_to,
		branch=branch,
		entitlement_year=entitlement_year,
		only_employee=only_employee,
		company=company,
		spec=bonus_spec(percent),
	)


def generate_bonus(date_from, date_to, bonus_percent, branch=None, entitlement_year=None, company=None):
	percent = normalize_bonus_percent(bonus_percent)
	return generate_13th_month(
		date_from,
		date_to,
		branch=branch,
		entitlement_year=entitlement_year,
		company=company,
		spec=bonus_spec(percent),
	)


def populate_bonus_voucher(voucher):
	percent = normalize_bonus_percent(getattr(voucher, "bonus_percent", None))
	return populate_13th_month_voucher(voucher, spec=bonus_spec(percent))
