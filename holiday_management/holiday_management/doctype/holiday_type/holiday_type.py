# Copyright (c) 2026, Holiday Management Team and contributors
# For license information, please see license.txt

from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document


class HolidayType(Document):
	def validate(self) -> None:
		self.holiday_type_name = (self.holiday_type_name or "").strip()
		if not self.holiday_type_name:
			frappe.throw(_("Holiday Type Name is required."))
