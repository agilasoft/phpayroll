# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Role name repair does not need a Frappe site."""

from __future__ import unicode_literals

import unittest

from phpayroll.ph_payroll.role_hooks import fill_role_name, role_name_from_identity


class _Role:
	def __init__(self, name=None, role_name=None):
		self.name = name
		self.role_name = role_name

	def get(self, key):
		return getattr(self, key, None)


class TestRoleName(unittest.TestCase):
	def test_missing_role_name_uses_document_name(self):
		self.assertEqual(role_name_from_identity("", "BIR Preparer"), "BIR Preparer")
		self.assertEqual(role_name_from_identity(None, "BIR Reviewer"), "BIR Reviewer")

	def test_existing_role_name_is_kept(self):
		self.assertEqual(role_name_from_identity("BIR Approver", "BIR Approver"), "BIR Approver")
		self.assertEqual(role_name_from_identity("Custom Label", "BIR Preparer"), "Custom Label")

	def test_empty_identity_stays_empty(self):
		self.assertFalse(role_name_from_identity("", ""))
		self.assertFalse(role_name_from_identity(None, None))

	def test_hook_fills_bir_preparer(self):
		doc = _Role(name="BIR Preparer", role_name="")
		fill_role_name(doc)
		self.assertEqual(doc.role_name, "BIR Preparer")

	def test_hook_does_not_replace_a_role_name(self):
		doc = _Role(name="BIR Preparer", role_name="BIR Preparer")
		fill_role_name(doc)
		self.assertEqual(doc.role_name, "BIR Preparer")
