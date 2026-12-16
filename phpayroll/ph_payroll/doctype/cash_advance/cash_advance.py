# -*- coding: utf-8 -*-
# Copyright (c) 2025, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

class CashAdvance(Document):
	def validate(self):
		self.validate_liquidation_amounts()

	def before_update_after_submit(self):
		self.validate_liquidation_amounts()

	def validate_liquidation_amounts(self):
		for row in self.get("liquidations") or []:
			if flt(row.get("amount")) < 0:
				frappe.throw(_("Liquidation amount cannot be negative."))
