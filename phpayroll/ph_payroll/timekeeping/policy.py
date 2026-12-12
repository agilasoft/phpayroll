# -*- coding: utf-8 -*-
"""Time policy from Payroll Settings: rounding, minimum paid hours, break deduction."""

from __future__ import unicode_literals

from frappe.utils import cint, flt


def apply_worked_hours_policy(gross_hours, cfg):
	"""Return adjusted hours after rounding, minimum-if-clocked-in, and unpaid break."""
	h = flt(gross_hours)
	if h <= 0:
		return 0.0

	rm = cint(cfg.get("time_rounding_minutes") or 0)
	if rm > 0:
		step = rm / 60.0
		h = round(h / step) * step
		h = round(h, 4)

	mn = flt(cfg.get("time_minimum_paid_hours") or 0)
	if mn > 0 and h > 0 and h < mn:
		h = mn

	br = cint(cfg.get("unpaid_break_minutes_per_day") or 0)
	th = flt(cfg.get("unpaid_break_apply_after_hours") or 0)
	if br > 0 and h > 0:
		if th <= 0 or h >= th:
			h -= br / 60.0
	if h < 0:
		h = 0.0
	return round(h, 4)


def normalize_ot_multiplier(rate_value, default_mult):
	"""Overtime Type rate: values > 2 treated as percent (125 -> 1.25)."""
	r = flt(rate_value)
	if r <= 0:
		return flt(default_mult) if default_mult else 1.25
	if r > 2.0:
		return r / 100.0
	return r


MAX_PAID_CLOCK_SPAN_HOURS = 24


def count_night_hours(dt_in, dt_out, start_h, start_m, end_h, end_m):
	"""Return hours where local time falls in [start, end) possibly crossing midnight.

	Only the first MAX_PAID_CLOCK_SPAN_HOURS after clock-in are counted, so a
	clock-out far past the duty date neither inflates pay nor the work done here.
	"""
	if not dt_in or not dt_out or dt_in >= dt_out:
		return 0.0
	start_m = (cint(start_h) * 60 + cint(start_m)) % 1440
	end_m = (cint(end_h) * 60 + cint(end_m)) % 1440
	if start_m == end_m:
		return 0.0

	day_s = 86400
	span_s = min((dt_out - dt_in).total_seconds(), MAX_PAID_CLOCK_SPAN_HOURS * 3600.0)
	a = dt_in.hour * 3600 + dt_in.minute * 60 + dt_in.second + dt_in.microsecond / 1e6
	b = a + span_s
	win_start = start_m * 60
	win_len = ((end_m - start_m) % 1440) * 60

	night_seconds = 0.0
	k = -1
	while k * day_s + win_start < b:
		lo = max(a, k * day_s + win_start)
		hi = min(b, k * day_s + win_start + win_len)
		if hi > lo:
			night_seconds += hi - lo
		k += 1
	return round(night_seconds / 3600.0, 4)


def validate_clock_on_duty_date(duty_date, clock, label=None):
	"""Reject a clock time that is not on the duty date or the following morning."""
	if not duty_date or not clock:
		return
	import frappe
	from frappe import _
	from frappe.utils import add_days, get_datetime, getdate

	d = getdate(duty_date)
	clock_day = get_datetime(clock).date()
	if clock_day < d or clock_day > getdate(add_days(d, 1)):
		frappe.throw(
			_("{0} must fall on the duty date {1} or the following day.").format(
				label or _("Time"), d
			),
			frappe.ValidationError,
		)
