# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

from __future__ import annotations

import frappe

# Must match the roles on the BIR 1601-C, BIR 1604-C, SSS R-3, PhilHealth RF-1
# and Pag-IBIG MCRF report documents.
STATUTORY_REPORT_ROLES = ("System Manager", "HR Manager", "HR User")


def require_statutory_report_role():
	frappe.only_for(STATUTORY_REPORT_ROLES)
