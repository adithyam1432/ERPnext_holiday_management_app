# Copyright (c) 2026, Holiday Management Team and contributors
# For license information, please see license.txt

from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document

VALID_LEVELS = {"Company", "Branch", "Department"}


class HolidayManagementSettings(Document):
	def validate(self) -> None:
		self.validate_precedence()
		self.validate_role_permissions()
		if not self.large_import_threshold or self.large_import_threshold < 10:
			self.large_import_threshold = 200

	def validate_precedence(self) -> None:
		if not self.precedence_configured:
			self.precedence_order = ""
			self.first_priority = ""
			self.second_priority = ""
			self.third_priority = ""
			return

		if not self.precedence_order:
			frappe.throw(_("Please select a Priority Order before enabling Holiday Priority."))

		if self.precedence_order == "Custom":
			levels = [self.first_priority, self.second_priority, self.third_priority]
			if not all(levels):
				frappe.throw(
					_("Please select 1st, 2nd, and 3rd priority levels for Custom Holiday Priority.")
				)
			if set(levels) != VALID_LEVELS:
				frappe.throw(
					_("Custom Holiday Priority must include Company, Branch, and Department exactly once.")
				)

	def validate_role_permissions(self) -> None:
		seen = set()
		for row in self.role_permissions:
			if row.role in seen:
				frappe.throw(_("Duplicate role permission row for {0}.").format(frappe.bold(row.role)))
			seen.add(row.role)

	def get_precedence_list(self) -> list[str] | None:
		"""Returns ordered precedence list (highest priority first), or None if unconfigured/specificity mode."""
		if not self.precedence_configured or not self.precedence_order:
			return None
		if self.precedence_order == "Most Specific Match":
			return None
		mapping = {
			"Department > Branch > Company": ["Department", "Branch", "Company"],
			"Branch > Department > Company": ["Branch", "Department", "Company"],
			"Company > Branch > Department": ["Company", "Branch", "Department"],
		}
		if self.precedence_order in mapping:
			return mapping[self.precedence_order]
		if self.precedence_order == "Custom":
			levels = [self.first_priority, self.second_priority, self.third_priority]
			if set(levels) == VALID_LEVELS:
				return levels
		return None
