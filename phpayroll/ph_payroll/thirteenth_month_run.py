# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Read-only 13th-month preview and draft voucher generation.

Preview only selects. Generation writes draft Payroll Vouchers and rolls the
batch back if any employee fails. Historical regular vouchers are not saved.
"""

from __future__ import unicode_literals

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate

from phpayroll.ph_payroll.constants import THIRTEENTH_MONTH_CAP
from phpayroll.ph_payroll.thirteenth_month_calc import (
	RUN_13TH,
	RUN_BONUS,
	canonical_run_type,
	project_employee,
	summarize_preview,
)


def _thirteenth_spec():
	return {
		"run_type": RUN_13TH,
		"payment_field": "thirteenth_month_pay",
		"require_enabled": True,
		"percent": None,
		"savepoint": "ph_13th_batch",
		"label": "13th-month",
	}


def preview_13th_month(date_from, date_to, branch=None, entitlement_year=None, only_employee=None, company=None, spec=None):
	spec = spec or _thirteenth_spec()
	context = _load_context(
		date_from, date_to, branch, entitlement_year, only_employee=only_employee, company=company, spec=spec
	)
	rows = _project_context(context, spec)
	summary = summarize_preview(rows)
	payload = {
		"read_only": True,
		"accrual_from": str(context["accrual_from"]),
		"accrual_to": str(context["accrual_to"]),
		"entitlement_year": context["entitlement_year"],
		"branch": context["branch"] or "",
		"company": context["company"] or "",
		"basis": context["components"],
		"include_special": context["include_special"],
		"exemption": context["exemption"],
		"tax_enabled": context["tax_enabled"],
		"employees": rows,
		"branch_totals": summary["branch_totals"],
		"company_totals": summary["company_totals"],
		"unassigned_excluded": context["unassigned_excluded"],
	}
	if spec.get("percent") is not None:
		payload["bonus_percent"] = float(spec["percent"])
		payload["run_type"] = spec["run_type"]
	return payload


def generate_13th_month(date_from, date_to, branch=None, entitlement_year=None, company=None, spec=None):
	spec = spec or _thirteenth_spec()
	_require_voucher_permission("create")
	context = _load_context(date_from, date_to, branch, entitlement_year, company=company, spec=spec)
	if spec["require_enabled"] and not context["enabled"]:
		frappe.throw(_("Enable 13th month in Payroll Settings."))
	rows = _project_context(context, spec)
	savepoint = spec["savepoint"]
	frappe.db.savepoint(savepoint)
	created = []
	updated = []
	zeroed = []
	skipped = []
	try:
		for row in rows:
			outcome = _apply_employee(row, context, spec)
			if outcome["action"] == "create_draft":
				created.append(outcome["voucher"])
			elif outcome["action"] == "update_draft":
				updated.append(outcome["voucher"])
			else:
				zeroed.extend(outcome.get("zeroed") or [])
				skipped.append(outcome)
	except Exception:
		frappe.db.rollback(save_point=savepoint)
		raise
	return {
		"created": created,
		"updated": updated,
		"zeroed": zeroed,
		"skipped": skipped,
		"count": len(created) + len(updated),
	}


def populate_13th_month_voucher(voucher, spec=None):
	"""Fill one draft 13th-month or bonus voucher from historical earnings."""
	spec = spec or _thirteenth_spec()
	kind = canonical_run_type(getattr(voucher, "run_type", None))
	if kind != spec["run_type"]:
		if spec["run_type"] == RUN_13TH:
			frappe.throw(_("This voucher is not a 13th-month payroll."))
		frappe.throw(_("This voucher is not a bonus payroll."))
	if cint(getattr(voucher, "docstatus", 0)) != 0:
		if spec["run_type"] == RUN_13TH:
			frappe.throw(
				_("Submitted 13th-month payroll cannot be recomputed. Use an adjustment or amendment."),
				title=_("Payroll Locked"),
			)
		frappe.throw(
			_("Submitted bonus payroll cannot be recomputed. Use an adjustment or amendment."),
			title=_("Payroll Locked"),
		)
	preview = preview_13th_month(
		voucher.date_from,
		voucher.date_to,
		branch=voucher.branch,
		entitlement_year=getdate(voucher.date_to).year,
		only_employee=voucher.employee,
		spec=spec,
	)
	match = None
	for row in preview["employees"]:
		if row["employee"] == voucher.employee:
			match = row
			break
	if not match:
		if spec["run_type"] == RUN_13TH:
			frappe.throw(_("No 13th-month projection was found for this employee."))
		frappe.throw(_("No bonus projection was found for this employee."))
	if match["decision"] in ("skip_settled", "skip_duplicate_period"):
		_write_amounts(voucher, {
			"outstanding_gross": 0,
			"taxable_excess": 0,
			"withholding": 0,
			"estimated_net": 0,
		}, spec)
		return match
	if match["decision"] not in ("create_draft", "update_draft"):
		blocked = ", ".join(
			warning.get("code") for warning in match["warnings"] if warning.get("severity") == "blocking"
		) or match["decision"]
		if spec["run_type"] == RUN_13TH:
			frappe.throw(_("13th-month recompute did not change this voucher: {0}").format(blocked))
		frappe.throw(_("Bonus recompute did not change this voucher: {0}").format(blocked))
	_write_amounts(voucher, match, spec)
	return match


def _apply_employee(row, context, spec=None):
	spec = spec or _thirteenth_spec()
	frappe.db.sql("SELECT name FROM `tabEmployee` WHERE name = %s FOR UPDATE", (row["employee"],))
	existing = _locked_period_vouchers(
		row["employee"], context["accrual_from"], context["accrual_to"], spec["run_type"]
	)
	submitted = [name for name, docstatus in existing if int(docstatus) == 1]
	drafts = [name for name, docstatus in existing if int(docstatus) == 0]
	decision = row["decision"]
	if submitted:
		decision = "skip_duplicate_period"
	elif drafts and decision == "create_draft":
		decision = "update_draft"
		row = dict(row)
		row["draft_voucher"] = drafts[0]
	if decision == "create_draft":
		document = frappe.new_doc("Payroll Voucher")
		document.employee = row["employee"]
		document.date_from = context["accrual_from"]
		document.date_to = context["accrual_to"]
		document.branch = row["reporting_branch"]
		document.run_type = spec["run_type"]
		_write_amounts(document, row, spec)
		document.insert()
		return {"action": "create_draft", "voucher": document.name, "employee": row["employee"]}
	if decision == "update_draft":
		document = frappe.get_doc("Payroll Voucher", row["draft_voucher"] or drafts[0])
		if cint(document.docstatus) != 0:
			return {
				"action": "skip_duplicate_period",
				"employee": row["employee"],
				"reason": "period already submitted",
			}
		_write_amounts(document, row, spec)
		document.save()
		return {"action": "update_draft", "voucher": document.name, "employee": row["employee"]}
	zeroed = []
	if decision in ("skip_settled", "skip_duplicate_period"):
		zeroed = _zero_stale_drafts(drafts, spec)
	return {
		"action": decision,
		"employee": row["employee"],
		"employee_name": row["employee_name"],
		"warnings": row["warnings"],
		"outstanding_gross": row["outstanding_gross"],
		"zeroed": zeroed,
	}


def _zero_stale_drafts(names, spec=None):
	"""A draft left at the old amount could still be submitted after the entitlement is settled."""
	spec = spec or _thirteenth_spec()
	cleared = {
		"outstanding_gross": 0,
		"taxable_excess": 0,
		"withholding": 0,
		"estimated_net": 0,
	}
	zeroed = []
	for name in names or []:
		document = frappe.get_doc("Payroll Voucher", name)
		if cint(document.docstatus) != 0 or canonical_run_type(document.run_type) != spec["run_type"]:
			continue
		_write_amounts(document, cleared, spec)
		document.save()
		zeroed.append(document.name)
	return zeroed


def _write_amounts(voucher, row, spec=None):
	spec = spec or _thirteenth_spec()
	for field in (
		"total_basic_pay",
		"total_overtime_pay",
		"total_holiday_pay",
		"total_night_diff_pay",
		"total_incentive",
		"sss",
		"philhealth",
		"hdmf",
		"less_cash_advance",
		"ss_er",
		"ss_ee",
		"ss_total",
		"wisp_er",
		"wisp_ee",
		"ec_er",
		"ph_ee",
		"ph_er",
		"hd_ee",
		"hd_er",
		"total_contribution",
	):
		if voucher.meta.has_field(field):
			voucher.set(field, 0)
	voucher.set("items", [])
	if voucher.meta.has_field("deductions"):
		voucher.set("deductions", [])
	if spec["run_type"] == RUN_BONUS:
		if voucher.meta.has_field("thirteenth_month_pay"):
			voucher.thirteenth_month_pay = 0
		voucher.bonus_pay = row["outstanding_gross"]
		voucher.bonus_percent = float(spec["percent"])
	else:
		voucher.thirteenth_month_pay = row["outstanding_gross"]
		if voucher.meta.has_field("bonus_pay"):
			voucher.bonus_pay = 0
		if voucher.meta.has_field("bonus_percent"):
			voucher.bonus_percent = 0
	voucher.taxable_income = row["taxable_excess"]
	voucher.tax = row["withholding"]
	voucher.net_pay = row["estimated_net"]


def _locked_period_vouchers(employee, date_from, date_to, run_type=RUN_13TH):
	return frappe.db.sql(
		"""
		SELECT name, docstatus
		FROM `tabPayroll Voucher`
		WHERE employee = %s
			AND date_from = %s
			AND date_to = %s
			AND IFNULL(run_type, '') = %s
			AND docstatus < 2
		FOR UPDATE
		""",
		(employee, date_from, date_to, run_type),
	)


def _load_context(date_from, date_to, branch, entitlement_year, only_employee=None, company=None, spec=None):
	spec = spec or _thirteenth_spec()
	_require_voucher_permission("read")
	if not date_from or not date_to:
		frappe.throw(_("Accrual From and Accrual To are required."))
	accrual_from = getdate(date_from)
	accrual_to = getdate(date_to)
	if accrual_from > accrual_to:
		frappe.throw(_("Accrual From cannot be after Accrual To."))
	year = int(entitlement_year or accrual_to.year)
	if year != accrual_to.year:
		frappe.throw(
			_("Entitlement year must be the year of Accrual To. Prior 13th-month payments are matched to that year.")
		)
	if only_employee:
		if branch:
			_assert_branch_allowed(branch)
		employee_company = frappe.db.get_value("Employee", only_employee, "company")
		if company and employee_company and company != employee_company:
			frappe.throw(_("Employee {0} belongs to {1}, not {2}.").format(only_employee, employee_company, company))
		company = employee_company
	elif branch:
		_assert_branch_allowed(branch)
		resolved = _resolve_company(branch)
		if company and resolved and company != resolved:
			frappe.throw(_("Branch {0} belongs to {1}, not {2}.").format(branch, resolved, company))
		company = resolved
	else:
		if not company:
			frappe.throw(_("Select the employer when previewing all branches."))
		if not frappe.db.exists("Company", company):
			frappe.throw(_("Company {0} was not found.").format(company))
		if _restricted_branches() is not None:
			frappe.throw(_("Select a branch. This user cannot preview every branch."))

	enabled, include_special, components = _thirteenth_month_settings()
	if spec["require_enabled"] and not enabled:
		frappe.throw(_("Enable 13th month in Payroll Settings."))
	employees = _employees_for_company(company)
	if only_employee:
		grouped = [row for row in employees if row.name == only_employee]
		if not grouped and frappe.has_permission("Employee", "read", only_employee):
			grouped = frappe.get_list(
				"Employee",
				filters={"name": only_employee},
				fields=_employee_list_fields(),
				limit_page_length=1,
			)
		unassigned = []
	elif branch:
		grouped = [row for row in employees if (row.get("reporting_branch") or "") == branch]
		unassigned = [
			row.name for row in employees
			if not row.get("reporting_branch") and _employee_has_earnings(row.name, accrual_from, accrual_to)
		]
	else:
		grouped = employees
		unassigned = []
	return {
		"accrual_from": accrual_from,
		"accrual_to": accrual_to,
		"entitlement_year": year,
		"branch": branch or "",
		"company": company,
		"enabled": enabled,
		"include_special": include_special,
		"components": components,
		"employees": grouped,
		"all_employees": employees,
		"unassigned_excluded": unassigned,
		"exemption": _exemption_ceiling(),
		"tax_enabled": _tax_enabled(),
		"is_mwe_field": _employee_has_field("is_mwe"),
		"exempt_field": _employee_has_field("withholding_tax_exempt"),
	}


def _project_context(context, spec=None):
	spec = spec or _thirteenth_spec()
	duplicates = _duplicate_index(context["all_employees"])
	vouchers_by_employee = _load_vouchers([row.name for row in context["employees"]])
	rows = []
	for employee in context["employees"]:
		payload = _employee_payload(employee)
		history = vouchers_by_employee.get(employee.name) or []
		earnings, prior, other_benefits, other_taxable = _split_benefit_history(
			history, spec["run_type"], context["entitlement_year"]
		)
		ytd_taxable = _ytd_taxable(earnings, context["entitlement_year"])
		is_mwe = bool(payload.get("is_mwe") or payload.get("withholding_tax_exempt"))
		rows.append(
			project_employee(
				payload,
				earnings,
				prior,
				context["accrual_from"],
				context["accrual_to"],
				context["entitlement_year"],
				include_special=context["include_special"],
				components=context["components"],
				exemption=context["exemption"],
				tax_enabled=context["tax_enabled"],
				brackets=_tax_brackets_for_employee(employee) if context["tax_enabled"] else [],
				ytd_taxable=ytd_taxable,
				is_mwe=is_mwe,
				duplicate_ids=duplicates.get(employee.name),
				percent=spec.get("percent"),
				payment_run_type=spec["run_type"],
				payment_field=spec["payment_field"],
				other_benefits=other_benefits,
				other_taxable=other_taxable,
			)
		)
	return rows


def _split_benefit_history(history, payment_run_type, entitlement_year):
	"""Separate earnings, same-run payments, and the other benefit already paid.

	13th month and bonus share the statutory exemption. Only a payment of the
	run being projected reduces the outstanding amount.
	"""
	other_type = RUN_BONUS if payment_run_type == RUN_13TH else RUN_13TH
	other_field = "bonus_pay" if other_type == RUN_BONUS else "thirteenth_month_pay"
	earnings = []
	prior = []
	other_benefits = 0.0
	other_taxable = 0.0
	for row in history:
		kind = canonical_run_type(row.get("run_type"))
		if kind == payment_run_type:
			prior.append(row)
			continue
		if kind == other_type:
			if int(row.get("docstatus") or 0) == 1:
				paid_on = row.get("date_to")
				if paid_on and getdate(paid_on).year == int(entitlement_year):
					other_benefits += flt(row.get(other_field))
					other_taxable += flt(row.get("taxable_income"))
			continue
		earnings.append(row)
	return earnings, prior, other_benefits, other_taxable


def _employee_payload(employee):
	return {
		"name": employee.name,
		"employee_name": employee.employee_name,
		"status": employee.status,
		"company": employee.company,
		"reporting_branch": employee.reporting_branch,
		"date_of_joining": employee.date_of_joining,
		"relieving_date": employee.relieving_date,
		"is_mwe": employee.get("is_mwe") if "is_mwe" in employee else 0,
		"withholding_tax_exempt": employee.get("withholding_tax_exempt") if "withholding_tax_exempt" in employee else 0,
	}


def _ytd_taxable(vouchers, year):
	total = 0.0
	for voucher in vouchers:
		if int(voucher.get("docstatus") or 0) != 1:
			continue
		if getdate(voucher.get("date_to")).year != int(year):
			continue
		total += flt(voucher.get("taxable_income"))
	return total


def _load_vouchers(employee_names):
	if not employee_names:
		return {}
	item_fields = ["basic_pay", "overtime_pay", "holiday_pay", "incentive"]
	if frappe.db.has_column("Payroll Item", "night_diff_pay"):
		item_fields.append("night_diff_pay")
	workflow = ""
	if frappe.db.has_column("Payroll Voucher", "workflow_state"):
		workflow = ", pv.workflow_state"
	company_select = ""
	company_join = ""
	if frappe.db.has_column("Branch", "company"):
		company_select = ", br.company AS branch_company"
		company_join = "LEFT JOIN `tabBranch` br ON br.name = pv.branch"
	bonus_select = ""
	if frappe.db.has_column("Payroll Voucher", "bonus_pay"):
		bonus_select += ", pv.bonus_pay"
	if frappe.db.has_column("Payroll Voucher", "bonus_percent"):
		bonus_select += ", pv.bonus_percent"
	item_select = ", ".join("pi.`{0}`".format(field) for field in item_fields)
	rows = frappe.db.sql(
		"""
		SELECT
			pv.name AS voucher,
			pv.employee,
			pv.docstatus,
			CASE WHEN pv.run_type IS NULL OR pv.run_type = '' THEN 'Regular' ELSE pv.run_type END AS run_type,
			pv.branch,
			pv.date_from,
			pv.date_to,
			pv.total_basic_pay,
			pv.thirteenth_month_pay,
			pv.net_pay,
			pv.taxable_income,
			pv.tax
			{bonus_select}
			{workflow}
			{company_select},
			pi.name AS item_name,
			pi.date AS item_date,
			{item_select}
		FROM `tabPayroll Voucher` pv
		LEFT JOIN `tabPayroll Item` pi
			ON pi.parent = pv.name AND pi.parenttype = 'Payroll Voucher'
		{company_join}
		WHERE pv.employee IN %(employees)s
			AND pv.docstatus < 2
		""".format(
			bonus_select=bonus_select,
			workflow=workflow,
			company_select=company_select,
			item_select=item_select,
			company_join=company_join,
		),
		{"employees": tuple(employee_names)},
		as_dict=True,
	)
	grouped = {}
	for row in rows:
		voucher = grouped.setdefault(
			row.employee,
			{},
		).setdefault(
			row.voucher,
			{
				"name": row.voucher,
				"docstatus": row.docstatus,
				"run_type": row.run_type,
				"branch": row.branch,
				"company": row.get("branch_company"),
				"date_from": row.date_from,
				"date_to": row.date_to,
				"total_basic_pay": row.total_basic_pay,
				"thirteenth_month_pay": row.thirteenth_month_pay,
				"bonus_pay": row.get("bonus_pay"),
				"bonus_percent": row.get("bonus_percent"),
				"net_pay": row.net_pay,
				"taxable_income": row.taxable_income,
				"tax": row.tax,
				"items": [],
			},
		)
		if row.item_name:
			item = {"date": row.item_date}
			for field in item_fields:
				item[field] = row.get(field)
			voucher["items"].append(item)
	by_employee = {}
	for employee, vouchers in grouped.items():
		by_employee[employee] = list(vouchers.values())
	return by_employee


def _employee_has_earnings(employee, accrual_from, accrual_to):
	row = frappe.db.sql(
		"""
		SELECT pi.name
		FROM `tabPayroll Item` pi
		INNER JOIN `tabPayroll Voucher` pv ON pi.parent = pv.name
		WHERE pv.employee = %s AND pv.docstatus = 1 AND pi.date BETWEEN %s AND %s
		LIMIT 1
		""",
		(employee, accrual_from, accrual_to),
	)
	return bool(row)


def _employee_list_fields():
	fields = [
		"name",
		"employee_name",
		"status",
		"company",
		"reporting_branch",
		"date_of_joining",
		"relieving_date",
	]
	meta = frappe.get_meta("Employee")
	for field in ("is_mwe", "withholding_tax_exempt", "annual_tax_table"):
		if meta.has_field(field):
			fields.append(field)
	return fields


def _employees_for_company(company):
	fields = _employee_list_fields()
	return frappe.get_list(
		"Employee",
		filters={"company": company} if company else {},
		fields=fields,
		limit_page_length=0,
	)


def _employee_has_field(fieldname):
	return frappe.get_meta("Employee").has_field(fieldname)


def _duplicate_index(employees):
	from phpayroll.ph_payroll.thirteenth_month_calc import duplicate_employee_groups

	payload = [
		{"name": row.name, "employee_name": row.employee_name, "company": row.company}
		for row in employees
	]
	index = {}
	for group in duplicate_employee_groups(payload):
		names = [row["name"] for row in group]
		for name in names:
			index[name] = [other for other in names if other != name]
	return index


def _resolve_company(branch):
	if branch and frappe.db.has_column("Branch", "company"):
		company = frappe.db.get_value("Branch", branch, "company")
		if company:
			return company
	filters = {"reporting_branch": branch} if branch else {}
	companies = frappe.get_all("Employee", filters=filters, distinct=True, pluck="company")
	companies = [company for company in companies if company]
	if len(companies) == 1:
		return companies[0]
	if not companies:
		frappe.throw(_("No employer could be resolved for this payroll selection."))
	frappe.throw(
		_("This selection covers more than one employer: {0}. Run each employer separately.").format(
			", ".join(sorted(companies))
		)
	)


def _thirteenth_month_settings():
	from phpayroll.ph_payroll.doctype.payroll_settings.payroll_settings import get_defaults_for_13th_month

	return get_defaults_for_13th_month()


def _exemption_ceiling():
	cap = None
	if frappe.db.exists("DocType", "PH Payroll Settings"):
		cap = frappe.db.get_single_value("PH Payroll Settings", "thirteenth_month_cap")
	if flt(cap) > 0:
		return flt(cap)
	return THIRTEENTH_MONTH_CAP


def _tax_enabled():
	# HRMS ships its own Payroll Settings. get_single_value throws
	# "Field income_tax_enabled does not exist" when that DocType won the sync.
	if not frappe.db.exists("DocType", "Payroll Settings"):
		return False
	from phpayroll.ph_payroll.doctype.payroll_settings.payroll_settings import get_withholding_config

	config = get_withholding_config()
	if not cint(config.get("enabled")):
		return False
	return (config.get("method") or "") != "Manual_Only"


def _tax_brackets_for_employee(employee):
	from phpayroll.ph_payroll.doctype.payroll_settings.payroll_settings import get_withholding_config
	from phpayroll.ph_payroll.tax.withholding import resolve_annual_tax_table

	if not frappe.db.exists("DocType", "Annual Tax Table"):
		return []
	try:
		table = resolve_annual_tax_table(employee, get_withholding_config().get("default_tax_table"))
	except frappe.ValidationError:
		return []
	return [
		{"from": row.get("from"), "to": row.get("to"), "fixed": row.fixed, "rate": row.rate}
		for row in table.items
	]


def _require_voucher_permission(ptype):
	if frappe.session.user == "Guest" or not frappe.has_permission("Payroll Voucher", ptype):
		frappe.throw(_("Not permitted to access Payroll Voucher."), frappe.PermissionError)


def _restricted_branches():
	# Frappe 16 requires the user. Older releases accepted a default of the session user.
	permissions = frappe.permissions.get_user_permissions(frappe.session.user).get("Branch") or []
	if not permissions:
		return None
	return {row.get("doc") for row in permissions if row.get("doc")}


def _assert_branch_allowed(branch):
	if not frappe.has_permission("Branch", "read", branch):
		frappe.throw(_("Not permitted to read branch {0}.").format(branch), frappe.PermissionError)
	allowed = _restricted_branches()
	if allowed is not None and branch not in allowed:
		frappe.throw(_("Not permitted to read branch {0}.").format(branch), frappe.PermissionError)
