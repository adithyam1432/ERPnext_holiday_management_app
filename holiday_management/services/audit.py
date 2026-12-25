# Copyright (c) 2026, Holiday Management Team and contributors
# For license information, please see license.txt

from __future__ import annotations

import json
from typing import Any

import frappe
from frappe.utils import now_datetime


def _serialize(value: Any) -> str:
	if value is None:
		return ""
	if isinstance(value, str):
		return value
	try:
		return json.dumps(value, default=str, indent=2)
	except Exception:
		return str(value)


def log_change(
	action: str,
	calendar: str | None = None,
	holiday_row_uid: str | None = None,
	holiday_name: str | None = None,
	holiday_date: str | None = None,
	employee: str | None = None,
	previous_value: Any = None,
	new_value: Any = None,
	reason: str | None = None,
	user: str | None = None,
	company: str | None = None,
	branch: str | None = None,
) -> str | None:
	"""Insert an immutable Holiday Change History entry safely."""
	if not frappe.db.exists("DocType", "Holiday Change History"):
		return None

	doc = frappe.new_doc("Holiday Change History")
	doc.flags.hm_internal = True
	doc.action = action
	doc.calendar = calendar
	doc.holiday_row_uid = holiday_row_uid
	doc.holiday_name = holiday_name
	doc.holiday_date = holiday_date
	doc.employee = employee
	doc.previous_value = _serialize(previous_value)
	doc.new_value = _serialize(new_value)
	doc.reason = reason or ""
	doc.user = user or frappe.session.user or "Administrator"
	doc.timestamp = now_datetime()
	doc.company = company
	doc.branch = branch
	doc.insert(ignore_permissions=True)
	return doc.name
