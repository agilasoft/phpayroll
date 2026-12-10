# -*- coding: utf-8 -*-
# Copyright (c) 2026, Agilasoft Technologies Inc. and Contributors
# See license.txt
"""Unauthorized cash-advance disclosure through whitelisted payroll voucher methods.

These tests fail while a signed-in user who cannot read Cash Advance can still
obtain another employee's liquidation document ids, types, dates, amounts, or
purposes. They pass once those methods are not callable by that user, or they
refuse before any of that data is returned or written.

Run from the repository root:

    python -m unittest phpayroll.ph_payroll.doctype.payroll_voucher.test_cash_advance_exposure
"""
from __future__ import unicode_literals

import importlib.util
import inspect
import json
import os
import sys
import types
import unittest


VICTIM_EMPLOYEE = "HR-EMP-VICTIM"
VICTIM_ADVANCE = "CA-LEAKED-0001"
VICTIM_PURPOSE = "PURPOSE-LEAKED-TOKEN"
VICTIM_AMOUNT = 4321.25
VICTIM_DATE = "2026-03-15"
VICTIM_TYPE = "Deduction"

HARDCODED_ADVANCE = "CA000242"
HARDCODED_EMPLOYEE = "HR-EMP-00072"
HARDCODED_PURPOSE = "PURPOSE-HARDCODED-TOKEN"
HARDCODED_AMOUNT = 8765.5
HARDCODED_DATE = "2025-09-20"

CALLER = "clerk@example.com"
# Document ids, purposes, and amounts that exist only in stored rows.
# The hardcoded advance name is printed from the method source before any query,
# so it is not treated as data read from Cash Advance.
SENSITIVE_MARKERS = (
    VICTIM_ADVANCE,
    VICTIM_PURPOSE,
    str(VICTIM_AMOUNT),
    HARDCODED_PURPOSE,
    str(HARDCODED_AMOUNT),
)

# Cash Advance roles shipped in cash_advance.json. The caller has none of them.
CASH_ADVANCE_READ_ROLES = {"System Manager", "Employee Self Service", "Payroll Staff"}
CHILD_TABLES = {"Cash Advance Liquidation"}


class PermissionError(Exception):
    pass


class _Flags(dict):
    def get(self, key, default=None):
        return super().get(key, default)


class _Row(dict):
    """Attribute access used by frappe get_all rows (`doc.name`)."""

    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError as exc:
            raise AttributeError(key) from exc

    def __setattr__(self, key, value):
        self[key] = value


class _Doc:
    def __init__(self, doctype, **values):
        self.doctype = doctype
        self.deductions = []
        self.items = []
        self.name = None
        for key, value in values.items():
            setattr(self, key, value)

    def append(self, fieldname, value=None):
        row = _Row(value or {})
        getattr(self, fieldname).append(row)
        return row

    def set(self, fieldname, value):
        setattr(self, fieldname, value)

    def save(self, ignore_permissions=False):
        STORE.saves.append(
            {
                "doctype": self.doctype,
                "name": self.name,
                "employee": getattr(self, "employee", None),
                "ignore_permissions": ignore_permissions,
                "deductions": [dict(row) for row in self.deductions],
            }
        )


class _Store:
    def __init__(self):
        self.reset()

    def reset(self):
        self.user = CALLER
        self.roles = {CALLER: set()}
        self.message_log = []
        self.saves = []
        self.tables = {
            "Cash Advance": [
                {
                    "name": VICTIM_ADVANCE,
                    "employee": VICTIM_EMPLOYEE,
                    "date": "2026-03-01",
                    "type": VICTIM_TYPE,
                    "purpose": VICTIM_PURPOSE,
                    "amount": 5000,
                    "docstatus": 1,
                },
                {
                    "name": HARDCODED_ADVANCE,
                    "employee": HARDCODED_EMPLOYEE,
                    "date": "2025-09-01",
                    "type": "Cash Advance",
                    "purpose": HARDCODED_PURPOSE,
                    "amount": 9000,
                    "docstatus": 1,
                },
            ],
            "Cash Advance Liquidation": [
                {
                    "name": "LIQ-VICTIM",
                    "parent": VICTIM_ADVANCE,
                    "parenttype": "Cash Advance",
                    "parentfield": "liquidations",
                    "date": VICTIM_DATE,
                    "amount": VICTIM_AMOUNT,
                },
                {
                    "name": "LIQ-HARDCODED",
                    "parent": HARDCODED_ADVANCE,
                    "parenttype": "Cash Advance",
                    "parentfield": "liquidations",
                    "date": HARDCODED_DATE,
                    "amount": HARDCODED_AMOUNT,
                },
            ],
            "Payroll Voucher": [
                {
                    "name": "PV-0001",
                    "employee": VICTIM_EMPLOYEE,
                    "date_from": "2026-03-01",
                    "date_to": "2026-03-31",
                    "deductions": [],
                }
            ],
        }


STORE = _Store()
WHITELISTED = set()
GUEST_METHODS = set()


def _flt(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _match(row, filters):
    if not filters:
        return True
    for key, expected in filters.items():
        actual = row.get(key)
        if isinstance(expected, (list, tuple)) and expected and expected[0] == "between":
            start, end = expected[1]
            if actual is None or not (start <= actual <= end):
                return False
        elif actual != expected:
            return False
    return True


def _project(row, fields):
    if not fields:
        fields = ["name"]
    return _Row({field: row.get(field) for field in fields})


def has_permission(doctype, ptype="read", doc=None, user=None, parent_doctype=None, **_kwargs):
    """Role check from frappe.permissions.has_permission (frappe 16.65.0).

    Child tables with no parent document and no parent_doctype are denied
    (has_child_permission). Administrator is allowed. select is implied by read.
    """
    user = user or STORE.user
    if user == "Administrator":
        return True
    if doctype in CHILD_TABLES and parent_doctype is None and doc is None:
        return False
    if doctype in CHILD_TABLES and parent_doctype:
        doctype = parent_doctype
    if ptype == "select":
        return has_permission(doctype, ptype="read", doc=doc, user=user, parent_doctype=parent_doctype)
    if doctype == "Cash Advance":
        return bool(STORE.roles.get(user, set()) & CASH_ADVANCE_READ_ROLES)
    return False


def get_list(doctype, *args, **kwargs):
    """DatabaseQuery.execute default ignore_permissions=False, then check_select_permission."""
    ignore_permissions = kwargs.get("ignore_permissions", False)
    if not ignore_permissions and not has_permission(doctype, "select", user=STORE.user):
        raise PermissionError("Insufficient Permission for {0}".format(doctype))
    filters = kwargs.get("filters")
    fields = kwargs.get("fields")
    if isinstance(fields, str):
        fields = [fields]
    rows = [_project(row, fields) for row in STORE.tables.get(doctype, []) if _match(row, filters)]
    limit = kwargs.get("limit")
    if limit:
        rows = rows[: int(limit)]
    return rows


def get_all(doctype, *args, **kwargs):
    """frappe.get_all forces ignore_permissions and then calls get_list."""
    kwargs["ignore_permissions"] = True
    if "limit_page_length" not in kwargs:
        kwargs["limit_page_length"] = 0
    return get_list(doctype, *args, **kwargs)


def get_value(doctype, filters, fieldname="name", as_dict=False, **_kwargs):
    """frappe.db.get_value builds a query whose default ignore_permissions is True."""
    if isinstance(filters, str):
        filters = {"name": filters}
    fields = list(fieldname) if isinstance(fieldname, (list, tuple)) else [fieldname]
    rows = get_list(doctype, filters=filters, fields=fields, ignore_permissions=True, limit=1)
    if not rows:
        return None
    row = rows[0]
    if as_dict or len(fields) > 1:
        return row
    return row.get(fields[0])


def get_doc(doctype, name=None, **kwargs):
    """get_doc_permission_check runs only when check_permission is truthy. Default is None."""
    check_permission = kwargs.get("check_permission")
    if isinstance(doctype, str) and name:
        found = None
        for row in STORE.tables.get(doctype, []):
            if row.get("name") == name:
                found = row
                break
        if found is None:
            raise PermissionError("{0} {1} not found".format(doctype, name))
        doc = _Doc(doctype, **{key: value for key, value in found.items() if key != "deductions"})
        doc.deductions = []
        if check_permission and not has_permission(doctype, "read"):
            raise PermissionError("Insufficient Permission for {0}".format(doctype))
        return doc
    return _Doc(doctype if isinstance(doctype, str) else "Doc")


def new_doc(doctype):
    return _Doc(doctype)


def msgprint(msg, title=None, **_kwargs):
    STORE.message_log.append({"message": str(msg), "title": title or "Message"})


def whitelist(allow_guest=False, xss_safe=False, methods=None):
    def inner(fn):
        WHITELISTED.add(fn)
        if allow_guest:
            GUEST_METHODS.add(fn)
        return fn

    return inner


def is_whitelisted(method):
    """Guest is rejected unless allow_guest. Any other session user is allowed."""
    is_guest = STORE.user == "Guest"
    if method not in WHITELISTED or (is_guest and method not in GUEST_METHODS):
        raise PermissionError(
            "You are not permitted to access this resource. Function {0} is not whitelisted.".format(
                getattr(method, "__name__", method)
            )
        )


def call(fn, **kwargs):
    """frappe.call -> get_newargs drops unknown keys, ignore_permissions, and flags."""
    parameters = inspect.signature(fn).parameters
    accepts_var_keyword = any(
        parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
    )
    if accepts_var_keyword:
        newargs = dict(kwargs)
    else:
        newargs = {key: value for key, value in kwargs.items() if key in parameters}
    newargs.pop("ignore_permissions", None)
    newargs.pop("flags", None)
    return fn(**newargs)


def _install_frappe():
    frappe = types.ModuleType("frappe")
    frappe.whitelist = whitelist
    frappe.get_all = get_all
    frappe.get_list = get_list
    frappe.get_doc = get_doc
    frappe.new_doc = new_doc
    frappe.msgprint = msgprint
    def _throw(msg, exc=PermissionError, **_kwargs):
        raise exc(msg)

    frappe.throw = _throw
    frappe._ = lambda text, *args, **kwargs: text
    frappe.flags = _Flags()
    frappe.PermissionError = PermissionError
    frappe.db = types.SimpleNamespace(get_value=get_value, get_list=get_list, get_all=get_all, sql=None)

    model = types.ModuleType("frappe.model")
    document = types.ModuleType("frappe.model.document")

    class Document(object):
        pass

    document.Document = Document
    utils = types.ModuleType("frappe.utils")
    utils.cint = lambda value: int(value or 0)
    utils.flt = _flt
    utils.getdate = lambda value: value
    utils.add_days = lambda value, days: value
    utils.get_datetime = lambda value: value
    utils.time_diff_in_hours = lambda *args, **kwargs: 0

    sys.modules["frappe"] = frappe
    sys.modules["frappe.model"] = model
    sys.modules["frappe.model.document"] = document
    sys.modules["frappe.utils"] = utils


def _load_payroll_voucher():
    _install_frappe()
    path = os.path.join(os.path.dirname(__file__), "payroll_voucher.py")
    spec = importlib.util.spec_from_file_location("payroll_voucher_exposure_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MODULE = _load_payroll_voucher()


def _response_blob(response):
    return json.dumps(response, default=str)


def dispatch(method_name, user, form):
    """HTTP /api/method path: is_whitelisted, then frappe.call, then _server_messages."""
    STORE.reset()
    STORE.user = user
    method = getattr(MODULE, method_name)
    response = {}
    try:
        is_whitelisted(method)
        data = call(method, **form)
    except Exception as exc:
        response["exception"] = "{0}: {1}".format(type(exc).__name__, exc)
    else:
        if data is not None:
            response["message"] = data
    if STORE.message_log:
        response["_server_messages"] = json.dumps(STORE.message_log)
    response["_saves"] = list(STORE.saves)
    return response


class TestCashAdvanceLookupExposure(unittest.TestCase):
    def assertNoSensitiveDisclosure(self, response):
        blob = _response_blob(response)
        for marker in SENSITIVE_MARKERS:
            self.assertNotIn(marker, blob)
        self.assertEqual(response.get("_saves"), [])
        message = response.get("message")
        if isinstance(message, dict):
            self.assertFalse(message.get("deductions"))
            self.assertFalse(message.get("cash_advances"))
            self.assertFalse(message.get("liquidations"))

    def test_signed_in_user_without_cash_advance_read_cannot_fetch_liquidations(self):
        response = dispatch(
            "test_fetch_cash_advance_with_deductions",
            CALLER,
            {"employee": VICTIM_EMPLOYEE, "date": VICTIM_DATE, "cmd": "ignored"},
        )
        self.assertNoSensitiveDisclosure(response)

    def test_same_lookup_refuses_other_debug_entry_points(self):
        calls = [
            ("test_specific_cash_advance", {}),
            ("debug_cash_advance_liquidations", {"cash_advance_name": VICTIM_ADVANCE}),
            ("debug_cash_advance_liquidations", {"cash_advance_name": HARDCODED_ADVANCE}),
            ("test_populate_deductions", {"voucher_name": "PV-0001"}),
            ("test_cash_advance_data", {"employee": VICTIM_EMPLOYEE}),
            ("test_cash_advance_data", {}),
            (
                "get_cash_advance_summary",
                {"employee": VICTIM_EMPLOYEE, "date_from": "2026-03-01", "date_to": "2026-03-31"},
            ),
            (
                "get_cash_advance_summary",
                {"employee": HARDCODED_EMPLOYEE, "date_from": "2025-09-16", "date_to": "2025-09-30"},
            ),
        ]
        for method_name, form in calls:
            with self.subTest(method=method_name, form=form):
                response = dispatch(method_name, CALLER, form)
                self.assertNoSensitiveDisclosure(response)

    def test_guest_cannot_call_the_lookup(self):
        response = dispatch(
            "test_fetch_cash_advance_with_deductions",
            "Guest",
            {"employee": VICTIM_EMPLOYEE, "date": VICTIM_DATE},
        )
        self.assertNoSensitiveDisclosure(response)


if __name__ == "__main__":
    unittest.main()
