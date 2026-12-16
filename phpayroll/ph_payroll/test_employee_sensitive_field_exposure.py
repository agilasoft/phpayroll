# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# See license.txt

"""Employee payroll identifiers must not be readable by the Employee role.

Migrate syncs phpayroll/ph_payroll/custom/employee.json. Those fields are
stored at permission level zero, and the Employee role is granted read on
Employee without an owner restriction. These tests fail while that exposure
is present.
"""

from __future__ import annotations

import unittest

from phpayroll.ph_payroll.test_support.employee_permission_harness import (
	PAYROLL_ROLES,
	exposed_secrets,
	read_document,
	read_list,
)

EMPLOYEE_USER = "employee@example.com"


class TestEmployeePayrollFieldExposure(unittest.TestCase):
	def test_employee_role_document_api_hides_coworker_payroll_identifiers(self):
		payload = read_document(EMPLOYEE_USER, ["Employee"])
		self.assertEqual(exposed_secrets(payload), [])

	def test_employee_role_list_api_hides_coworker_payroll_identifiers(self):
		payload = read_list(EMPLOYEE_USER, ["Employee"])
		self.assertEqual(exposed_secrets(payload), [])

	def test_payroll_and_hr_roles_can_read_payroll_identifiers(self):
		for role in PAYROLL_ROLES:
			with self.subTest(role=role):
				user = role.lower().replace(" ", "-") + "@example.com"
				document = read_document(user, [role])
				listing = read_list(user, [role])
				self.assertFalse(exposed_secrets(document) == [])
				self.assertFalse(exposed_secrets(listing) == [])


if __name__ == "__main__":
	unittest.main()
