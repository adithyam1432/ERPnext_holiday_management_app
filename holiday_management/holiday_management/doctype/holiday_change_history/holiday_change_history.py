# Copyright (c) 2026, Holiday Management Team and contributors
# For license information, please see license.txt

from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document


class HolidayChangeHistory(Document):
	def validate(self) -> None:
		if not self.is_new() and not self.flags.get("hm_internal"):
			frappe.throw(
				_("Change History records are immutable and cannot be modified."),
				frappe.PermissionError,
			)

	def on_trash(self) -> None:
		if not self.flags.get("hm_internal"):
			frappe.throw(
				_("Change History records cannot be deleted."),
				frappe.PermissionError,
			)
