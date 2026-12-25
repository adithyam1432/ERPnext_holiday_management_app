# Copyright (c) 2026, Holiday Management Team and contributors
# For license information, please see license.txt

from __future__ import annotations

import frappe
from frappe.utils import getdate

from holiday_management.services.permissions import (
	get_user_scope,
	has_hm_permission,
	require_hm_permission,
)


def _apply_scope_conditions(
	conditions: list[str],
	params: dict,
	alias: str,
	company: str | None = None,
	branch: str | None = None,
) -> None:
	scope = get_user_scope()
	if scope["companies"] is not None:
		if company and company not in scope["companies"]:
			conditions.append("1=0")
			return
		conditions.append(f"{alias}.company IN %(allowed_companies)s")
		params["allowed_companies"] = tuple(scope["companies"])
	if company:
		conditions.append(f"{alias}.company = %(company)s")
		params["company"] = company

	if scope["branches"] is not None:
		if branch and branch not in scope["branches"]:
			conditions.append("1=0")
			return
		conditions.append(f"{alias}.branch IN %(allowed_branches)s")
		params["allowed_branches"] = tuple(scope["branches"])
	if branch:
		conditions.append(f"{alias}.branch = %(branch)s")
		params["branch"] = branch


def get_dashboard_summary() -> dict:
	"""Return live, permission-scoped dashboard statistics (zero fabricated data)."""
	calendars = frappe.get_list(
		"Holiday Management Calendar",
		fields=[
			"name",
			"calendar_name",
			"calendar_year",
			"status",
			"active_holidays",
			"total_holidays",
			"assigned_employee_count",
			"modified",
			"creation",
		],
		order_by="modified desc",
		limit_page_length=200,
	)

	total_calendars = len(calendars)
	draft_calendars = sum(1 for c in calendars if c.status in ("Draft", "Preview"))
	approved_calendars = sum(1 for c in calendars if c.status in ("Approved", "Assigned"))
	active_holidays = sum(int(c.active_holidays or 0) for c in calendars if c.status in ("Approved", "Assigned"))

	# Distinct assigned employees scoped strictly to user permissions
	emp_conditions = ["ar.status = 'Active'"]
	emp_params: dict = {}
	_apply_scope_conditions(emp_conditions, emp_params, "ar")
	assigned_emp_row = frappe.db.sql(
		f"SELECT COUNT(DISTINCT ar.employee) AS cnt FROM `tabHoliday Assignment Record` ar WHERE {' AND '.join(emp_conditions)}",
		emp_params,
		as_dict=True,
	)
	total_assigned_employees = int(assigned_emp_row[0].cnt) if assigned_emp_row else 0

	failed_notifications = 0
	if has_hm_permission("view_notification_history"):
		failed_notifications = len(
			frappe.get_list("Holiday Notification Log", filters={"status": "Failed"}, pluck="name")
		)

	recent_activity = []
	if has_hm_permission("view_history"):
		recent_activity = frappe.get_list(
			"Holiday Change History",
			fields=["name", "action", "calendar", "holiday_name", "employee", "user", "timestamp"],
			order_by="timestamp desc",
			limit_page_length=8,
		)

	pending_drafts = [c for c in calendars if c.status in ("Draft", "Preview")][:6]
	recent_calendars = calendars[:6]

	# Recently updated holidays from accessible calendars
	recent_holidays = []
	if calendars:
		cal_names = [c.name for c in calendars[:20]]
		recent_holidays = frappe.get_all(
			"Holiday Management Calendar Holiday",
			filters={"parent": ["in", cal_names], "status": "Active"},
			fields=["parent", "holiday_name", "holiday_date", "holiday_type", "duration", "modified"],
			order_by="modified desc",
			limit_page_length=8,
		)

	return {
		"cards": {
			"total_calendars": total_calendars,
			"draft_calendars": draft_calendars,
			"approved_calendars": approved_calendars,
			"active_holidays": active_holidays,
			"total_assigned_employees": total_assigned_employees,
			"failed_notifications": failed_notifications,
		},
		"pending_drafts": pending_drafts,
		"recent_calendars": recent_calendars,
		"recent_holidays": recent_holidays,
		"recent_activity": recent_activity,
	}


def get_hr_overview(
	company: str | None = None,
	branch: str | None = None,
	from_date: str | None = None,
	to_date: str | None = None,
	page: int = 1,
	page_size: int = 50,
	require_export: bool = False,
) -> dict:
	"""
	HR Overview report: displays each holiday separately with its assigned employee count.
	Strictly enforces Company/Branch User Permissions on the backend.
	"""
	require_hm_permission("export_excel" if require_export else "view_reports")

	conditions = ["ar.status = 'Active'"]
	params: dict = {}
	_apply_scope_conditions(conditions, params, "ar", company=company, branch=branch)

	if from_date:
		conditions.append("ar.holiday_date >= %(from_date)s")
		params["from_date"] = str(getdate(from_date))
	if to_date:
		conditions.append("ar.holiday_date <= %(to_date)s")
		params["to_date"] = str(getdate(to_date))

	where_sql = " AND ".join(conditions)

	count_row = frappe.db.sql(
		f"""
		SELECT COUNT(*) AS total_groups
		FROM (
			SELECT 1
			FROM `tabHoliday Assignment Record` ar
			WHERE {where_sql}
			GROUP BY ar.calendar, ar.holiday_row_uid, ar.holiday_name, ar.holiday_date,
			         ar.holiday_type, ar.duration, ar.company, ar.branch
		) t
		""",
		params,
		as_dict=True,
	)
	total = int(count_row[0].total_groups) if count_row else 0

	offset = max(0, (int(page) - 1) * int(page_size))
	limit_sql = "" if require_export else f"LIMIT {int(page_size)} OFFSET {offset}"

	rows = frappe.db.sql(
		f"""
		SELECT
			ar.calendar,
			ar.holiday_row_uid,
			ar.holiday_name,
			ar.holiday_date,
			ar.holiday_type,
			ar.duration,
			ar.company,
			ar.branch,
			COUNT(DISTINCT ar.employee) AS employee_count
		FROM `tabHoliday Assignment Record` ar
		WHERE {where_sql}
		GROUP BY ar.calendar, ar.holiday_row_uid, ar.holiday_name, ar.holiday_date,
		         ar.holiday_type, ar.duration, ar.company, ar.branch
		ORDER BY ar.holiday_date ASC, ar.holiday_name ASC, ar.company ASC, ar.branch ASC
		{limit_sql}
		""",
		params,
		as_dict=True,
	)

	return {
		"rows": rows,
		"total": total,
		"page": int(page),
		"page_size": int(page_size),
	}


def get_holiday_employees(
	calendar: str,
	holiday_row_uid: str,
	company: str | None = None,
	branch: str | None = None,
	search: str | None = None,
	page: int = 1,
	page_size: int = 50,
) -> dict:
	"""Paginated employee drill-down for a specific holiday row in HR Overview."""
	require_hm_permission("view_reports")

	conditions = [
		"ar.status = 'Active'",
		"ar.calendar = %(calendar)s",
		"ar.holiday_row_uid = %(row_uid)s",
	]
	params: dict = {"calendar": calendar, "row_uid": holiday_row_uid}
	_apply_scope_conditions(conditions, params, "ar", company=company, branch=branch)

	if search:
		conditions.append("(ar.employee LIKE %(search)s OR ar.employee_name LIKE %(search)s)")
		params["search"] = f"%{search.strip()}%"

	where_sql = " AND ".join(conditions)

	total_row = frappe.db.sql(
		f"SELECT COUNT(DISTINCT ar.employee) AS cnt FROM `tabHoliday Assignment Record` ar WHERE {where_sql}",
		params,
		as_dict=True,
	)
	total = int(total_row[0].cnt) if total_row else 0

	offset = max(0, (int(page) - 1) * int(page_size))
	rows = frappe.db.sql(
		f"""
		SELECT
			ar.employee,
			ar.employee_name,
			ar.department,
			ar.branch,
			emp.status AS employee_status
		FROM `tabHoliday Assignment Record` ar
		LEFT JOIN `tabEmployee` emp ON emp.name = ar.employee
		WHERE {where_sql}
		GROUP BY ar.employee, ar.employee_name, ar.department, ar.branch, emp.status
		ORDER BY ar.employee_name ASC
		LIMIT {int(page_size)} OFFSET {offset}
		""",
		params,
		as_dict=True,
	)

	return {
		"rows": rows,
		"total": total,
		"page": int(page),
		"page_size": int(page_size),
	}
