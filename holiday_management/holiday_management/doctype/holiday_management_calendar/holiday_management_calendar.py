# Copyright (c) 2026, Holiday Management Team and contributors
# For license information, please see license.txt

from __future__ import annotations

import uuid

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import formatdate, getdate, today


class HolidayManagementCalendar(Document):
	def validate(self) -> None:
		self.calendar_name = (self.calendar_name or "").strip()
		if not self.calendar_name:
			frappe.throw(_("Calendar Name is required."))

		if not self.calendar_year or not (2000 <= int(self.calendar_year) <= 2100):
			frappe.throw(_("Please enter a valid Calendar Year between 2000 and 2100."))

		self.ensure_holiday_uids()
		self.validate_scope_rows()
		self.validate_status_transition()
		self.validate_holidays()
		self.validate_past_holiday_locks()
		self.update_holiday_counts()

	def ensure_holiday_uids(self) -> None:
		seen = set()
		for row in self.holidays:
			if not row.row_uid or row.row_uid in seen:
				row.row_uid = uuid.uuid4().hex
			seen.add(row.row_uid)

	def validate_scope_rows(self) -> None:
		# Deduplicate companies
		seen_companies = set()
		for row in list(self.companies):
			if not row.company:
				continue
			if row.company in seen_companies:
				self.remove(row)
			else:
				seen_companies.add(row.company)

		# Deduplicate branches
		seen_branches = set()
		for row in list(self.branches):
			if not row.branch:
				continue
			key = (row.branch, row.company or "")
			if key in seen_branches:
				self.remove(row)
			else:
				seen_branches.add(key)

		# Deduplicate departments & validate company membership
		seen_depts = set()
		for row in list(self.departments):
			if not row.department:
				continue
			dept_company = frappe.db.get_value("Department", row.department, "company")
			if dept_company and not row.company:
				row.company = dept_company
			if seen_companies and dept_company and dept_company not in seen_companies:
				frappe.throw(
					_("Department {0} belongs to company {1}, which is not selected in this calendar.").format(
						frappe.bold(row.department), frappe.bold(dept_company)
					)
				)
			if row.department in seen_depts:
				self.remove(row)
			else:
				seen_depts.add(row.department)

	def validate_status_transition(self) -> None:
		if self.is_new():
			if self.status != "Draft" and not self.flags.get("hm_allow_status"):
				self.status = "Draft"
			return

		before = self.get_doc_before_save()
		if before and before.status != self.status and not self.flags.get("hm_allow_status"):
			frappe.throw(
				_("Calendar status cannot be changed directly. Use Review Employees or Approve and Assign.")
			)

	def validate_holidays(self) -> None:
		target_year = int(self.calendar_year)
		seen_exact = set()

		for idx, row in enumerate(self.holidays, start=1):
			row.holiday_name = (row.holiday_name or "").strip()
			if not row.holiday_name:
				frappe.throw(_("Row {0}: Holiday Name is required.").format(idx))
			if not row.holiday_date:
				frappe.throw(_("Row {0}: Holiday Date is required.").format(idx))

			hdate = getdate(row.holiday_date)
			if hdate.year != target_year:
				frappe.throw(
					_("Row {0} ({1}): Date {2} must be in calendar year {3}.").format(
						idx, row.holiday_name, formatdate(hdate), target_year
					)
				)

			if row.duration not in ("Full-day", "Half-day"):
				frappe.throw(_("Row {0}: Duration must be Full-day or Half-day.").format(idx))

			if row.status not in ("Active", "Inactive"):
				frappe.throw(_("Row {0}: Status must be Active or Inactive.").format(idx))

			if row.holiday_type and not frappe.db.exists("Holiday Type", row.holiday_type):
				frappe.throw(_("Row {0}: Unknown Holiday Type {1}.").format(idx, row.holiday_type))

			# Allow different branch-specific names on the same date, prevent exact duplicates
			dup_key = (
				str(hdate),
				row.holiday_name.lower(),
				row.company or "",
				row.branch or "",
				row.department or "",
			)
			if dup_key in seen_exact:
				frappe.throw(
					_("Duplicate holiday entry found for {0} on {1} with the same applicability.").format(
						frappe.bold(row.holiday_name), formatdate(hdate)
					)
				)
			seen_exact.add(dup_key)

			if row.department and row.company:
				dept_company = frappe.db.get_value("Department", row.department, "company")
				if dept_company and dept_company != row.company:
					frappe.throw(
						_("Row {0}: Department {1} does not belong to company {2}.").format(
							idx, row.department, row.company
						)
					)

	def validate_past_holiday_locks(self) -> None:
		"""Q5: On Approved/Assigned calendars, past-dated holidays cannot be deleted, deactivated, or moved."""
		if self.is_new() or self.flags.get("hm_allow_past_edit"):
			return
		before = self.get_doc_before_save()
		if not before or before.status not in ("Approved", "Assigned"):
			return

		today_date = getdate(today())
		current_by_uid = {row.row_uid: row for row in self.holidays}

		for old_row in before.holidays:
			old_date = getdate(old_row.holiday_date)
			if old_date >= today_date:
				continue

			new_row = current_by_uid.get(old_row.row_uid)
			if not new_row:
				frappe.throw(
					_("Past holiday {0} ({1}) cannot be deleted to protect attendance and payroll history.").format(
						frappe.bold(old_row.holiday_name), formatdate(old_date)
					)
				)

			if getdate(new_row.holiday_date) != old_date:
				frappe.throw(
					_("Past holiday {0} ({1}) cannot have its date changed.").format(
						frappe.bold(old_row.holiday_name), formatdate(old_date)
					)
				)

			if old_row.status == "Active" and new_row.status == "Inactive":
				frappe.throw(
					_("Past holiday {0} ({1}) cannot be marked inactive.").format(
						frappe.bold(old_row.holiday_name), formatdate(old_date)
					)
				)

			if old_row.duration != new_row.duration:
				frappe.throw(
					_("Past holiday {0} ({1}) cannot have its duration changed.").format(
						frappe.bold(old_row.holiday_name), formatdate(old_date)
					)
				)

	def update_holiday_counts(self) -> None:
		self.total_holidays = len(self.holidays)
		self.active_holidays = sum(1 for h in self.holidays if h.status == "Active")

	def after_insert(self) -> None:
		from holiday_management.services.audit import log_change

		companies = [c.company for c in self.companies]
		branches = [b.branch for b in self.branches]
		log_change(
			action="Calendar Created",
			calendar=self.name,
			new_value={
				"calendar_name": self.calendar_name,
				"calendar_year": self.calendar_year,
				"status": self.status,
				"total_holidays": self.total_holidays,
				"source_calendar": self.source_calendar,
			},
			company=companies[0] if len(companies) == 1 else None,
			branch=branches[0] if len(branches) == 1 else None,
		)

	def on_update(self) -> None:
		if self.flags.get("hm_skip_audit"):
			return
		before = self.get_doc_before_save()
		if not before:
			return
		from holiday_management.services.audit import log_change

		companies = [c.company for c in self.companies]
		branches = [b.branch for b in self.branches]
		if (
			before.calendar_name != self.calendar_name
			or before.description != self.description
			or before.total_holidays != self.total_holidays
		):
			log_change(
				action="Calendar Edited",
				calendar=self.name,
				previous_value={
					"calendar_name": before.calendar_name,
					"total_holidays": before.total_holidays,
					"active_holidays": before.active_holidays,
				},
				new_value={
					"calendar_name": self.calendar_name,
					"total_holidays": self.total_holidays,
					"active_holidays": self.active_holidays,
				},
				company=companies[0] if len(companies) == 1 else None,
				branch=branches[0] if len(branches) == 1 else None,
			)
