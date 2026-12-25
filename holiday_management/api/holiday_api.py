# Copyright (c) 2026, Holiday Management Team and contributors
# For license information, please see license.txt

from __future__ import annotations

import base64
import json

import frappe
from frappe import _
from frappe.utils import cint

from holiday_management.services import (
	assignment_engine,
	excel_service,
	notification_service,
	reports_service,
	rule_engine,
)
from holiday_management.services.permissions import (
	assert_company_branch_access,
	get_hm_permissions_for_user,
	get_user_scope,
	is_admin,
	require_hm_permission,
)


@frappe.whitelist()
def get_bootstrap_data() -> dict:
	"""Return current user's permissions, scoped masters, Holiday Types, and email status."""
	perms = get_hm_permissions_for_user()
	scope = get_user_scope()

	comp_filters = {"name": ["in", scope["companies"]]} if scope["companies"] is not None else {}
	br_filters = {"name": ["in", scope["branches"]]} if scope["branches"] is not None else {}

	companies = frappe.get_all("Company", filters=comp_filters, pluck="name", order_by="name asc")
	branches = frappe.get_all("Branch", filters=br_filters, pluck="name", order_by="name asc")
	dept_filters = {"company": ["in", companies]} if scope["companies"] is not None and companies else {}
	departments = frappe.get_all(
		"Department",
		filters=dept_filters,
		fields=["name", "company"],
		order_by="name asc",
	)
	holiday_types = frappe.get_all(
		"Holiday Type",
		filters={"is_active": 1},
		fields=["name", "holiday_type_name", "color"],
		order_by="holiday_type_name asc",
	)
	email_ok, email_info = notification_service.is_email_configured()
	settings = frappe.get_single("Holiday Management Settings")

	branch_company_map = {}
	branch_departments_map = {}
	if frappe.db.has_column("Branch", "custom_company") and branches:
		for row in frappe.get_all(
			"Branch",
			filters={"name": ["in", branches]},
			fields=["name", "custom_company"],
		):
			if row.custom_company:
				branch_company_map[row.name] = row.custom_company

	if frappe.db.exists("DocType", "Branch Department Mapping") and branches:
		for row in frappe.get_all(
			"Branch Department Mapping",
			filters={"parent": ["in", branches], "parenttype": "Branch"},
			fields=["parent", "department"],
			order_by="idx asc",
		):
			branch_departments_map.setdefault(row.parent, []).append(row.department)

	return {
		"permissions": perms,
		"is_admin": is_admin(),
		"companies": companies,
		"branches": branches,
		"branch_company_map": branch_company_map,
		"branch_departments_map": branch_departments_map,
		"departments": departments,
		"holiday_types": holiday_types,
		"holiday_lists": frappe.get_all("Holiday List", fields=["name", "from_date", "to_date"], order_by="name asc"),
		"shift_type_warnings": rule_engine.get_shift_type_override_warnings(),
		"email_configured": email_ok,
		"email_status_message": email_info,
		"precedence_configured": bool(settings.precedence_configured and settings.precedence_order),
		"notification_defaults": {
			"notify_employees": bool(settings.default_notify_employees),
			"notify_hr": bool(settings.default_notify_hr),
			"send_in_app": bool(settings.default_send_in_app),
			"send_email": bool(settings.default_send_email),
		},
	}


@frappe.whitelist()
def get_dashboard() -> dict:
	return reports_service.get_dashboard_summary()


@frappe.whitelist()
def list_calendars(
	status: str | None = None,
	year: int | None = None,
	search: str | None = None,
) -> list[dict]:
	filters: dict = {}
	if status:
		filters["status"] = status
	if year:
		filters["calendar_year"] = cint(year)
	or_filters = None
	if search:
		or_filters = {"calendar_name": ["like", f"%{search.strip()}%"]}

	rows = frappe.get_list(
		"Holiday Management Calendar",
		filters=filters,
		or_filters=or_filters,
		fields=[
			"name",
			"calendar_name",
			"calendar_year",
			"status",
			"total_holidays",
			"active_holidays",
			"assigned_employee_count",
			"source_calendar",
			"source_holiday_list",
			"approved_by",
			"approved_on",
			"modified",
		],
		order_by="calendar_year desc, modified desc",
		limit_page_length=200,
	)

	for r in rows:
		r["companies"] = frappe.get_all(
			"Holiday Management Calendar Company",
			filters={"parent": r.name},
			pluck="company",
		)
		r["branches"] = frappe.get_all(
			"Holiday Management Calendar Branch",
			filters={"parent": r.name},
			pluck="branch",
		)
		assigned_hls = frappe.db.sql(
			"""
			SELECT erpnext_holiday_list, COUNT(*) AS cnt
			FROM `tabHoliday Assignment Record`
			WHERE calendar = %s
			  AND status = 'Active'
			  AND IFNULL(erpnext_holiday_list, '') != ''
			GROUP BY erpnext_holiday_list
			ORDER BY cnt DESC
			LIMIT 1
			""",
			(r.name,),
			as_dict=True,
		)
		r["assigned_holiday_list"] = assigned_hls[0]["erpnext_holiday_list"] if assigned_hls else None
	return rows


@frappe.whitelist()
def get_calendar_detail(calendar_name: str) -> dict:
	doc = frappe.get_doc("Holiday Management Calendar", calendar_name)
	doc.check_permission("read")
	active_previews = frappe.get_all(
		"Holiday Assignment Preview",
		filters={"calendar": doc.name, "preview_status": ["in", ["Active", "Applied"]]},
		order_by="creation desc",
		limit=1,
		pluck="name",
	)
	data = doc.as_dict()
	data["latest_preview"] = active_previews[0] if active_previews else None
	return data


@frappe.whitelist()
def save_draft_calendar(payload: str | dict) -> dict:
	"""Create or update a Draft calendar from the 5-step guided wizard."""
	data = json.loads(payload) if isinstance(payload, str) else payload
	name = data.get("name")
	is_new = not name

	require_hm_permission("create" if is_new else "edit")

	companies = [c for c in (data.get("companies") or []) if c]
	branches = [b if isinstance(b, str) else b.get("branch") for b in (data.get("branches") or []) if b]
	assert_company_branch_access(companies, branches)

	if is_new:
		doc = frappe.new_doc("Holiday Management Calendar")
		doc.status = "Draft"
	else:
		doc = frappe.get_doc("Holiday Management Calendar", name)
		doc.check_permission("write")

	doc.calendar_name = data.get("calendar_name")
	doc.calendar_year = cint(data.get("calendar_year"))
	doc.description = data.get("description") or ""
	if "source_holiday_list" in data:
		src_hl = (data.get("source_holiday_list") or "").strip() or None
		if src_hl and not frappe.db.exists("Holiday List", src_hl):
			src_hl = None
		doc.source_holiday_list = src_hl

	doc.set("companies", [{"company": c} for c in companies])
	doc.set(
		"branches",
		[
			{"branch": b, "company": None} if isinstance(b, str) else {"branch": b.get("branch"), "company": b.get("company")}
			for b in (data.get("branches") or [])
			if (b if isinstance(b, str) else b.get("branch"))
		],
	)
	doc.set(
		"departments",
		[
			{"department": d} if isinstance(d, str) else {"department": d.get("department"), "company": d.get("company")}
			for d in (data.get("departments") or [])
			if (d if isinstance(d, str) else d.get("department"))
		],
	)

	if "holidays" in data:
		doc.set("holidays", [])
		for h in data.get("holidays") or []:
			doc.append(
				"holidays",
				{
					"holiday_name": h.get("holiday_name"),
					"holiday_date": h.get("holiday_date"),
					"description": h.get("description") or "",
					"holiday_type": h.get("holiday_type"),
					"duration": h.get("duration") or "Full-day",
					"status": h.get("status") or "Active",
					"company": h.get("company") or None,
					"branch": h.get("branch") or None,
					"department": h.get("department") or None,
					"row_uid": h.get("row_uid") or None,
				},
			)

	if is_new:
		doc.insert()
	else:
		doc.save()

	return {"name": doc.name, "status": doc.status, "total_holidays": doc.total_holidays}


@frappe.whitelist()
def copy_calendar(source_calendar: str, target_year: int, new_name: str | None = None) -> dict:
	name = assignment_engine.copy_calendar_to_year(source_calendar, cint(target_year), new_name)
	return {"name": name, "status": "Draft"}


@frappe.whitelist()
def generate_preview(calendar_name: str) -> dict:
	preview_name = assignment_engine.generate_preview(calendar_name)
	return get_preview(preview_name)


@frappe.whitelist()
def get_preview(
	preview_name: str,
	search: str | None = None,
	department: str | None = None,
	branch: str | None = None,
	status: str | None = None,
) -> dict:
	require_hm_permission("preview")
	preview = frappe.get_doc("Holiday Assignment Preview", preview_name)
	preview.check_permission("read")

	rows = [r.as_dict() for r in preview.employees]
	if search:
		q = search.strip().lower()
		rows = [
			r for r in rows if q in (r.get("employee") or "").lower() or q in (r.get("employee_name") or "").lower()
		]
	if department:
		rows = [r for r in rows if r.get("department") == department]
	if branch:
		rows = [r for r in rows if r.get("branch") == branch]
	if status == "included":
		rows = [r for r in rows if r.get("included")]
	elif status == "excluded":
		rows = [r for r in rows if not r.get("included")]
	elif status == "manual_skipped":
		rows = [r for r in rows if r.get("selection_source") == "Manual Assignment Skipped"]

	return {
		"name": preview.name,
		"calendar": preview.calendar,
		"preview_status": preview.preview_status,
		"total_matched": preview.total_matched,
		"total_included": preview.total_included,
		"total_excluded": preview.total_excluded,
		"manual_assignment_skipped": preview.manual_assignment_skipped,
		"has_conflicts": bool(preview.has_conflicts),
		"conflict_summary": preview.conflict_summary or "",
		"employees": rows,
	}


@frappe.whitelist()
def modify_preview_employee(preview_name: str, employee: str, action: str, reason: str) -> dict:
	return assignment_engine.update_preview_employee(preview_name, employee, action, reason)


@frappe.whitelist()
def search_employees_for_exception(query: str = "", company: str | None = None) -> list[dict]:
	require_hm_permission("modify_preview")
	scope = get_user_scope()
	filters: dict = {"status": "Active"}
	if company:
		assert_company_branch_access([company], [])
		filters["company"] = company
	elif scope["companies"] is not None:
		filters["company"] = ["in", scope["companies"]]
	if scope["branches"] is not None:
		filters["branch"] = ["in", scope["branches"]]

	or_filters = None
	if query:
		or_filters = {
			"name": ["like", f"%{query.strip()}%"],
			"employee_name": ["like", f"%{query.strip()}%"],
		}
	return frappe.get_all(
		"Employee",
		filters=filters,
		or_filters=or_filters,
		fields=["name", "employee_name", "company", "branch", "department", "status"],
		limit_page_length=25,
	)


@frappe.whitelist()
def approve_and_assign(
	calendar_name: str,
	preview_name: str | None = None,
	notify_employees: int = 0,
	notify_hr: int = 0,
	send_in_app: int = 1,
	send_email: int = 0,
) -> dict:
	return assignment_engine.approve_and_assign_calendar(
		calendar_name=calendar_name,
		preview_name=preview_name,
		notify_employees=bool(cint(notify_employees)),
		notify_hr=bool(cint(notify_hr)),
		send_in_app=bool(cint(send_in_app)),
		send_email=bool(cint(send_email)),
	)


@frappe.whitelist()
def edit_approved_holiday(
	calendar_name: str,
	row_uid: str,
	updates: str | dict,
	notify_employees: int = 0,
	notify_hr: int = 0,
	send_in_app: int = 1,
	send_email: int = 0,
) -> dict:
	parsed = json.loads(updates) if isinstance(updates, str) else updates
	return assignment_engine.modify_approved_holiday(
		calendar_name=calendar_name,
		row_uid=row_uid,
		updates=parsed,
		notify_employees=bool(cint(notify_employees)),
		notify_hr=bool(cint(notify_hr)),
		send_in_app=bool(cint(send_in_app)),
		send_email=bool(cint(send_email)),
	)


@frappe.whitelist()
def delete_approved_holiday(
	calendar_name: str,
	row_uid: str,
	notify_employees: int = 0,
	notify_hr: int = 0,
	send_in_app: int = 1,
	send_email: int = 0,
) -> dict:
	return assignment_engine.delete_approved_holiday(
		calendar_name=calendar_name,
		row_uid=row_uid,
		notify_employees=bool(cint(notify_employees)),
		notify_hr=bool(cint(notify_hr)),
		send_in_app=bool(cint(send_in_app)),
		send_email=bool(cint(send_email)),
	)


@frappe.whitelist()
def download_import_template() -> None:
	require_hm_permission("import_excel")
	content = excel_service.generate_template_bytes()
	frappe.response["filename"] = "Holiday_Import_Template.xlsx"
	frappe.response["filecontent"] = content
	frappe.response["type"] = "binary"


@frappe.whitelist()
def validate_excel_file(file_name: str, content_base64: str, target_year: int) -> dict:
	file_bytes = base64.b64decode(content_base64)
	return excel_service.validate_excel_upload(file_bytes, file_name, cint(target_year))


@frappe.whitelist()
def confirm_import(
	import_batch_id: str,
	calendar_name: str,
	target_year: int,
	description: str = "",
) -> dict:
	return excel_service.confirm_excel_import(
		import_batch_id=import_batch_id,
		calendar_name=calendar_name,
		target_year=cint(target_year),
		description=description,
	)


@frappe.whitelist()
def download_import_errors(import_batch_id: str) -> None:
	require_hm_permission("import_excel")
	log = frappe.get_doc("Holiday Import Log", import_batch_id)
	log.check_permission("read")
	errors = json.loads(log.error_report_json or "[]")
	content = excel_service.generate_error_report_bytes(errors)
	frappe.response["filename"] = f"Validation_Errors_{import_batch_id}.xlsx"
	frappe.response["filecontent"] = content
	frappe.response["type"] = "binary"


@frappe.whitelist()
def get_hr_overview_report(
	company: str | None = None,
	branch: str | None = None,
	from_date: str | None = None,
	to_date: str | None = None,
	page: int = 1,
	page_size: int = 50,
) -> dict:
	return reports_service.get_hr_overview(
		company=company,
		branch=branch,
		from_date=from_date,
		to_date=to_date,
		page=cint(page) or 1,
		page_size=cint(page_size) or 50,
	)


@frappe.whitelist()
def get_holiday_employee_drilldown(
	calendar: str,
	holiday_row_uid: str,
	company: str | None = None,
	branch: str | None = None,
	search: str | None = None,
	page: int = 1,
	page_size: int = 50,
) -> dict:
	return reports_service.get_holiday_employees(
		calendar=calendar,
		holiday_row_uid=holiday_row_uid,
		company=company,
		branch=branch,
		search=search,
		page=cint(page) or 1,
		page_size=cint(page_size) or 50,
	)


@frappe.whitelist()
def export_hr_overview_excel(
	company: str | None = None,
	branch: str | None = None,
	from_date: str | None = None,
	to_date: str | None = None,
) -> None:
	data = reports_service.get_hr_overview(
		company=company,
		branch=branch,
		from_date=from_date,
		to_date=to_date,
		require_export=True,
	)
	content = excel_service.export_hr_overview_bytes(data["rows"])
	frappe.response["filename"] = "Holiday_Overview_Report.xlsx"
	frappe.response["filecontent"] = content
	frappe.response["type"] = "binary"


@frappe.whitelist()
def get_change_history(
	calendar: str | None = None,
	action: str | None = None,
	page: int = 1,
	page_size: int = 50,
) -> dict:
	require_hm_permission("view_history")
	filters: dict = {}
	if calendar:
		filters["calendar"] = calendar
	if action:
		filters["action"] = action

	start = max(0, (cint(page) - 1) * (cint(page_size) or 50))
	rows = frappe.get_list(
		"Holiday Change History",
		filters=filters,
		fields=[
			"name",
			"action",
			"calendar",
			"holiday_name",
			"holiday_date",
			"employee",
			"previous_value",
			"new_value",
			"reason",
			"user",
			"timestamp",
			"company",
			"branch",
		],
		order_by="timestamp desc",
		limit_start=start,
		limit_page_length=cint(page_size) or 50,
	)
	total = len(frappe.get_list("Holiday Change History", filters=filters, pluck="name"))
	return {"rows": rows, "total": total}


@frappe.whitelist()
def get_notification_history(
	status: str | None = None,
	channel: str | None = None,
	calendar: str | None = None,
	page: int = 1,
	page_size: int = 50,
) -> dict:
	require_hm_permission("view_notification_history")
	filters: dict = {}
	if status:
		filters["status"] = status
	if channel:
		filters["channel"] = channel
	if calendar:
		filters["calendar"] = calendar

	start = max(0, (cint(page) - 1) * (cint(page_size) or 50))
	rows = frappe.get_list(
		"Holiday Notification Log",
		filters=filters,
		fields=[
			"name",
			"notification_type",
			"channel",
			"status",
			"retry_count",
			"recipient_type",
			"recipient_user",
			"recipient_email",
			"employee",
			"calendar",
			"holiday_name",
			"holiday_date",
			"subject",
			"error_details",
			"sent_on",
			"creation",
		],
		order_by="creation desc",
		limit_start=start,
		limit_page_length=cint(page_size) or 50,
	)
	total = len(frappe.get_list("Holiday Notification Log", filters=filters, pluck="name"))
	return {"rows": rows, "total": total}


@frappe.whitelist()
def retry_notifications(log_names: str | list | None = None, calendar: str | None = None) -> dict:
	parsed = json.loads(log_names) if isinstance(log_names, str) and log_names else log_names
	return notification_service.retry_failed_notifications(
		log_names=parsed if isinstance(parsed, list) else None,
		calendar=calendar,
	)


@frappe.whitelist()
def get_settings_data() -> dict:
	if not is_admin():
		frappe.throw(_("Only System Administrators can access Holiday Management Settings."), frappe.PermissionError)
	settings = frappe.get_single("Holiday Management Settings")
	holiday_types = frappe.get_all(
		"Holiday Type",
		fields=["name", "holiday_type_name", "description", "color", "is_active"],
		order_by="holiday_type_name asc",
	)
	email_ok, email_info = notification_service.is_email_configured()
	roles = frappe.get_all("Role", filters={"disabled": 0}, pluck="name", order_by="name asc")
	return {
		"settings": settings.as_dict(),
		"holiday_types": holiday_types,
		"email_configured": email_ok,
		"email_status_message": email_info,
		"roles": roles,
	}


@frappe.whitelist()
def save_settings_data(payload: str | dict) -> dict:
	if not is_admin():
		frappe.throw(_("Only System Administrators can update Holiday Management Settings."), frappe.PermissionError)
	data = json.loads(payload) if isinstance(payload, str) else payload
	settings = frappe.get_single("Holiday Management Settings")

	for f in (
		"precedence_configured",
		"precedence_order",
		"first_priority",
		"second_priority",
		"third_priority",
		"default_notify_employees",
		"default_notify_hr",
		"default_send_in_app",
		"default_send_email",
		"large_import_threshold",
	):
		if f in data:
			settings.set(f, data[f])

	if "role_permissions" in data:
		settings.set("role_permissions", [])
		for r in data["role_permissions"]:
			if not r.get("role"):
				continue
			settings.append("role_permissions", r)

	settings.save()
	return {"status": "saved"}


@frappe.whitelist()
def save_holiday_type(payload: str | dict) -> dict:
	if not is_admin():
		frappe.throw(_("Only System Administrators can configure Holiday Types."), frappe.PermissionError)
	data = json.loads(payload) if isinstance(payload, str) else payload
	name = data.get("name")
	if name and frappe.db.exists("Holiday Type", name):
		doc = frappe.get_doc("Holiday Type", name)
		doc.description = data.get("description") or ""
		doc.color = data.get("color") or "#1d4ed8"
		doc.is_active = cint(data.get("is_active", 1))
		doc.save()
	else:
		doc = frappe.new_doc("Holiday Type")
		doc.holiday_type_name = data.get("holiday_type_name")
		doc.description = data.get("description") or ""
		doc.color = data.get("color") or "#1d4ed8"
		doc.is_active = cint(data.get("is_active", 1))
		doc.insert()
	return {"name": doc.name}


# --- PDF 1: Holiday Calendar Rule & Standard Holiday List Assignment APIs ---


@frappe.whitelist()
def list_calendar_rules(company: str | None = None, active_only: int = 0) -> list[dict]:
	filters: dict = {}
	if company:
		filters["company"] = company
	if cint(active_only):
		filters["active"] = 1
	rows = frappe.get_list(
		"Holiday Calendar Rule",
		filters=filters,
		fields=[
			"name",
			"rule_name",
			"company",
			"branch",
			"department",
			"holiday_list",
			"effective_from",
			"effective_to",
			"active",
			"notes",
		],
		order_by="company asc, branch asc, department asc, effective_from desc",
		limit_page_length=500,
	)
	for r in rows:
		rank, label = rule_engine._rule_specificity(r)
		r["specificity_rank"] = rank
		r["specificity_label"] = label
	return rows


@frappe.whitelist()
def save_calendar_rule(payload: str | dict) -> dict:
	data = json.loads(payload) if isinstance(payload, str) else payload
	name = data.get("name")
	is_new = not name or not frappe.db.exists("Holiday Calendar Rule", name)
	require_hm_permission("create" if is_new else "edit")

	comp = data.get("company")
	br = data.get("branch")
	assert_company_branch_access([comp] if comp else [], [br] if br else [])

	if is_new:
		doc = frappe.new_doc("Holiday Calendar Rule")
	else:
		doc = frappe.get_doc("Holiday Calendar Rule", name)
		doc.check_permission("write")

	for f in (
		"rule_name",
		"company",
		"branch",
		"department",
		"holiday_list",
		"effective_from",
		"effective_to",
		"active",
		"notes",
	):
		if f in data:
			doc.set(f, data[f] or (0 if f == "active" else None))

	if is_new:
		doc.insert()
	else:
		doc.save()
	return {"name": doc.name}


@frappe.whitelist()
def delete_calendar_rule(rule_name: str) -> dict:
	require_hm_permission("delete")
	doc = frappe.get_doc("Holiday Calendar Rule", rule_name)
	doc.check_permission("delete")
	doc.delete()
	return {"deleted": rule_name}


@frappe.whitelist()
def preview_rule_sync(
	company: str | None = None,
	branch: str | None = None,
	department: str | None = None,
	as_on: str | None = None,
) -> dict:
	return rule_engine.preview_rule_sync(
		company=company or None,
		branch=branch or None,
		department=department or None,
		as_on=as_on or None,
	)


@frappe.whitelist()
def run_rule_sync(
	company: str | None = None,
	branch: str | None = None,
	department: str | None = None,
	as_on: str | None = None,
) -> dict:
	return rule_engine.execute_rule_sync(
		company=company or None,
		branch=branch or None,
		department=department or None,
		as_on=as_on or None,
	)


@frappe.whitelist()
def download_rule_sync_exceptions(
	company: str | None = None,
	branch: str | None = None,
	department: str | None = None,
	as_on: str | None = None,
) -> None:
	require_hm_permission("export_excel")
	data = rule_engine.preview_rule_sync(
		company=company or None,
		branch=branch or None,
		department=department or None,
		as_on=as_on or None,
	)
	exceptions = [r for r in data["rows"] if r["action"] not in ("Assign", "New Effective Assignment", "Unchanged")]
	content = rule_engine.generate_rule_sync_error_report_bytes(exceptions)
	frappe.response["filename"] = "Holiday_Rule_Sync_Exceptions.xlsx"
	frappe.response["filecontent"] = content
	frappe.response["type"] = "binary"


@frappe.whitelist()
def get_employee_assignment_overview(employee: str) -> dict:
	return rule_engine.get_employee_assignment_overview(employee)


@frappe.whitelist()
def get_shift_type_warnings() -> list[dict]:
	return rule_engine.get_shift_type_override_warnings()


@frappe.whitelist()
def get_holiday_list_impact(holiday_list: str) -> dict:
	from holiday_management.services.lifecycle_sync import get_holiday_list_impact as _impact

	return _impact(holiday_list)


def _get_mapped_branch_names(company: str | None = None, allowed_branches: list[str] | None = None) -> list[str]:
	filters: dict = {}
	if allowed_branches is not None:
		filters["name"] = ["in", allowed_branches]
	if company and frappe.db.has_column("Branch", "custom_company"):
		filters["custom_company"] = company
	return frappe.get_all("Branch", filters=filters, pluck="name", order_by="name asc")


def _get_mapped_departments(company: str | None = None, branch: str | None = None) -> list[str]:
	# If branch is specified and has explicit Branch Department Mappings, restrict strictly to those!
	if branch and frappe.db.exists("DocType", "Branch Department Mapping"):
		mapped = frappe.get_all(
			"Branch Department Mapping",
			filters={"parent": branch, "parenttype": "Branch"},
			pluck="department",
			order_by="department asc",
		)
		if mapped:
			if company:
				return frappe.get_all(
					"Department",
					filters={"name": ["in", mapped], "company": company, "is_group": 0},
					pluck="name",
					order_by="name asc",
				)
			return mapped

	dept_filters: dict = {"is_group": 0}
	if company:
		dept_filters["company"] = company
	return frappe.get_all("Department", filters=dept_filters, pluck="name", order_by="name asc")


@frappe.whitelist()
def get_org_suggestions(company: str | None = None, branch: str | None = None) -> dict:
	"""Return permission-scoped Branches for Company, and Departments for Company + Branch."""
	scope = get_user_scope()
	if company:
		assert_company_branch_access([company], [])
	if branch:
		assert_company_branch_access([], [branch])
	branches = _get_mapped_branch_names(company=company or None, allowed_branches=scope["branches"])
	departments = _get_mapped_departments(company=company or None, branch=branch or None)
	return {"branches": branches, "departments": departments}


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def branch_link_query(doctype, txt, searchfield, start, page_len, filters):
	filters = filters or {}
	company = filters.get("company")
	scope = get_user_scope()
	allowed = _get_mapped_branch_names(company=company or None, allowed_branches=scope["branches"])
	q = (txt or "").strip().lower()
	matched = [[b] for b in allowed if q in b.lower()]
	return matched[int(start) : int(start) + int(page_len)]


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def department_link_query(doctype, txt, searchfield, start, page_len, filters):
	filters = filters or {}
	company = filters.get("company")
	branch = filters.get("branch")
	allowed = _get_mapped_departments(company=company or None, branch=branch or None)
	q = (txt or "").strip().lower()
	matched = [[d] for d in allowed if q in d.lower()]
	return matched[int(start) : int(start) + int(page_len)]


@frappe.whitelist()
def get_available_holiday_lists(companies: str | list | None = None, target_year: int | None = None) -> list[dict]:
	"""
	Return standard (non-HM-managed) ERPNext Holiday Lists sorted with company-linked
	and target-year matching lists first, along with non-weekly holiday counts.
	"""
	parsed_companies = (
		json.loads(companies) if isinstance(companies, str) and companies else (companies or [])
	)
	if isinstance(parsed_companies, str):
		parsed_companies = [parsed_companies]

	linked_lists: set[str] = set()
	if parsed_companies:
		for comp in parsed_companies:
			def_hl = frappe.db.get_value("Company", comp, "default_holiday_list")
			if def_hl:
				linked_lists.add(def_hl)
		if frappe.db.exists("DocType", "Holiday Calendar Rule"):
			for hl in frappe.get_all(
				"Holiday Calendar Rule",
				filters={"company": ["in", parsed_companies], "active": 1},
				pluck="holiday_list",
			):
				if hl:
					linked_lists.add(hl)

	lists = frappe.get_all(
		"Holiday List",
		fields=["name", "holiday_list_name", "from_date", "to_date", "total_holidays", "custom_hm_managed"]
		if frappe.db.has_column("Holiday List", "custom_hm_managed")
		else ["name", "holiday_list_name", "from_date", "to_date", "total_holidays"],
		order_by="from_date desc, name asc",
	)

	target_y = cint(target_year) if target_year else None
	result = []
	for hl in lists:
		non_weekly_count = frappe.db.count("Holiday", {"parent": hl.name, "weekly_off": 0})
		total_rows = frappe.db.count("Holiday", {"parent": hl.name})
		is_linked = hl.name in linked_lists
		is_managed = bool(hl.get("custom_hm_managed"))
		year_match = bool(
			target_y
			and hl.from_date
			and hl.to_date
			and hl.from_date.year <= target_y <= hl.to_date.year
		)
		result.append(
			{
				"name": hl.name,
				"from_date": str(hl.from_date) if hl.from_date else "",
				"to_date": str(hl.to_date) if hl.to_date else "",
				"holiday_count": non_weekly_count,
				"total_count": total_rows,
				"linked_to_company": is_linked,
				"year_match": year_match,
				"is_managed": is_managed,
			}
		)

	result.sort(key=lambda x: (x["is_managed"], not x["linked_to_company"], not x["year_match"], x["name"]))
	return result


@frappe.whitelist()
def get_holidays_from_holiday_list(
	holiday_list: str,
	target_year: int | None = None,
	default_holiday_type: str = "Public Holiday",
	include_weekly_offs: int = 0,
	shift_to_target_year: int = 1,
) -> list[dict]:
	"""Load holiday rows from a standard ERPNext Holiday List into Calendar Step 3."""
	if not holiday_list or not frappe.db.exists("Holiday List", holiday_list):
		frappe.throw(_("Holiday List {0} not found.").format(holiday_list))

	filters: dict = {"parent": holiday_list}
	if not cint(include_weekly_offs):
		filters["weekly_off"] = 0

	rows = frappe.get_all(
		"Holiday",
		filters=filters,
		fields=["holiday_date", "description", "weekly_off", "is_half_day"],
		order_by="holiday_date asc",
	)

	target_y = cint(target_year) if target_year else None
	shift = bool(cint(shift_to_target_year) and target_y)

	# Ensure default_holiday_type exists, otherwise fall back to first active type
	if not frappe.db.exists("Holiday Type", default_holiday_type):
		default_holiday_type = frappe.db.get_value("Holiday Type", {"is_active": 1}, "name") or "Public Holiday"

	output = []
	for r in rows:
		raw_desc = frappe.utils.strip_html_tags(r.description or "").strip() or "Holiday"
		hdate = (
			assignment_engine._shift_date_to_year(r.holiday_date, target_y)
			if shift
			else str(r.holiday_date)
		)
		output.append(
			{
				"holiday_name": raw_desc[:140],
				"holiday_date": hdate,
				"description": raw_desc if not r.weekly_off else "Weekly Off",
				"holiday_type": default_holiday_type,
				"duration": "Half-day" if r.is_half_day else "Full-day",
				"status": "Active",
			}
		)
	return output


@frappe.whitelist()
def create_standard_holiday_list(
	holiday_list_name: str,
	from_date: str,
	to_date: str,
	weekly_off: str | None = None,
	color: str | None = None,
) -> dict:
	"""Create a standard ERPNext Holiday List directly from the in-page modal on Step 3."""
	require_hm_permission("create")
	name = (holiday_list_name or "").strip()
	if not name:
		frappe.throw(_("Holiday List Name is required."))
	if frappe.db.exists("Holiday List", name):
		frappe.throw(_("A Holiday List named {0} already exists.").format(frappe.bold(name)))

	doc = frappe.new_doc("Holiday List")
	doc.holiday_list_name = name
	doc.from_date = from_date
	doc.to_date = to_date
	if color:
		doc.color = color
	if weekly_off:
		doc.weekly_off = weekly_off
		doc.get_weekly_off_dates()
	doc.insert()
	return {"name": doc.name, "total_holidays": doc.total_holidays}

