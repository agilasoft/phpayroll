# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Pure 13th-month entitlement math.

No database access. Callers pass historical voucher rows. Entitlement is
one twelfth of eligible basic earnings. The statutory exemption limits
withholding, not the entitlement itself.

The default exemption follows the National Internal Revenue Code exemption
for 13th-month pay and other benefits, as amended by the TRAIN law
(Republic Act No. 10963): PHP 90,000. Presidential Decree No. 851 requires
the pay itself, including a proportional amount for employees who separate.
"""

from __future__ import unicode_literals

from calendar import monthrange
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

RUN_REGULAR = "Regular"
RUN_13TH = "13th Month"
RUN_BONUS = "Bonus"
RUN_SPECIAL = "Special"
RUN_REVIEW = "Review"
STATUTORY_EXEMPTION = Decimal("90000")
COMPONENT_FIELDS = ("basic_pay", "overtime_pay", "holiday_pay", "night_diff_pay", "incentive")


def money(value):
	"""Round half up to centavos."""
	if value is None or value == "":
		value = 0
	quantized = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
	return float(quantized)


def _dec(value):
	if value is None or value == "":
		return Decimal("0")
	return Decimal(str(value))


def as_date(value):
	if value is None or value == "":
		return None
	if isinstance(value, datetime):
		return value.date()
	if isinstance(value, date):
		return value
	return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()


def canonical_run_type(value):
	text = ("" if value is None else str(value)).strip()
	if text in (RUN_REGULAR, RUN_13TH, RUN_BONUS, RUN_SPECIAL):
		return text
	if text == "":
		return RUN_REGULAR
	return text


def is_legacy_regular_run_type(value):
	"""NULL and blank legacy values are Regular. Named run types stay themselves."""
	return canonical_run_type(value) == RUN_REGULAR and (value or "").strip() in ("", RUN_REGULAR)


def _sql_column(column):
	import re

	if not re.match(r"^(?:[A-Za-z_][A-Za-z0-9_]*\.)?[A-Za-z_][A-Za-z0-9_]*$", column or ""):
		raise ValueError(column)
	return column


def legacy_regular_run_type_sql(column="run_type"):
	"""Match Regular plus NULL and empty-string legacy values. IFNULL misses ''."""
	column = _sql_column(column)
	return "({0} IS NULL OR {0} = '' OR {0} = 'Regular')".format(column)


def _docstatus(row):
	value = row.get("docstatus")
	if value is None:
		return 1
	return int(value)


def _ranges_overlap(left, right):
	left_start, left_end = as_date(left.get("date_from")), as_date(left.get("date_to"))
	right_start, right_end = as_date(right.get("date_from")), as_date(right.get("date_to"))
	if not all((left_start, left_end, right_start, right_end)):
		return False
	return left_start <= right_end and right_start <= left_end


def _date_in_row(day, row):
	start, end = as_date(row.get("date_from")), as_date(row.get("date_to"))
	return bool(start and end and start <= day <= end)


def _review_hits_current(review, skip_dates, skip_span):
	for day in skip_dates or []:
		parsed = as_date(day)
		if parsed and _date_in_row(parsed, review):
			return True
	if skip_span and skip_span[0] and skip_span[1]:
		return _ranges_overlap(review, {"date_from": skip_span[0], "date_to": skip_span[1]})
	return False


def _day_is_current_cutoff(day, skip_dates, skip_span):
	if skip_dates:
		return day in {as_date(value) for value in skip_dates}
	if skip_span and skip_span[0] and skip_span[1]:
		start, end = as_date(skip_span[0]), as_date(skip_span[1])
		return bool(start and end and start <= day <= end)
	return False


def _calendar_days(start, end):
	if not start or not end or end < start:
		return []
	days = []
	day = start
	while day <= end:
		days.append(day)
		day += timedelta(days=1)
	return days


def _header_basic_outside_current(review, submitted_rows, window_start, window_end, skip_dates, skip_span):
	"""Share of a header-only Review total for days this cutoff does not already pay.

	The header covers the whole Review range. Days on the cutoff being calculated,
	or on a submitted regular voucher, stay out of that share.
	"""
	start, end = as_date(review.get("date_from")), as_date(review.get("date_to"))
	days = _calendar_days(start, end)
	if not days:
		return Decimal("0")
	kept = 0
	for day in days:
		if window_start and day < window_start or window_end and day > window_end:
			continue
		if _day_is_current_cutoff(day, skip_dates, skip_span):
			continue
		if any(_date_in_row(day, other) for other in submitted_rows):
			continue
		kept += 1
	if kept == 0:
		return Decimal("0")
	header = _dec(review.get("total_basic_pay"))
	if kept == len(days):
		return header
	return header * Decimal(kept) / Decimal(len(days))


def _review_basic_in_window(review, submitted_rows, window_start, window_end, skip_dates=None, skip_span=None):
	"""Submitted Review basic that is not already on a submitted regular voucher.

	A voucher that stays inside the window and does not overlap submitted payroll
	or the cutoff being calculated uses its stored header. Item rows are used
	when the voucher crosses that cutoff. A header with no item rows keeps the
	share of days the cutoff being calculated does not already include.
	"""
	start, end = as_date(review.get("date_from")), as_date(review.get("date_to"))
	inside_window = True
	if window_start and start and start < window_start:
		inside_window = False
	if window_end and end and end > window_end:
		inside_window = False
	overlaps_submitted = any(_ranges_overlap(review, other) for other in submitted_rows)
	hits_current = _review_hits_current(review, skip_dates, skip_span)
	if inside_window and not overlaps_submitted and not hits_current:
		return _dec(review.get("total_basic_pay"))
	items = review.get("items") or []
	if not items:
		if hits_current:
			return _header_basic_outside_current(
				review, submitted_rows, window_start, window_end, skip_dates, skip_span
			)
		return Decimal("0")
	total = Decimal("0")
	for item in items:
		day = as_date(item.get("date"))
		if day is None:
			continue
		if start and day < start or end and day > end:
			continue
		if window_start and day < window_start or window_end and day > window_end:
			continue
		if _day_is_current_cutoff(day, skip_dates, skip_span):
			continue
		if any(_date_in_row(day, other) for other in submitted_rows):
			continue
		total += _dec(item.get("basic_pay"))
	return total


def contribution_basic_amount(rows, window_start=None, window_end=None, skip_dates=None, skip_span=None):
	"""Basic pay for the end-of-month contribution basis.

	Regular, Special, and blank rows keep their stored totals, including drafts,
	unless a submitted Review voucher overlaps them. 13th-month and bonus rows
	are ignored. Draft and cancelled Review rows are ignored. Submitted Review
	basic is added for days that are not already covered by a submitted regular
	voucher.
	"""
	window_start = as_date(window_start) if window_start else None
	window_end = as_date(window_end) if window_end else None
	reviews = []
	others = []
	for row in rows or []:
		if canonical_run_type(row.get("run_type")) in (RUN_13TH, RUN_BONUS):
			continue
		if (row.get("run_type") or "").strip() == RUN_REVIEW:
			if _docstatus(row) == 1:
				reviews.append(row)
			continue
		others.append(row)
	submitted = [row for row in others if _docstatus(row) == 1]
	total = Decimal("0")
	for row in others:
		if _docstatus(row) != 1 and any(_ranges_overlap(row, review) for review in reviews):
			continue
		total += _dec(row.get("total_basic_pay"))
	for review in reviews:
		total += _review_basic_in_window(
			review, submitted, window_start, window_end, skip_dates=skip_dates, skip_span=skip_span
		)
	return money(total)


def regular_period_occupied_sql(column="run_type"):
	"""Regular, blank legacy, and unclassified Review rows occupy a regular period."""
	column = _sql_column(column)
	return "({0} IS NULL OR {0} = '' OR {0} IN ('Regular', 'Review'))".format(column)


def legacy_contribution_run_type_sql(column="run_type"):
	"""Regular, Special, and blank legacy rows. Excludes 13th Month."""
	column = _sql_column(column)
	return "({0} IS NULL OR {0} = '' OR {0} IN ('Regular', 'Special'))".format(column)


def earnings_run_allowed(run_type, include_special):
	kind = canonical_run_type(run_type)
	if kind == RUN_REGULAR:
		return True
	if kind == RUN_SPECIAL:
		return bool(include_special)
	return False


def gross_entitlement(eligible_basic):
	return money(_dec(eligible_basic) / Decimal("12"))


def bonus_gross(eligible_basic, percent):
	"""Percent of one month of included earnings.

	The month is the same twelfth used for 13th month. 100 pays that amount.
	50 pays half of it. The percent does not replace the twelfth.
	"""
	rate = _dec(percent)
	if rate < 0:
		rate = Decimal("0")
	return money(_dec(eligible_basic) * rate / Decimal("100") / Decimal("12"))


def outstanding_gross(gross, prior_payments):
	return money(max(Decimal("0"), _dec(gross) - _dec(prior_payments)))


def taxable_excess(prior_benefits, this_payment, exemption):
	"""Portion of this payment that exceeds the remaining exemption.

	The exemption is not a cap on the amount the employee is owed.
	"""
	prior = _dec(prior_benefits)
	this = _dec(this_payment)
	ceiling = _dec(exemption if exemption is not None else STATUTORY_EXEMPTION)
	previously_taxable = max(Decimal("0"), prior - ceiling)
	combined_taxable = max(Decimal("0"), prior + this - ceiling)
	return money(combined_taxable - previously_taxable)


def tax_on_annual(brackets, amount):
	amount = _dec(amount)
	if amount <= 0 or not brackets:
		return Decimal("0")
	ordered = sorted(brackets, key=lambda row: _dec(row.get("from")))
	chosen = None
	for row in ordered:
		low = _dec(row.get("from"))
		high = _dec(row.get("to"))
		if high <= 0:
			high = Decimal("1000000000000")
		if low <= amount <= high:
			chosen = row
			break
	if not chosen:
		return Decimal("0")
	excess = amount - _dec(chosen.get("from"))
	if excess < 0:
		excess = Decimal("0")
	return _dec(chosen.get("fixed")) + excess * _dec(chosen.get("rate")) / Decimal("100")


def marginal_withholding(brackets, ytd_taxable, excess):
	"""Additional annual tax caused by the taxable excess, in centavos."""
	excess_amount = _dec(excess)
	if excess_amount <= 0:
		return 0.0
	if not brackets:
		return None
	before = tax_on_annual(brackets, _dec(ytd_taxable))
	after = tax_on_annual(brackets, _dec(ytd_taxable) + excess_amount)
	return money(max(Decimal("0"), after - before))


def normalize_person_name(value):
	import re

	text = (value or "").lower()
	text = re.sub(r"[^a-z0-9\s]", " ", text)
	return re.sub(r"\s+", " ", text).strip()


def names_conflict(left, right):
	left_name = normalize_person_name(left)
	right_name = normalize_person_name(right)
	if not left_name or not right_name:
		return False
	if left_name == right_name:
		return True
	left_tokens = left_name.split()
	right_tokens = right_name.split()
	if sorted(left_tokens) == sorted(right_tokens):
		return True
	if (
		len(left_tokens) >= 2
		and len(right_tokens) >= 2
		and left_tokens[0] == right_tokens[0]
		and left_tokens[-1] == right_tokens[-1]
		and abs(len(left_tokens) - len(right_tokens)) <= 1
	):
		return True
	return False


def duplicate_employee_groups(employees):
	"""Group records that look like the same person. Never merges them.

	Matching is transitive: if A matches B and B matches C, all three are one group.
	"""
	rows = list(employees or [])
	parent = list(range(len(rows)))

	def find(index):
		while parent[index] != index:
			parent[index] = parent[parent[index]]
			index = parent[index]
		return index

	def union(left, right):
		left_root, right_root = find(left), find(right)
		if left_root != right_root:
			parent[right_root] = left_root

	for index, row in enumerate(rows):
		for other_index in range(index + 1, len(rows)):
			other = rows[other_index]
			if row.get("company") != other.get("company"):
				continue
			if names_conflict(row.get("employee_name"), other.get("employee_name")):
				union(index, other_index)
	buckets = {}
	for index, row in enumerate(rows):
		buckets.setdefault(find(index), []).append(row)
	return [bucket for bucket in buckets.values() if len(bucket) > 1]


def _month_start(year, month):
	return date(year, month, 1)


def _month_end(year, month):
	return date(year, month, monthrange(year, month)[1])


def iter_months(start, end):
	start = as_date(start)
	end = as_date(end)
	year, month = start.year, start.month
	while (year, month) <= (end.year, end.month):
		yield year, month
		month += 1
		if month == 13:
			month = 1
			year += 1


def _employed_in_month(employee, year, month):
	start = _month_start(year, month)
	end = _month_end(year, month)
	joined = as_date(employee.get("date_of_joining"))
	relieved = as_date(employee.get("relieving_date"))
	if joined and joined > end:
		return False
	if relieved and relieved < start:
		return False
	return True


def _component_amount(item, components):
	total = Decimal("0")
	for field in components:
		if field not in COMPONENT_FIELDS:
			continue
		total += _dec(item.get(field))
	return total


def _voucher_earnings(voucher, accrual_from, accrual_to, components):
	"""Eligible component amounts dated inside the accrual window.

	Item rows are the source of truth when they exist, so a manual basic
	adjustment already stored on the item is counted once. A voucher with no
	item rows falls back to its header basic pay when the voucher period
	overlaps the window.
	"""
	lines = []
	items = list(voucher.get("items") or [])
	dated = []
	for item in items:
		item_date = as_date(item.get("date"))
		if item_date is None:
			continue
		if accrual_from <= item_date <= accrual_to:
			dated.append(item)
			lines.append(_component_amount(item, components))
	header_basic = _dec(voucher.get("total_basic_pay"))
	item_basic = sum((_dec(item.get("basic_pay")) for item in items), Decimal("0"))
	mismatch = None
	if items and abs(header_basic - item_basic) > Decimal("1"):
		mismatch = {
			"code": "header_item_mismatch",
			"voucher": voucher.get("name"),
			"header_basic": money(header_basic),
			"item_basic": money(item_basic),
		}
	if not items and header_basic > 0 and "basic_pay" in components:
		voucher_from = as_date(voucher.get("date_from"))
		voucher_to = as_date(voucher.get("date_to"))
		if voucher_from and voucher_to and voucher_from <= accrual_to and voucher_to >= accrual_from:
			lines.append(header_basic)
			mismatch = {
				"code": "header_only_basic",
				"voucher": voucher.get("name"),
				"header_basic": money(header_basic),
			}
	return lines, mismatch


def ranges_overlap(left_from, left_to, right_from, right_to):
	left_from, left_to = as_date(left_from), as_date(left_to)
	right_from, right_to = as_date(right_from), as_date(right_to)
	if not left_from or not left_to or not right_from or not right_to:
		return False
	return left_from <= right_to and right_from <= left_to


def regular_overlap_blocks(other_run_type):
	"""13th-month, bonus, and Special vouchers do not block a regular payroll run.

	Unclassified Review rows do. They occupy the dates until someone classifies them.
	"""
	return canonical_run_type(other_run_type) in (RUN_REGULAR, RUN_REVIEW)


def recompute_allowed(docstatus, run_type, engine):
	"""Submitted documents stay immutable. Engines cannot cross run types."""
	if int(docstatus or 0) != 0:
		return False
	kind = canonical_run_type(run_type)
	if kind == RUN_13TH:
		return engine == RUN_13TH
	if kind == RUN_BONUS:
		return engine == RUN_BONUS
	if kind == RUN_SPECIAL:
		return engine == RUN_SPECIAL
	if kind == RUN_REGULAR:
		return engine == RUN_REGULAR
	return False


def generation_decision(
	outstanding,
	blocking_codes,
	draft_same_period,
	submitted_same_period,
):
	if blocking_codes:
		return "skip_review"
	if submitted_same_period:
		return "skip_duplicate_period"
	if _dec(outstanding) <= 0:
		return "skip_settled"
	if draft_same_period:
		return "update_draft"
	return "create_draft"


def project_employee(
	employee,
	vouchers,
	prior_vouchers,
	accrual_from,
	accrual_to,
	entitlement_year,
	include_special=False,
	components=None,
	exemption=None,
	tax_enabled=False,
	brackets=None,
	ytd_taxable=0,
	is_mwe=False,
	duplicate_ids=None,
	percent=None,
	payment_run_type=None,
	payment_field=None,
	other_benefits=0,
	other_taxable=0,
):
	"""Project one employee's 13th-month or bonus position from saved vouchers.

	percent scales a bonus. None keeps the statutory twelfth. payment_run_type
	selects which prior vouchers reduce the outstanding amount. other_benefits
	is 13th-month pay already counted against the shared exemption, or the
	reverse when this projection is 13th month and a bonus was already paid.
	"""
	components = list(components or ["basic_pay"])
	payment_run_type = payment_run_type or RUN_13TH
	payment_field = payment_field or "thirteenth_month_pay"
	benefit_label = "bonus" if payment_run_type == RUN_BONUS else "13th-month"
	accrual_from = as_date(accrual_from)
	accrual_to = as_date(accrual_to)
	exemption_amount = _dec(STATUTORY_EXEMPTION if exemption is None else exemption)
	warnings = []
	submitted = Decimal("0")
	draft = Decimal("0")
	companies = set()
	branches = set()

	employer = employee.get("company")
	for voucher in vouchers or []:
		if int(voucher.get("docstatus") or 0) == 2:
			continue
		if not earnings_run_allowed(voucher.get("run_type"), include_special):
			continue
		company = voucher.get("company")
		if company and employer and company != employer:
			companies.add(company)
			continue
		if company:
			companies.add(company)
		if voucher.get("branch"):
			branches.add(voucher.get("branch"))
		lines, mismatch = _voucher_earnings(voucher, accrual_from, accrual_to, components)
		if mismatch:
			warnings.append(dict(mismatch, severity="warning"))
		amount = sum(lines, Decimal("0"))
		if int(voucher.get("docstatus") or 0) == 1:
			submitted += amount
		elif int(voucher.get("docstatus") or 0) == 0:
			draft += amount

	if employer:
		foreign = [name for name in companies if name and name != employer]
		if foreign:
			warnings.append({
				"code": "mixed_employer",
				"severity": "blocking",
				"message": "Earnings from another employer were excluded.",
				"companies": sorted(foreign),
			})
	elif len(companies) > 1:
		warnings.append({
			"code": "mixed_employer",
			"severity": "blocking",
			"message": "Earnings span more than one employer and were not combined.",
			"companies": sorted(companies),
		})

	overlapping = _overlapping_regular_vouchers(vouchers, include_special)
	if overlapping:
		warnings.append({
			"code": "overlapping_vouchers",
			"severity": "blocking",
			"vouchers": overlapping,
		})

	missing_months = []
	for year, month in iter_months(accrual_from, accrual_to):
		if not _employed_in_month(employee, year, month):
			continue
		if not _month_has_submitted_earning(vouchers, year, month, accrual_from, accrual_to, include_special, components):
			missing_months.append("{0}-{1:02d}".format(year, month))
	if missing_months:
		warnings.append({
			"code": "missing_payroll",
			"severity": "warning",
			"months": missing_months,
		})

	status = employee.get("status") or ""
	separated = status not in ("", "Active") or bool(employee.get("relieving_date"))
	if separated:
		warnings.append({
			"code": "separated_employee",
			"severity": "warning",
			"status": status,
			"relieving_date": str(employee.get("relieving_date") or ""),
		})
	if not employee.get("reporting_branch"):
		warnings.append({"code": "unassigned_branch", "severity": "warning"})
	if duplicate_ids:
		warnings.append({
			"code": "duplicate_identity",
			"severity": "blocking",
			"employees": list(duplicate_ids),
		})

	def _projected_gross(amount):
		if percent is None:
			return gross_entitlement(amount)
		return bonus_gross(amount, percent)

	gross = _projected_gross(submitted)
	prior_rows = []
	prior_total = Decimal("0")
	draft_payments = []
	for voucher in prior_vouchers or []:
		if canonical_run_type(voucher.get("run_type")) != payment_run_type:
			continue
		if int(voucher.get("docstatus") or 0) == 2:
			continue
		paid_on = as_date(voucher.get("date_to"))
		if paid_on is None or paid_on.year != int(entitlement_year):
			continue
		amount = _dec(voucher.get(payment_field))
		if amount <= 0:
			amount = _dec(voucher.get("net_pay"))
			if amount > 0:
				if payment_field == "thirteenth_month_pay":
					message = "Prior 13th-month voucher has no thirteenth_month_pay; net pay was used."
				else:
					message = "Prior {0} voucher has no {1}; net pay was used.".format(
						benefit_label, payment_field
					)
				warnings.append({
					"code": "unreconciled_prior_payment",
					"severity": "warning",
					"voucher": voucher.get("name"),
					"message": message,
				})
		if int(voucher.get("docstatus") or 0) == 1:
			prior_rows.append(voucher)
			prior_total += amount
		else:
			draft_payments.append(voucher)

	same_period_draft = _same_period(draft_payments, accrual_from, accrual_to)
	other_drafts = [row for row in draft_payments if row not in same_period_draft]
	if other_drafts:
		warnings.append({
			"code": "unreconciled_draft_bonus" if payment_run_type == RUN_BONUS else "unreconciled_draft_13th",
			"severity": "blocking",
			"vouchers": [row.get("name") for row in other_drafts],
		})
	same_period_submitted = _same_period(
		[row for row in prior_rows if int(row.get("docstatus") or 0) == 1],
		accrual_from,
		accrual_to,
	)
	if separated and prior_total > 0:
		warnings.append({
			"code": "possible_final_pay",
			"severity": "warning",
			"prior_payment": money(prior_total),
		})

	outstanding = outstanding_gross(gross, prior_total)
	excess = taxable_excess(_dec(prior_total) + _dec(other_benefits), outstanding, exemption_amount)
	withholding = 0.0
	if is_mwe:
		withholding = 0.0
		if excess > 0:
			warnings.append({
				"code": "mwe_taxable_excess",
				"severity": "warning",
				"taxable_excess": excess,
			})
	elif not tax_enabled:
		withholding = 0.0
		if excess > 0:
			warnings.append({
				"code": "withholding_not_configured",
				"severity": "warning",
				"taxable_excess": excess,
			})
	else:
		prior_taxable = sum((_dec(voucher.get("taxable_income")) for voucher in prior_rows), Decimal("0"))
		withholding = marginal_withholding(
			brackets,
			_dec(ytd_taxable) + prior_taxable + _dec(other_taxable),
			excess,
		)
		if withholding is None:
			warnings.append({"code": "missing_tax_table", "severity": "blocking"})
			withholding = 0.0

	if submitted <= 0:
		warnings.append({"code": "zero_eligible_earnings", "severity": "warning"})
	if draft > 0:
		warnings.append({
			"code": "draft_earnings",
			"severity": "info",
			"amount": money(draft),
			"potential_entitlement": _projected_gross(draft),
		})

	blocking = [row["code"] for row in warnings if row.get("severity") == "blocking"]
	decision = generation_decision(
		outstanding,
		blocking,
		bool(same_period_draft),
		bool(same_period_submitted),
	)
	net_payable = money(max(Decimal("0"), _dec(outstanding) - _dec(withholding or 0)))
	return {
		"employee": employee.get("name"),
		"employee_name": employee.get("employee_name"),
		"status": status or "Active",
		"reporting_branch": employee.get("reporting_branch") or "",
		"company": employer or (next(iter(companies)) if len(companies) == 1 else ""),
		"submitted_basic": money(submitted),
		"draft_basic": money(draft),
		"gross_entitlement": gross,
		"bonus_percent": None if percent is None else float(_dec(percent)),
		"prior_13th_month": money(prior_total),
		"outstanding_gross": outstanding,
		"taxable_excess": excess,
		"withholding": money(withholding or 0),
		"estimated_net": net_payable,
		"potential_draft_entitlement": _projected_gross(draft),
		"warnings": warnings,
		"decision": decision,
		"draft_voucher": (same_period_draft[0].get("name") if same_period_draft else None),
		"submitted_same_period": [row.get("name") for row in same_period_submitted],
	}


def _same_period(vouchers, accrual_from, accrual_to):
	matches = []
	for voucher in vouchers:
		if as_date(voucher.get("date_from")) == accrual_from and as_date(voucher.get("date_to")) == accrual_to:
			matches.append(voucher)
	return matches


def _overlapping_regular_vouchers(vouchers, include_special):
	eligible = []
	for voucher in vouchers or []:
		if int(voucher.get("docstatus") or 0) == 2:
			continue
		if not earnings_run_allowed(voucher.get("run_type"), include_special):
			continue
		eligible.append(voucher)
	names = []
	for index, left in enumerate(eligible):
		for right in eligible[index + 1 :]:
			if ranges_overlap(left.get("date_from"), left.get("date_to"), right.get("date_from"), right.get("date_to")):
				pair = tuple(sorted((left.get("name"), right.get("name"))))
				if pair not in names:
					names.append(pair)
	return names


def _month_has_submitted_earning(vouchers, year, month, accrual_from, accrual_to, include_special, components):
	start = max(_month_start(year, month), accrual_from)
	end = min(_month_end(year, month), accrual_to)
	for voucher in vouchers or []:
		if int(voucher.get("docstatus") or 0) != 1:
			continue
		if not earnings_run_allowed(voucher.get("run_type"), include_special):
			continue
		lines, _mismatch = _voucher_earnings(voucher, start, end, components)
		if sum(lines, Decimal("0")) > 0:
			return True
	return False


def summarize_preview(rows):
	branch_totals = {}
	company_totals = {}
	for row in rows:
		for bucket, key in (
			(branch_totals, row.get("reporting_branch") or "Unassigned"),
			(company_totals, row.get("company") or "Unassigned employer"),
		):
			entry = bucket.setdefault(
				key,
				{
					"submitted_basic": 0.0,
					"draft_basic": 0.0,
					"gross_entitlement": 0.0,
					"prior_13th_month": 0.0,
					"outstanding_gross": 0.0,
					"withholding": 0.0,
					"estimated_net": 0.0,
					"employees": 0,
				},
			)
			for field in (
				"submitted_basic",
				"draft_basic",
				"gross_entitlement",
				"prior_13th_month",
				"outstanding_gross",
				"withholding",
				"estimated_net",
			):
				entry[field] = money(_dec(entry[field]) + _dec(row.get(field)))
			entry["employees"] += 1
	return {"branch_totals": branch_totals, "company_totals": company_totals}
