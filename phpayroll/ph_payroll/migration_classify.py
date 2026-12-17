# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Classify historical Payroll Vouchers without recomputing amounts.

Blank legacy rows are Regular only when nothing on the row says otherwise.
Populated run types are never overwritten. Ambiguous rows are reported and
left unchanged.
"""

from __future__ import unicode_literals

RUN_REGULAR = "Regular"
RUN_13TH = "13th Month"
RUN_BONUS = "Bonus"
RUN_SPECIAL = "Special"
RUN_REVIEW = "Review"
KNOWN_RUN_TYPES = (RUN_REGULAR, RUN_13TH, RUN_BONUS, RUN_SPECIAL, RUN_REVIEW)


def _text(value):
	return ("" if value is None else str(value)).strip()


def _amount(value):
	if value is None or value == "":
		return 0.0
	return float(value)


def _name_hint(name):
	text = _text(name)
	if text.endswith("-" + RUN_13TH) or text.endswith(" " + RUN_13TH):
		return RUN_13TH
	if "13th Month" in text or "13th-month" in text.lower():
		return RUN_13TH
	if text.endswith("-" + RUN_BONUS) or text.endswith(" " + RUN_BONUS):
		return RUN_BONUS
	if text.endswith("-" + RUN_SPECIAL):
		return RUN_SPECIAL
	if text.endswith("-" + RUN_REGULAR):
		return RUN_REGULAR
	return None


def classify_historical_voucher(
	name,
	run_type,
	thirteenth_month_pay=0,
	total_basic_pay=0,
	total_overtime_pay=0,
	total_holiday_pay=0,
	total_incentive=0,
	total_night_diff_pay=0,
):
	"""Return an action of preserve, set, or review.

	Financial fields are inputs only. The result never proposes an amount change.
	"""
	existing = _text(run_type)
	if existing in (RUN_13TH, RUN_BONUS, RUN_SPECIAL, RUN_REVIEW):
		return {
			"action": "preserve",
			"run_type": existing,
			"reason": "run_type is already set",
		}
	if existing and existing not in (RUN_REGULAR, ""):
		return {
			"action": "review",
			"run_type": RUN_REVIEW,
			"reason": "run_type {0} is not a supported value".format(existing),
		}

	hint = _name_hint(name)
	thirteenth = _amount(thirteenth_month_pay)
	regular_earnings = sum(
		_amount(value)
		for value in (
			total_basic_pay,
			total_overtime_pay,
			total_holiday_pay,
			total_incentive,
			total_night_diff_pay,
		)
	)
	has_thirteenth = thirteenth > 0
	has_regular = regular_earnings > 0

	if has_thirteenth and has_regular:
		return {
			"action": "review",
			"run_type": RUN_REVIEW,
			"reason": "both 13th-month pay and regular earnings are populated",
		}
	if has_thirteenth and hint == RUN_REGULAR:
		return {
			"action": "review",
			"run_type": RUN_REVIEW,
			"reason": "name marks Regular but 13th-month pay is populated",
		}
	if hint == RUN_13TH and has_regular:
		return {
			"action": "review",
			"run_type": RUN_REVIEW,
			"reason": "name marks 13th Month but regular earnings are populated",
		}
	if hint == RUN_BONUS and has_regular:
		return {
			"action": "review",
			"run_type": RUN_REVIEW,
			"reason": "name marks Bonus but regular earnings are populated",
		}
	if has_thirteenth or hint == RUN_13TH:
		return {
			"action": "set",
			"run_type": RUN_13TH,
			"reason": "13th-month evidence without regular earnings",
		}
	if hint == RUN_BONUS:
		return {
			"action": "set",
			"run_type": RUN_BONUS,
			"reason": "name marks Bonus and regular earnings are empty",
		}
	if hint == RUN_SPECIAL:
		return {
			"action": "set",
			"run_type": RUN_SPECIAL,
			"reason": "name marks Special and 13th-month pay is empty",
		}
	if hint in (None, RUN_REGULAR) and not has_thirteenth:
		if existing == RUN_REGULAR:
			return {
				"action": "preserve",
				"run_type": RUN_REGULAR,
				"reason": "Regular has no contradictory 13th-month or Special evidence",
			}
		return {
			"action": "set",
			"run_type": RUN_REGULAR,
			"reason": "legacy voucher with no 13th-month or Special evidence",
		}
	return {
		"action": "review",
		"run_type": RUN_REVIEW,
		"reason": "historical voucher could not be classified",
	}
