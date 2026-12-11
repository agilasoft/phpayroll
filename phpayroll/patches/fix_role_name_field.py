# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Fill Role.role_name when a stored role has the name and no role_name.

Runs before schema sync so existing BIR Preparer, BIR Reviewer, and BIR
Approver rows can be saved. Fixture import happens later in migrate; the
Role before_validate hook fills role_name on those inserts.
"""

from __future__ import unicode_literals


def execute():
	from phpayroll.ph_payroll.role_hooks import repair_missing_role_names

	repair_missing_role_names()
