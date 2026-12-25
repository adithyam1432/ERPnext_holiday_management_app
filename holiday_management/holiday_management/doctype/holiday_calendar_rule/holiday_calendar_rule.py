# Copyright (c) 2026, Holiday Management Team and contributors
# For license information, please see license.txt

from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import formatdate, getdate

from holiday_management.services.audit import log_change


class HolidayCalendarRule(Document):
	def validate(self) -> None:
		self.rule_name = (self.rule_name or "").strip()
		if not self.rule_name:
			frappe.throw(_("Rule Name is required."))

		if not self.company:
			frappe.throw(_("Company is required."))

		if not self.holiday_list or not frappe.db.exists("Holiday List", self.holiday_list):
			frappe.throw(_("Please select a valid standard ERPNext Holiday List."))

		if not self.effective_from:
			frappe.throw(_("Effective From date is required."))

		if self.effective_to and getdate(self.effective_to) < getdate(self.effective_from):
			frappe.throw(_("Effective To date cannot be before Effective From date."))

		self.validate_department_company()
		if self.active:
			self.validate_overlapping_rules()

	def validate_department_company(self) -> None:
		if not self.department:
			return
		dept_company = frappe.db.get_value("Department", self.department, "company")
		if dept_company and dept_company != self.company:
			frappe.throw(
				_("Department {0} belongs to Company {1}, not {2}.").format(
					frappe.bold(self.department),
					frappe.bold(dept_company),
					frappe.bold(self.company),
				)
			)

	def validate_overlapping_rules(self) -> None:
		"""Prevent duplicate or overlapping ACTIVE rules for the exact same scope and effective period."""
		other_rules = frappe.get_all(
			"Holiday Calendar Rule",
			filters={
				"company": self.company,
				"active": 1,
				"name": ["!=", self.name or ""],
			},
			fields=["name", "branch", "department", "effective_from", "effective_to", "holiday_list"],
		)

		my_branch = self.branch or ""
		my_dept = self.department or ""
		my_start = getdate(self.effective_from)
		my_end = getdate(self.effective_to) if self.effective_to else None

		for other in other_rules:
			if (other.branch or "") != my_branch or (other.department or "") != my_dept:
				continue

			other_start = getdate(other.effective_from)
			other_end = getdate(other.effective_to) if other.effective_to else None

			# Overlap test for [start, end] where None means open-ended future
			starts_before_other_ends = other_end is None or my_start <= other_end
			other_starts_before_my_ends = my_end is None or other_start <= my_end

			if starts_before_other_ends and other_starts_before_my_ends:
				scope_label = " / ".join(x for x in [self.company, my_branch, my_dept] if x)
				other_range = (
					f"{formatdate(other_start)} to {formatdate(other_end)}"
					if other_end
					else f"{formatdate(other_start)} onwards"
				)
				frappe.throw(
					_(
						"An active Holiday Calendar Rule already exists for scope ({0}) overlapping {1}: {2} ({3})."
					).format(scope_label, other_range, frappe.bold(other.name), other.holiday_list)
				)

	def get_specificity(self) -> tuple[int, str]:
		if self.branch and self.department:
			return 3, "Company + Branch + Department"
		if self.branch:
			return 2, "Company + Branch"
		if self.department:
			return 2, "Company + Department"
		return 1, "Company only"

	def after_insert(self) -> None:
		log_change(
			action="Calendar Rule Created",
			new_value={
				"rule_name": self.rule_name,
				"company": self.company,
				"branch": self.branch,
				"department": self.department,
				"holiday_list": self.holiday_list,
				"effective_from": str(self.effective_from),
				"effective_to": str(self.effective_to) if self.effective_to else None,
				"active": self.active,
			},
			company=self.company,
			branch=self.branch,
		)

	def on_update(self) -> None:
		before = self.get_doc_before_save()
		if not before:
			return
		log_change(
			action="Calendar Rule Updated",
			previous_value={
				"holiday_list": before.holiday_list,
				"effective_from": str(before.effective_from),
				"effective_to": str(before.effective_to) if before.effective_to else None,
				"active": before.active,
				"branch": before.branch,
				"department": before.department,
			},
			new_value={
				"holiday_list": self.holiday_list,
				"effective_from": str(self.effective_from),
				"effective_to": str(self.effective_to) if self.effective_to else None,
				"active": self.active,
				"branch": self.branch,
				"department": self.department,
			},
			company=self.company,
			branch=self.branch,
		)

	def on_trash(self) -> None:
		log_change(
			action="Calendar Rule Deleted",
			previous_value={
				"rule_name": self.rule_name,
				"holiday_list": self.holiday_list,
				"company": self.company,
				"branch": self.branch,
				"department": self.department,
			},
			company=self.company,
			branch=self.branch,
		)
