#!/usr/bin/env python3
# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Fail when Belizzo ships a standard DocType that PH Payroll already owns.

PH Payroll owns shared payroll DocTypes. A second JSON definition is applied
again on every bench migrate and can overwrite the canonical schema.
"""

from __future__ import unicode_literals

import argparse
import json
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
	sys.path.insert(0, str(REPO_ROOT))

from phpayroll.ph_payroll.payroll_ownership import CANONICAL_MODULE, CANONICAL_PAYROLL_DOCTYPES


def doctype_jsons(app_root):
	found = {}
	for path in Path(app_root).rglob("*.json"):
		if "doctype" not in path.parts:
			continue
		try:
			payload = json.loads(path.read_text())
		except Exception:
			continue
		if isinstance(payload, dict) and payload.get("doctype") == "DocType" and payload.get("name"):
			found[payload["name"]] = (path, payload)
	return found


def listview_registers_payroll_voucher(app_root):
	hits = []
	for path in Path(app_root).rglob("*.js"):
		text = path.read_text(errors="ignore")
		if 'listview_settings["Payroll Voucher"]' in text or "listview_settings['Payroll Voucher']" in text:
			hits.append(path)
	return hits


def check(phpayroll_root, belizzo_root=None):
	errors = []
	owned = doctype_jsons(phpayroll_root)
	for name in CANONICAL_PAYROLL_DOCTYPES:
		if name not in owned:
			errors.append("PH Payroll is missing canonical DocType JSON for {0}".format(name))
			continue
		module = owned[name][1].get("module")
		if module != CANONICAL_MODULE:
			errors.append("{0} module is {1}, expected {2}".format(name, module, CANONICAL_MODULE))
	if belizzo_root:
		belizzo = doctype_jsons(belizzo_root)
		overlap = sorted(set(CANONICAL_PAYROLL_DOCTYPES) & set(belizzo))
		for name in overlap:
			errors.append("Belizzo still ships standard DocType {0} at {1}".format(name, belizzo[name][0]))
		for path in listview_registers_payroll_voucher(belizzo_root):
			errors.append("Belizzo registers a competing Payroll Voucher list view in {0}".format(path))
	return errors


def main():
	parser = argparse.ArgumentParser()
	parser.add_argument("--phpayroll", default=str(REPO_ROOT))
	parser.add_argument("--belizzo", default="")
	args = parser.parse_args()
	belizzo = args.belizzo or None
	errors = check(args.phpayroll, belizzo)
	if errors:
		print("Payroll DocType ownership check failed:")
		for error in errors:
			print(" - " + error)
		return 1
	print("Payroll DocType ownership check passed.")
	if not belizzo:
		print("Belizzo was not scanned. Pass --belizzo to compare both applications.")
	return 0


if __name__ == "__main__":
	sys.exit(main())
