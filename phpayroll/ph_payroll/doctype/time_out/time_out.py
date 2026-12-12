# -*- coding: utf-8 -*-
# Copyright (c) 2025, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
from frappe import _
from frappe.model.document import Document

from phpayroll.ph_payroll.timekeeping.policy import validate_clock_on_duty_date

class TimeOut(Document):
	def validate(self):
		validate_clock_on_duty_date(self.date, self.time, _("Time Out"))
