# Copyright (c) 2026, Holiday Management Team and contributors
# For license information, please see license.txt

from __future__ import annotations

import hashlib
import json

import frappe
from frappe import _
from frappe.utils import formatdate, getdate, now_datetime, today

from holiday_management.services.audit import log_change
from holiday_management.services.conflict_engine import resolve_employee_holidays
from holiday_management.services.notification_service import send_holiday_notifications
from holiday_management.services.permissions import (
	assert_company_branch_access,
	require_hm_permission,
)


def _get_calendar_scope(cal_doc) -> tuple[list[str], list[str], list[str]]:
	companies = [r.company for r in cal_doc.companies if r.company]
	branches = [r.branch for r in cal_doc.branches if r.branch]
	departments = [r.department for r in cal_doc.departments if r.department]
	return companies, branches, departments


def _employee_matches_calendar(emp: dict, cal_doc, holiday_row: dict | None = None) -> bool:
	"""Check if an employee matches calendar scope and optional holiday-level scope."""
	companies, branches, departments = _get_calendar_scope(cal_doc)

	eff_companies = [holiday_row["company"]] if (holiday_row and holiday_row.get("company")) else companies
	eff_branches = [holiday_row["branch"]] if (holiday_row and holiday_row.get("branch")) else branches
	eff_depts = [holiday_row["department"]] if (holiday_row and holiday_row.get("department")) else departments

	if eff_companies and emp.get("company") not in eff_companies:
		return False
	if eff_branches and emp.get("branch") not in eff_branches:
		return False
	if eff_depts and emp.get("department") not in eff_depts:
		return False

	year = int(cal_doc.calendar_year)
	year_start = getdate(f"{year}-01-01")
	year_end = getdate(f"{year}-12-31")

	if emp.get("date_of_joining") and getdate(emp["date_of_joining"]) > year_end:
		return False
	if emp.get("relieving_date") and getdate(emp["relieving_date"]) < year_start:
		return False
	if holiday_row and holiday_row.get("holiday_date"):
		hdate = getdate(holiday_row["holiday_date"])
		if emp.get("date_of_joining") and getdate(emp["date_of_joining"]) > hdate:
			return False
		if emp.get("relieving_date") and getdate(emp["relieving_date"]) < hdate:
			return False
	return True


def _get_manual_employee_hla(employee: str, year: int) -> dict | None:
	"""
	Q2: Detect any submitted employee-level Holiday List Assignment that is NOT managed by this app
	and overlaps with the target calendar year.
	"""
	year_start = f"{year}-01-01"
	year_end = f"{year}-12-31"
	rows = frappe.db.sql(
		"""
		SELECT name, holiday_list, from_date
		FROM `tabHoliday List Assignment`
		WHERE applicable_for = 'Employee'
		  AND assigned_to = %s
		  AND docstatus = 1
		  AND IFNULL(custom_hm_managed, 0) = 0
		  AND from_date <= %s
		ORDER BY from_date DESC
		LIMIT 1
		""",
		(employee, year_end),
		as_dict=True,
	)
	if not rows:
		return None
	row = rows[0]
	hl_to_date = frappe.db.get_value("Holiday List", row.holiday_list, "to_date")
	if hl_to_date and getdate(hl_to_date) < getdate(year_start):
		return None
	return row


def _get_baseline_weekly_offs(
	employee: str,
	company: str,
	year: int,
	fallback_holiday_lists: list[str] | None = None,
) -> list[dict]:
	"""
	Q1: Copy weekly offs from the employee's, company's, or linked calendar's existing non-managed
	Holiday List without ever modifying the original Holiday List.
	"""
	year_start = f"{year}-01-01"
	year_end = f"{year}-12-31"

	baseline_list = None
	# Check employee's non-managed assignment first
	emp_hla = _get_manual_employee_hla(employee, year)
	if emp_hla:
		baseline_list = emp_hla.holiday_list

	if not baseline_list:
		# Check company-level Holiday List Assignment
		comp_rows = frappe.db.sql(
			"""
			SELECT holiday_list
			FROM `tabHoliday List Assignment`
			WHERE applicable_for = 'Company'
			  AND assigned_to = %s
			  AND docstatus = 1
			  AND from_date <= %s
			ORDER BY from_date DESC
			LIMIT 1
			""",
			(company, year_end),
			as_dict=True,
		)
		if comp_rows:
			baseline_list = comp_rows[0].holiday_list

	if not baseline_list:
		baseline_list = frappe.db.get_value("Employee", employee, "holiday_list")
	if not baseline_list:
		baseline_list = frappe.db.get_value("Company", company, "default_holiday_list")

	candidates = []
	if baseline_list:
		candidates.append(baseline_list)
	for fb in fallback_holiday_lists or []:
		if fb and fb not in candidates:
			candidates.append(fb)

	for hl_name in candidates:
		if not frappe.db.exists("Holiday List", hl_name):
			continue
		rows = frappe.get_all(
			"Holiday",
			filters={
				"parent": hl_name,
				"weekly_off": 1,
				"holiday_date": ["between", [year_start, year_end]],
			},
			fields=["holiday_date", "description", "weekly_off", "is_half_day"],
			order_by="holiday_date asc",
		)
		if rows:
			return rows
	return []


def _get_active_calendar_holidays_for_employee(
	emp: dict,
	year: int,
	include_calendar=None,
	extra_holidays_for_preview: list[dict] | None = None,
	exclude_calendar_name: str | None = None,
) -> list[dict]:
	"""
	Collect all active holiday entries across all Approved/Assigned calendars matching this employee
	for the specified year, plus optional preview calendar holidays.
	"""
	entries: list[dict] = []
	cal_filters = {"calendar_year": int(year), "status": ["in", ["Approved", "Assigned"]]}
	approved_names = frappe.get_all("Holiday Management Calendar", filters=cal_filters, pluck="name")

	for cname in approved_names:
		if exclude_calendar_name and cname == exclude_calendar_name:
			continue
		cal_doc = frappe.get_doc("Holiday Management Calendar", cname)
		has_branches = bool(cal_doc.branches)
		has_departments = bool(cal_doc.departments)
		for h in cal_doc.holidays:
			if h.status != "Active":
				continue
			h_dict = h.as_dict()
			if _employee_matches_calendar(emp, cal_doc, h_dict):
				entries.append(
					{
						"calendar": cal_doc.name,
						"calendar_name": cal_doc.calendar_name,
						"holiday_row_uid": h.row_uid,
						"holiday_name": h.holiday_name,
						"holiday_date": str(getdate(h.holiday_date)),
						"holiday_type": h.holiday_type,
						"duration": h.duration,
						"description": h.description or h.holiday_name,
						"company": h.company or emp.get("company"),
						"branch": h.branch or emp.get("branch"),
						"department": h.department or emp.get("department"),
						"branch_scope_explicit": bool(h.branch),
						"dept_scope_explicit": bool(h.department),
						"calendar_has_branches": has_branches,
						"calendar_has_departments": has_departments,
					}
				)

	if include_calendar is not None:
		has_branches = bool(include_calendar.branches)
		has_departments = bool(include_calendar.departments)
		rows = (
			extra_holidays_for_preview
			if extra_holidays_for_preview is not None
			else [h.as_dict() for h in include_calendar.holidays if h.status == "Active"]
		)
		for h in rows:
			if h.get("status", "Active") != "Active":
				continue
			if _employee_matches_calendar(emp, include_calendar, h) or h.get("_force_include"):
				entries.append(
					{
						"calendar": include_calendar.name,
						"calendar_name": include_calendar.calendar_name,
						"holiday_row_uid": h.get("row_uid"),
						"holiday_name": h.get("holiday_name"),
						"holiday_date": str(getdate(h.get("holiday_date"))),
						"holiday_type": h.get("holiday_type"),
						"duration": h.get("duration") or "Full-day",
						"description": h.get("description") or h.get("holiday_name"),
						"company": h.get("company") or emp.get("company"),
						"branch": h.get("branch") or emp.get("branch"),
						"department": h.get("department") or emp.get("department"),
						"branch_scope_explicit": bool(h.get("branch")),
						"dept_scope_explicit": bool(h.get("department")),
						"calendar_has_branches": has_branches,
						"calendar_has_departments": has_departments,
					}
				)

	return entries


def get_matching_employees(cal_doc) -> list[dict]:
	"""Fetch active ERPNext employees matching calendar Company/Branch/Department scope."""
	companies, branches, departments = _get_calendar_scope(cal_doc)
	if not companies:
		frappe.throw(_("Please select at least one Company before reviewing employees."))

	filters: dict = {
		"company": ["in", companies],
		"status": "Active",
	}
	if branches:
		filters["branch"] = ["in", branches]
	if departments:
		filters["department"] = ["in", departments]

	employees = frappe.get_all(
		"Employee",
		filters=filters,
		fields=[
			"name",
			"employee_name",
			"company",
			"branch",
			"department",
			"status",
			"date_of_joining",
			"relieving_date",
		],
		order_by="employee_name asc",
	)
	return [emp for emp in employees if _employee_matches_calendar(emp, cal_doc)]


def generate_preview(calendar_name: str) -> str:
	"""
	Build (or refresh) the Assignment Preview for a calendar without creating ANY assignments.
	Detects manual Holiday List Assignments (Q2) and same-date holiday conflicts (Q3).
	"""
	require_hm_permission("preview")
	cal_doc = frappe.get_doc("Holiday Management Calendar", calendar_name)
	companies, branches, _departments = _get_calendar_scope(cal_doc)
	assert_company_branch_access(companies, branches)

	if not companies:
		frappe.throw(_("Please select at least one Company first."))
	if not any(h.status == "Active" for h in cal_doc.holidays):
		frappe.throw(_("Please add at least one Active holiday before reviewing employees."))

	# Preserve any prior manual exceptions on existing Active preview
	prior_overrides: dict[str, dict] = {}
	old_previews = frappe.get_all(
		"Holiday Assignment Preview",
		filters={"calendar": cal_doc.name, "preview_status": "Active"},
		pluck="name",
	)
	for old_name in old_previews:
		old_doc = frappe.get_doc("Holiday Assignment Preview", old_name)
		for row in old_doc.employees:
			if row.selection_source in ("Manually Added", "Manually Removed"):
				prior_overrides[row.employee] = {
					"included": row.included,
					"selection_source": row.selection_source,
					"manual_override_reason": row.manual_override_reason,
					"override_by": row.override_by,
					"override_on": row.override_on,
				}
		old_doc.preview_status = "Superseded"
		old_doc.save(ignore_permissions=True)

	matched = get_matching_employees(cal_doc)
	matched_ids = {e["name"] for e in matched}

	# Ensure manually added employees stay visible
	extra_ids = [eid for eid, ov in prior_overrides.items() if eid not in matched_ids and ov["selection_source"] == "Manually Added"]
	if extra_ids:
		extras = frappe.get_all(
			"Employee",
			filters={"name": ["in", extra_ids]},
			fields=[
				"name",
				"employee_name",
				"company",
				"branch",
				"department",
				"status",
				"date_of_joining",
				"relieving_date",
			],
		)
		matched.extend(extras)

	preview = frappe.new_doc("Holiday Assignment Preview")
	preview.calendar = cal_doc.name
	preview.preview_status = "Active"
	preview.generated_by = frappe.session.user
	preview.generated_on = now_datetime()

	conflict_messages: list[str] = []
	total_included = 0
	total_excluded = 0
	manual_skipped = 0

	for emp in matched:
		eid = emp["name"]
		manual_hla = _get_manual_employee_hla(eid, int(cal_doc.calendar_year))
		has_manual = 1 if manual_hla else 0
		existing_hl = manual_hla.holiday_list if manual_hla else None

		# Conflict check against already-approved calendars for the same year
		candidates = _get_active_calendar_holidays_for_employee(
			emp,
			int(cal_doc.calendar_year),
			include_calendar=cal_doc,
			exclude_calendar_name=cal_doc.name,
		)
		_resolved, emp_conflicts = resolve_employee_holidays(candidates)
		conflict_note = "\n".join(c["message"] for c in emp_conflicts)
		for c in emp_conflicts:
			if c["message"] not in conflict_messages:
				conflict_messages.append(c["message"])

		ov = prior_overrides.get(eid)
		if ov:
			included = int(ov["included"])
			source = ov["selection_source"]
			reason = ov["manual_override_reason"]
			ov_by = ov["override_by"]
			ov_on = ov["override_on"]
		elif has_manual:
			included = 0
			source = "Manual Assignment Skipped"
			reason = _("Skipped automatically because employee already has a manual Holiday List Assignment.")
			ov_by = None
			ov_on = None
			manual_skipped += 1
		else:
			included = 1
			source = "Rule Matched"
			reason = ""
			ov_by = None
			ov_on = None

		if included:
			total_included += 1
		else:
			total_excluded += 1

		preview.append(
			"employees",
			{
				"employee": eid,
				"employee_name": emp.get("employee_name"),
				"company": emp.get("company"),
				"branch": emp.get("branch"),
				"department": emp.get("department"),
				"employee_status": emp.get("status"),
				"included": included,
				"selection_source": source,
				"has_manual_assignment": has_manual,
				"existing_holiday_list": existing_hl,
				"manual_override_reason": reason,
				"override_by": ov_by,
				"override_on": ov_on,
				"conflict_note": conflict_note,
			},
		)

	preview.total_matched = len(matched)
	preview.total_included = total_included
	preview.total_excluded = total_excluded
	preview.manual_assignment_skipped = manual_skipped
	preview.has_conflicts = 1 if conflict_messages else 0
	preview.conflict_summary = "\n".join(conflict_messages)
	preview.insert(ignore_permissions=True)

	if cal_doc.status == "Draft":
		cal_doc.flags.hm_allow_status = True
		cal_doc.flags.hm_skip_audit = True
		cal_doc.status = "Preview"
		cal_doc.save(ignore_permissions=True)

	return preview.name


def _recalculate_preview_counts(preview) -> None:
	preview.total_matched = len(preview.employees)
	preview.total_included = sum(1 for r in preview.employees if r.included)
	preview.total_excluded = sum(1 for r in preview.employees if not r.included)
	preview.manual_assignment_skipped = sum(
		1 for r in preview.employees if r.selection_source == "Manual Assignment Skipped"
	)


def update_preview_employee(
	preview_name: str,
	employee: str,
	action: str,
	reason: str,
) -> dict:
	"""
	Manual exception mechanism on Review Employees: add or remove an individual employee.
	Records Employee, Action, Reason, User, and Timestamp in both Preview and Change History.
	"""
	require_hm_permission("modify_preview")
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Please provide a reason for this manual employee change."))

	preview = frappe.get_doc("Holiday Assignment Preview", preview_name)
	if preview.preview_status != "Active":
		frappe.throw(_("This preview is no longer active. Please generate a fresh preview."))

	cal_doc = frappe.get_doc("Holiday Management Calendar", preview.calendar)
	companies, branches, _departments = _get_calendar_scope(cal_doc)
	assert_company_branch_access(companies, branches)

	emp = frappe.db.get_value(
		"Employee",
		employee,
		["name", "employee_name", "company", "branch", "department", "status"],
		as_dict=True,
	)
	if not emp:
		frappe.throw(_("Employee {0} not found.").format(employee))
	assert_company_branch_access([emp.company] if emp.company else [], [emp.branch] if emp.branch else [])

	existing_row = next((r for r in preview.employees if r.employee == employee), None)
	now = now_datetime()

	if action == "add":
		if existing_row:
			existing_row.included = 1
			existing_row.selection_source = "Manually Added"
			existing_row.manual_override_reason = reason
			existing_row.override_by = frappe.session.user
			existing_row.override_on = now
		else:
			manual_hla = _get_manual_employee_hla(employee, int(cal_doc.calendar_year))
			preview.append(
				"employees",
				{
					"employee": emp.name,
					"employee_name": emp.employee_name,
					"company": emp.company,
					"branch": emp.branch,
					"department": emp.department,
					"employee_status": emp.status,
					"included": 1,
					"selection_source": "Manually Added",
					"has_manual_assignment": 1 if manual_hla else 0,
					"existing_holiday_list": manual_hla.holiday_list if manual_hla else None,
					"manual_override_reason": reason,
					"override_by": frappe.session.user,
					"override_on": now,
				},
			)
		audit_action = "Manual Employee Added"
	elif action == "remove":
		if not existing_row:
			frappe.throw(_("Employee {0} is not in this preview.").format(employee))
		existing_row.included = 0
		existing_row.selection_source = "Manually Removed"
		existing_row.manual_override_reason = reason
		existing_row.override_by = frappe.session.user
		existing_row.override_on = now
		audit_action = "Manual Employee Removed"
	else:
		frappe.throw(_("Invalid action. Use 'add' or 'remove'."))

	_recalculate_preview_counts(preview)
	preview.save(ignore_permissions=True)

	log_change(
		action=audit_action,
		calendar=cal_doc.name,
		employee=emp.name,
		new_value={"action": action, "included": 1 if action == "add" else 0},
		reason=reason,
		company=emp.company,
		branch=emp.branch,
	)

	return {
		"preview": preview.name,
		"total_included": preview.total_included,
		"total_excluded": preview.total_excluded,
	}


def _find_matching_standard_holiday_list(year: int, resolved_holidays: list[dict]) -> str | None:
	"""
	If an existing standard (non-managed) ERPNext Holiday List already contains the exact same
	set of non-weekly holidays for `year`, reuse it directly instead of creating a duplicate HM-* list.
	This preserves all weekly offs (e.g. Sundays) on that list and keeps Holiday Lists clean.
	"""
	if not resolved_holidays:
		return None

	desired = {
		(
			str(getdate(h["holiday_date"])),
			(h.get("holiday_name") or h.get("description") or "").strip().lower(),
			1 if h.get("duration") == "Half-day" else 0,
		)
		for h in resolved_holidays
	}

	year_start = f"{year}-01-01"
	year_end = f"{year}-12-31"
	hl_filters: dict = {"from_date": ["<=", year_start], "to_date": [">=", year_end]}
	if frappe.db.has_column("Holiday List", "custom_hm_managed"):
		hl_filters["custom_hm_managed"] = 0

	for hl_name in frappe.get_all("Holiday List", filters=hl_filters, pluck="name"):
		rows = frappe.get_all(
			"Holiday",
			filters={"parent": hl_name, "weekly_off": 0, "holiday_date": ["between", [year_start, year_end]]},
			fields=["holiday_date", "description", "is_half_day"],
		)
		existing = {
			(
				str(getdate(r.holiday_date)),
				frappe.utils.strip_html_tags(r.description or "").strip().lower(),
				int(r.is_half_day or 0),
			)
			for r in rows
		}
		if existing == desired:
			return hl_name
	return None


def _get_or_create_managed_holiday_list(
	company: str,
	year: int,
	weekly_offs: list[dict],
	resolved_holidays: list[dict],
	update_existing_hl: str | None = None,
) -> str:
	"""
	Reuse an existing matching standard Holiday List when exact non-weekly holidays match
	(avoids creating a confusing duplicate HM-* list). When `update_existing_hl` is a
	managed HM-* list used exclusively for the calendar being synced, update it in place
	instead of spawning a new duplicate HM-* list on every edit.
	"""
	exact_standard = _find_matching_standard_holiday_list(year, resolved_holidays)
	if exact_standard:
		return exact_standard

	year_start = f"{year}-01-01"
	year_end = f"{year}-12-31"

	holiday_by_date: dict[str, dict] = {}
	# Add weekly offs first
	for wo in weekly_offs:
		dkey = str(getdate(wo["holiday_date"]))
		holiday_by_date[dkey] = {
			"holiday_date": dkey,
			"description": wo.get("description") or "Weekly Off",
			"weekly_off": 1,
			"is_half_day": int(wo.get("is_half_day") or 0),
			"custom_hm_managed": 0,
		}

	# Layer app-managed holidays (do not clash if holiday falls on a weekly off: holiday label takes display)
	for h in resolved_holidays:
		dkey = str(getdate(h["holiday_date"]))
		holiday_by_date[dkey] = {
			"holiday_date": dkey,
			"description": h.get("holiday_name") or h.get("description") or "Holiday",
			"weekly_off": 0,
			"is_half_day": 1 if h.get("duration") == "Half-day" else 0,
			"custom_hm_managed": 1,
		}

	sorted_rows = [holiday_by_date[k] for k in sorted(holiday_by_date.keys())]
	sig_payload = json.dumps({"company": company, "year": year, "rows": sorted_rows}, sort_keys=True)
	sig_hash = hashlib.sha256(sig_payload.encode("utf-8")).hexdigest()[:16]

	existing_hl = frappe.db.get_value(
		"Holiday List",
		{"custom_hm_managed": 1, "custom_hm_source_hash": sig_hash},
		"name",
	)
	if existing_hl:
		return existing_hl

	# Reuse & update the existing managed HM-* list in place instead of spawning a duplicate
	if (
		update_existing_hl
		and frappe.db.exists("Holiday List", update_existing_hl)
		and frappe.db.get_value("Holiday List", update_existing_hl, "custom_hm_managed")
	):
		hl_doc = frappe.get_doc("Holiday List", update_existing_hl)
		hl_doc.set("holidays", [])
		for row in sorted_rows:
			hl_doc.append("holidays", row)
		hl_doc.custom_hm_source_hash = sig_hash
		hl_doc.save(ignore_permissions=True)
		return hl_doc.name

	hl_name = f"HM-{company[:18].strip()}-{year}-{sig_hash[:8]}"
	if frappe.db.exists("Holiday List", hl_name):
		return hl_name

	hl = frappe.new_doc("Holiday List")
	hl.holiday_list_name = hl_name
	hl.from_date = year_start
	hl.to_date = year_end
	hl.custom_hm_managed = 1
	hl.custom_hm_source_hash = sig_hash
	for row in sorted_rows:
		hl.append("holidays", row)
	hl.insert(ignore_permissions=True)
	return hl.name


def _ensure_managed_hla(
	employee: str,
	holiday_list: str,
	from_date: str,
	calendar_name: str | None = None,
	allow_replace_manual: bool = False,
) -> str:
	"""
	Ensure the employee has an app-managed Holiday List Assignment pointing to `holiday_list`
	starting from `from_date`. Leaves unrelated manual assignments intact unless explicitly opted in.
	"""
	existing_same_date = frappe.get_all(
		"Holiday List Assignment",
		filters={
			"applicable_for": "Employee",
			"assigned_to": employee,
			"from_date": from_date,
			"docstatus": 1,
		},
		fields=["name", "holiday_list", "custom_hm_managed"],
	)
	for row in existing_same_date:
		if row.holiday_list == holiday_list:
			return row.name
		if row.custom_hm_managed or allow_replace_manual:
			old_hla = frappe.get_doc("Holiday List Assignment", row.name)
			old_hla.cancel()
		else:
			frappe.throw(
				_("Employee {0} already has a manual Holiday List Assignment ({1}) on {2}.").format(
					employee, row.name, formatdate(from_date)
				)
			)

	hla = frappe.new_doc("Holiday List Assignment")
	hla.applicable_for = "Employee"
	hla.assigned_to = employee
	hla.holiday_list = holiday_list
	hla.from_date = from_date
	hla.custom_hm_managed = 1
	hla.custom_hm_calendar = calendar_name
	hla.insert(ignore_permissions=True)
	hla.submit()
	return hla.name


def sync_employee_for_year(
	employee: str,
	year: int,
	effective_from: str | None = None,
	source: str = "Employee Sync",
	trigger_calendar: str | None = None,
	override_extra_calendar: str | None = None,
	allow_replace_manual: bool = False,
	skip_if_manual: bool = True,
	force_include_calendar: bool = False,
) -> dict:
	"""
	Idempotent single-employee synchronization for a given calendar year.
	- Combines all non-conflicting holidays from Approved/Assigned calendars (Q3).
	- Creates/reuses an app-managed ERPNext Holiday List preserving weekly offs (Q1).
	- Respects manual Holiday List Assignments unless explicitly opted in (Q2).
	- Preserves historical Holiday Assignment Records (never deletes past dates).
	"""
	emp = frappe.db.get_value(
		"Employee",
		employee,
		[
			"name",
			"employee_name",
			"company",
			"branch",
			"department",
			"status",
			"date_of_joining",
			"relieving_date",
		],
		as_dict=True,
	)
	if not emp:
		return {"status": "skipped", "reason": "Employee not found"}

	eff_date = str(getdate(effective_from or today()))
	year_start = f"{year}-01-01"
	year_end = f"{year}-12-31"
	assignment_start = max(eff_date, year_start)
	if assignment_start > year_end:
		return {"status": "skipped", "reason": "Effective date is after calendar year"}

	# If employee is inactive/left -> stop future assignments, keep historical
	if emp.status != "Active" or (emp.relieving_date and getdate(emp.relieving_date) < getdate(eff_date)):
		cutoff = str(getdate(emp.relieving_date)) if emp.relieving_date else eff_date
		removed_count = _remove_future_assignment_records(employee, year, cutoff, reason="Employee inactive/resigned")
		return {"status": "deactivated", "removed": removed_count}

	if skip_if_manual and not allow_replace_manual:
		manual_hla = _get_manual_employee_hla(employee, year)
		if manual_hla:
			return {
				"status": "skipped_manual",
				"reason": f"Manual Holiday List Assignment exists ({manual_hla.name})",
			}

	include_cal = None
	extra_rows = None
	if force_include_calendar and override_extra_calendar:
		include_cal = frappe.get_doc("Holiday Management Calendar", override_extra_calendar)
		extra_rows = [dict(h.as_dict(), _force_include=1) for h in include_cal.holidays if h.status == "Active"]

	candidates = _get_active_calendar_holidays_for_employee(
		emp,
		year,
		include_calendar=include_cal,
		extra_holidays_for_preview=extra_rows,
		exclude_calendar_name=override_extra_calendar if force_include_calendar else None,
	)
	resolved, conflicts = resolve_employee_holidays(candidates)
	if conflicts:
		return {"status": "conflict", "conflicts": conflicts}

	# Filter to holidays valid from employment start through end of year
	valid_holidays = [
		h
		for h in resolved
		if (not emp.date_of_joining or getdate(h["holiday_date"]) >= getdate(emp.date_of_joining))
		and (not emp.relieving_date or getdate(h["holiday_date"]) <= getdate(emp.relieving_date))
	]

	# Manage ERPNext Holiday List + Assignment
	fallback_source_hls: list[str] = []
	cal_names = sorted({h.get("calendar") for h in valid_holidays if h.get("calendar")})
	if trigger_calendar and trigger_calendar not in cal_names:
		cal_names.insert(0, trigger_calendar)
	if cal_names and frappe.db.has_column("Holiday Management Calendar", "source_holiday_list"):
		for cn in cal_names:
			shl = frappe.db.get_value("Holiday Management Calendar", cn, "source_holiday_list")
			if shl and shl not in fallback_source_hls:
				fallback_source_hls.append(shl)

	weekly_offs = _get_baseline_weekly_offs(
		employee, emp.company, year, fallback_holiday_lists=fallback_source_hls
	)
	managed_hl = None
	managed_hla = None
	if valid_holidays:
		# When syncing from a Holiday List edit, reuse an existing HM-* list in place if safe
		reusable_hl = None
		if source == "Holiday List Sync" and trigger_calendar:
			cur_hl = frappe.db.get_value(
				"Holiday Assignment Record",
				{"employee": employee, "calendar": trigger_calendar, "status": "Active"},
				"erpnext_holiday_list",
			)
			if cur_hl and frappe.db.get_value("Holiday List", cur_hl, "custom_hm_managed"):
				other_cals = frappe.db.sql(
					"""
					SELECT DISTINCT calendar
					FROM `tabHoliday Assignment Record`
					WHERE erpnext_holiday_list = %s
					  AND status = 'Active'
					  AND calendar NOT IN %s
					LIMIT 1
					""",
					(cur_hl, tuple(cal_names) if cal_names else (trigger_calendar,)),
				)
				if not other_cals:
					reusable_hl = cur_hl

		managed_hl = _get_or_create_managed_holiday_list(
			emp.company,
			year,
			weekly_offs,
			valid_holidays,
			update_existing_hl=reusable_hl,
		)
		managed_hla = _ensure_managed_hla(
			employee,
			managed_hl,
			assignment_start,
			calendar_name=trigger_calendar,
			allow_replace_manual=allow_replace_manual,
		)

	# Reconcile Holiday Assignment Records (future only; preserve historical!)
	active_records = frappe.get_all(
		"Holiday Assignment Record",
		filters={
			"employee": employee,
			"status": "Active",
			"holiday_date": ["between", [year_start, year_end]],
		},
		fields=["name", "calendar", "holiday_row_uid", "holiday_date", "holiday_name", "duration"],
	)
	active_by_key = {(r.calendar, r.holiday_row_uid): r for r in active_records}
	desired_keys = {(h["calendar"], h["holiday_row_uid"]) for h in valid_holidays}

	created = 0
	updated = 0
	removed = 0

	# Mark removed ONLY for future records no longer applicable
	for rec in active_records:
		key = (rec.calendar, rec.holiday_row_uid)
		if key not in desired_keys and getdate(rec.holiday_date) >= getdate(eff_date):
			frappe.db.set_value(
				"Holiday Assignment Record",
				rec.name,
				{"status": "Removed", "effective_to": eff_date},
			)
			removed += 1

	# Create / update desired future records (or initial assignment records)
	for h in valid_holidays:
		key = (h["calendar"], h["holiday_row_uid"])
		if key in active_by_key:
			rec = active_by_key[key]
			frappe.db.set_value(
				"Holiday Assignment Record",
				rec.name,
				{
					"holiday_name": h["holiday_name"],
					"holiday_date": h["holiday_date"],
					"holiday_type": h.get("holiday_type"),
					"duration": h.get("duration") or "Full-day",
					"company": emp.company,
					"branch": emp.branch,
					"department": emp.department,
					"erpnext_holiday_list": managed_hl,
					"erpnext_holiday_list_assignment": managed_hla,
				},
			)
			updated += 1
		else:
			rec_doc = frappe.new_doc("Holiday Assignment Record")
			rec_doc.calendar = h["calendar"]
			rec_doc.holiday_row_uid = h["holiday_row_uid"]
			rec_doc.holiday_name = h["holiday_name"]
			rec_doc.holiday_date = h["holiday_date"]
			rec_doc.holiday_type = h.get("holiday_type")
			rec_doc.duration = h.get("duration") or "Full-day"
			rec_doc.employee = employee
			rec_doc.employee_name = emp.employee_name
			rec_doc.company = emp.company
			rec_doc.branch = emp.branch
			rec_doc.department = emp.department
			rec_doc.erpnext_holiday_list = managed_hl
			rec_doc.erpnext_holiday_list_assignment = managed_hla
			rec_doc.status = "Active"
			rec_doc.effective_from = assignment_start
			rec_doc.source = source
			rec_doc.insert(ignore_permissions=True)
			created += 1

	return {
		"status": "synced",
		"holiday_list": managed_hl,
		"holiday_list_assignment": managed_hla,
		"created": created,
		"updated": updated,
		"removed": removed,
	}


def _remove_future_assignment_records(employee: str, year: int, cutoff_date: str, reason: str = "") -> int:
	year_end = f"{year}-12-31"
	records = frappe.get_all(
		"Holiday Assignment Record",
		filters={
			"employee": employee,
			"status": "Active",
			"holiday_date": ["between", [cutoff_date, year_end]],
		},
		pluck="name",
	)
	for name in records:
		frappe.db.set_value(
			"Holiday Assignment Record",
			name,
			{"status": "Removed", "effective_to": cutoff_date},
		)
	if records:
		log_change(
			action="Future Assignments Removed",
			employee=employee,
			new_value={"removed_count": len(records), "cutoff_date": cutoff_date},
			reason=reason,
		)
	return len(records)


def approve_and_assign_calendar(
	calendar_name: str,
	preview_name: str | None = None,
	notify_employees: bool = False,
	notify_hr: bool = False,
	send_in_app: bool = True,
	send_email: bool = False,
) -> dict:
	"""
	Transaction-safe approval & assignment workflow: DRAFT/PREVIEW -> APPROVED -> ASSIGNED.
	- Blocks if ambiguous conflicts exist.
	- Skips manual Holiday List Assignments unless manually opted in on preview (Q2).
	- Sends notifications ONLY AFTER assignment succeeds.
	"""
	require_hm_permission("approve")
	cal_doc = frappe.get_doc("Holiday Management Calendar", calendar_name)
	companies, branches, _depts = _get_calendar_scope(cal_doc)
	assert_company_branch_access(companies, branches)

	if cal_doc.status in ("Approved", "Assigned"):
		return {
			"status": cal_doc.status,
			"assigned_count": cal_doc.assigned_employee_count,
			"already_assigned": True,
		}

	if not preview_name:
		active_previews = frappe.get_all(
			"Holiday Assignment Preview",
			filters={"calendar": cal_doc.name, "preview_status": "Active"},
			order_by="creation desc",
			limit=1,
			pluck="name",
		)
		if active_previews:
			preview_name = active_previews[0]
		else:
			preview_name = generate_preview(cal_doc.name)
			cal_doc.reload()

	preview = frappe.get_doc("Holiday Assignment Preview", preview_name)
	if preview.has_conflicts:
		frappe.throw(
			_(
				"Cannot approve automatically because conflicting holiday dates were detected:\n{0}"
			).format(preview.conflict_summary)
		)

	included_rows = [r for r in preview.employees if r.included]
	if not included_rows:
		frappe.throw(_("No employees are included in the preview to assign."))

	year = int(cal_doc.calendar_year)
	year_start = f"{year}-01-01"
	effective_from = max(year_start, str(getdate(today()))) if year == getdate(today()).year else year_start

	frappe.db.savepoint("hm_approve_assign")
	try:
		cal_doc.flags.hm_allow_status = True
		cal_doc.flags.hm_skip_audit = True
		cal_doc.status = "Approved"
		cal_doc.approved_by = frappe.session.user
		cal_doc.approved_on = now_datetime()
		cal_doc.save(ignore_permissions=True)

		assigned_employees: list[str] = []
		skipped: list[dict] = []

		for row in included_rows:
			manual_opt_in = row.selection_source == "Manually Added"
			res = sync_employee_for_year(
				employee=row.employee,
				year=year,
				effective_from=effective_from,
				source="Manual Exception" if manual_opt_in else "Calendar Approval",
				trigger_calendar=cal_doc.name,
				override_extra_calendar=cal_doc.name if manual_opt_in else None,
				allow_replace_manual=manual_opt_in,
				skip_if_manual=not manual_opt_in,
				force_include_calendar=manual_opt_in,
			)
			if res["status"] == "conflict":
				msgs = "; ".join(c["message"] for c in res["conflicts"])
				frappe.throw(_("Conflict detected for employee {0}: {1}").format(row.employee, msgs))
			elif res["status"] == "synced":
				assigned_employees.append(row.employee)
			else:
				skipped.append({"employee": row.employee, "reason": res.get("reason")})

		cal_doc.flags.hm_allow_status = True
		cal_doc.flags.hm_skip_audit = True
		cal_doc.status = "Assigned"
		cal_doc.assigned_on = now_datetime()
		cal_doc.assigned_employee_count = len(assigned_employees)
		cal_doc.last_sync_status = f"Assigned {len(assigned_employees)} employee(s)"
		cal_doc.save(ignore_permissions=True)

		preview.preview_status = "Applied"
		preview.save(ignore_permissions=True)

		log_change(
			action="Calendar Approved and Assigned",
			calendar=cal_doc.name,
			new_value={
				"assigned_employees": len(assigned_employees),
				"skipped": len(skipped),
				"approved_by": frappe.session.user,
			},
			company=companies[0] if len(companies) == 1 else None,
			branch=branches[0] if len(branches) == 1 else None,
		)
	except Exception:
		frappe.db.rollback(save_point="hm_approve_assign")
		raise

	# Notifications are dispatched strictly AFTER successful assignment (failures never cancel assignment)
	notif_summary = send_holiday_notifications(
		calendar=cal_doc.name,
		notification_type="New Holiday Assignment",
		affected_employees=assigned_employees,
		notify_employees=bool(notify_employees),
		notify_hr=bool(notify_hr),
		send_in_app=bool(send_in_app),
		send_email=bool(send_email),
		total_holidays=cal_doc.active_holidays,
	)

	return {
		"status": "Assigned",
		"assigned_count": len(assigned_employees),
		"skipped": skipped,
		"notifications": notif_summary,
	}


def _get_affected_employees_for_calendar(calendar_name: str, holiday_row_uid: str | None = None) -> list[str]:
	filters: dict = {"calendar": calendar_name, "status": "Active"}
	if holiday_row_uid:
		filters["holiday_row_uid"] = holiday_row_uid
	emps = frappe.get_all("Holiday Assignment Record", filters=filters, pluck="employee")
	return sorted(set(emps))


def _sync_employees_after_approved_edit(calendar_name: str, employees: list[str], year: int) -> None:
	for emp in employees:
		res = sync_employee_for_year(
			employee=emp,
			year=year,
			effective_from=today(),
			source="Approved Calendar Edit",
			trigger_calendar=calendar_name,
		)
		if res["status"] == "conflict":
			msgs = "; ".join(c["message"] for c in res["conflicts"])
			frappe.throw(_("Conflict detected for employee {0}: {1}").format(emp, msgs))


def modify_approved_holiday(
	calendar_name: str,
	row_uid: str,
	updates: dict,
	notify_employees: bool = False,
	notify_hr: bool = False,
	send_in_app: bool = True,
	send_email: bool = False,
) -> dict:
	"""Edit a holiday directly on an Approved/Assigned calendar (Q5 protects past dates)."""
	require_hm_permission("edit")
	cal_doc = frappe.get_doc("Holiday Management Calendar", calendar_name)
	companies, branches, _depts = _get_calendar_scope(cal_doc)
	assert_company_branch_access(companies, branches)

	target = next((h for h in cal_doc.holidays if h.row_uid == row_uid), None)
	if not target:
		frappe.throw(_("Holiday row not found."))

	old_val = {
		"holiday_name": target.holiday_name,
		"holiday_date": str(target.holiday_date),
		"description": target.description,
		"holiday_type": target.holiday_type,
		"duration": target.duration,
		"status": target.status,
	}

	allowed_fields = ("holiday_name", "holiday_date", "description", "holiday_type", "duration", "status")
	for f in allowed_fields:
		if f in updates and updates[f] is not None:
			target.set(f, updates[f])

	date_changed = str(getdate(old_val["holiday_date"])) != str(getdate(target.holiday_date))
	status_deactivated = old_val["status"] == "Active" and target.status == "Inactive"
	affected = _get_affected_employees_for_calendar(cal_doc.name, row_uid)

	frappe.db.savepoint("hm_edit_approved")
	try:
		cal_doc.save(ignore_permissions=True)
		if cal_doc.status in ("Approved", "Assigned"):
			# Also catch newly eligible employees if holiday became active or stayed active
			if not affected:
				affected = [e["name"] for e in get_matching_employees(cal_doc)]
			_sync_employees_after_approved_edit(cal_doc.name, affected, int(cal_doc.calendar_year))

		action_label = (
			"Holiday Date Changed"
			if date_changed
			else "Holiday Marked Inactive"
			if status_deactivated
			else "Holiday Updated"
		)
		log_change(
			action=action_label,
			calendar=cal_doc.name,
			holiday_row_uid=row_uid,
			holiday_name=target.holiday_name,
			holiday_date=str(target.holiday_date),
			previous_value=old_val,
			new_value={f: target.get(f) for f in allowed_fields},
			company=companies[0] if len(companies) == 1 else None,
			branch=branches[0] if len(branches) == 1 else None,
		)
	except Exception:
		frappe.db.rollback(save_point="hm_edit_approved")
		raise

	notif_summary = {"sent": 0, "failed": 0, "skipped": 0}
	if cal_doc.status in ("Approved", "Assigned"):
		notif_summary = send_holiday_notifications(
			calendar=cal_doc.name,
			notification_type=action_label,
			affected_employees=affected,
			notify_employees=bool(notify_employees),
			notify_hr=bool(notify_hr),
			send_in_app=bool(send_in_app),
			send_email=bool(send_email),
			holiday_row_uid=row_uid,
			holiday_name=target.holiday_name,
			holiday_date=str(target.holiday_date),
			old_date=old_val["holiday_date"] if date_changed else None,
			duration=target.duration,
		)

	return {"status": "updated", "affected_count": len(affected), "notifications": notif_summary}


def delete_approved_holiday(
	calendar_name: str,
	row_uid: str,
	notify_employees: bool = False,
	notify_hr: bool = False,
	send_in_app: bool = True,
	send_email: bool = False,
) -> dict:
	"""Delete a future holiday from a calendar, removing only its future employee assignments."""
	require_hm_permission("delete")
	cal_doc = frappe.get_doc("Holiday Management Calendar", calendar_name)
	companies, branches, _depts = _get_calendar_scope(cal_doc)
	assert_company_branch_access(companies, branches)

	target = next((h for h in cal_doc.holidays if h.row_uid == row_uid), None)
	if not target:
		frappe.throw(_("Holiday row not found."))

	old_val = {
		"holiday_name": target.holiday_name,
		"holiday_date": str(target.holiday_date),
		"holiday_type": target.holiday_type,
		"duration": target.duration,
	}
	affected = _get_affected_employees_for_calendar(cal_doc.name, row_uid)

	frappe.db.savepoint("hm_delete_holiday")
	try:
		cal_doc.remove(target)
		cal_doc.save(ignore_permissions=True)

		if cal_doc.status in ("Approved", "Assigned") and affected:
			_sync_employees_after_approved_edit(cal_doc.name, affected, int(cal_doc.calendar_year))

		log_change(
			action="Holiday Deleted",
			calendar=cal_doc.name,
			holiday_row_uid=row_uid,
			holiday_name=old_val["holiday_name"],
			holiday_date=old_val["holiday_date"],
			previous_value=old_val,
			company=companies[0] if len(companies) == 1 else None,
			branch=branches[0] if len(branches) == 1 else None,
		)
	except Exception:
		frappe.db.rollback(save_point="hm_delete_holiday")
		raise

	notif_summary = {"sent": 0, "failed": 0, "skipped": 0}
	if cal_doc.status in ("Approved", "Assigned") and affected:
		notif_summary = send_holiday_notifications(
			calendar=cal_doc.name,
			notification_type="Holiday Deleted",
			affected_employees=affected,
			notify_employees=bool(notify_employees),
			notify_hr=bool(notify_hr),
			send_in_app=bool(send_in_app),
			send_email=bool(send_email),
			holiday_row_uid=row_uid,
			holiday_name=old_val["holiday_name"],
			holiday_date=old_val["holiday_date"],
		)

	return {"status": "deleted", "affected_count": len(affected), "notifications": notif_summary}


def _shift_date_to_year(d, target_year: int) -> str:
	"""Shift a holiday date's year to target_year safely (handles Feb 29 on non-leap years)."""
	dt = getdate(d)
	try:
		return str(dt.replace(year=target_year))
	except ValueError:
		# Feb 29 -> Feb 28 when target year is not a leap year
		return str(dt.replace(year=target_year, day=28))


def copy_calendar_to_year(
	source_calendar: str,
	target_year: int,
	new_name: str | None = None,
) -> str:
	"""
	Copy Previous Year -> Target Year.
	Automatically updates each copied holiday's year to `target_year` (handling Feb 29 safely).
	New calendar stays Draft so HR can review/adjust movable festival dates before approval.
	"""
	require_hm_permission("copy_calendar")
	src = frappe.get_doc("Holiday Management Calendar", source_calendar)
	companies, branches, _depts = _get_calendar_scope(src)
	assert_company_branch_access(companies, branches)

	target_year = int(target_year)
	if not (2000 <= target_year <= 2100):
		frappe.throw(_("Please enter a valid target year."))

	new_doc = frappe.new_doc("Holiday Management Calendar")
	new_doc.calendar_name = (new_name or f"{src.calendar_name} ({target_year})").strip()
	new_doc.calendar_year = target_year
	new_doc.description = src.description
	new_doc.status = "Draft"
	new_doc.source_calendar = src.name

	for c in src.companies:
		new_doc.append("companies", {"company": c.company})
	for b in src.branches:
		new_doc.append("branches", {"branch": b.branch, "company": b.company})
	for d in src.departments:
		new_doc.append("departments", {"department": d.department, "company": d.company})

	# Shift holiday date year to target_year (HR reviews movable dates before approval)
	for h in src.holidays:
		new_doc.append(
			"holidays",
			{
				"holiday_name": h.holiday_name,
				"holiday_date": _shift_date_to_year(h.holiday_date, target_year),
				"description": h.description,
				"holiday_type": h.holiday_type,
				"duration": h.duration,
				"status": h.status,
				"company": h.company,
				"branch": h.branch,
				"department": h.department,
			},
		)

	new_doc.ensure_holiday_uids()
	new_doc.update_holiday_counts()
	new_doc.insert(ignore_permissions=True)

	log_change(
		action="Calendar Copied",
		calendar=new_doc.name,
		previous_value={"source_calendar": src.name, "source_year": src.calendar_year},
		new_value={
			"target_year": target_year,
			"total_holidays": new_doc.total_holidays,
			"note": f"Holiday years updated to {target_year}. Please review movable festival dates before approval.",
		},
		company=companies[0] if len(companies) == 1 else None,
		branch=branches[0] if len(branches) == 1 else None,
	)
	return new_doc.name
