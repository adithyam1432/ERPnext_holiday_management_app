# Copyright (c) 2026, Holiday Management Team and contributors
# For license information, please see license.txt

from __future__ import annotations

import io
from datetime import date

import frappe
from frappe import _
from frappe.utils import formatdate, getdate, today
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from holiday_management.services.audit import log_change
from holiday_management.services.permissions import (
	assert_company_branch_access,
	get_user_scope,
	require_hm_permission,
)


def _rule_specificity(rule: dict) -> tuple[int, str]:
	has_branch = bool(rule.get("branch"))
	has_dept = bool(rule.get("department"))
	if has_branch and has_dept:
		return 3, "Company + Branch + Department"
	if has_branch:
		return 2, "Company + Branch"
	if has_dept:
		return 2, "Company + Department"
	return 1, "Company only"


def resolve_rule_for_employee(emp: dict, as_on: str | date | None = None) -> dict:
	"""
	PDF 1 Exact Rule Matching Priority:
	1. Company + Branch + Department (Rank 3)
	2. Company + Branch OR Company + Department (Rank 2)
	3. Company only (Rank 1)

	If two active rules of equal specificity match the employee on `as_on`:
	STOP and return status='conflict' with a clear configuration error. Never choose arbitrarily.
	If no active rule matches:
	return status='missing_rule'.
	"""
	check_date = getdate(as_on or today())
	company = emp.get("company")
	branch = emp.get("branch") or ""
	department = emp.get("department") or ""

	if not company:
		return {
			"status": "missing_rule",
			"message": _("Employee has no Company set."),
		}

	rules = frappe.get_all(
		"Holiday Calendar Rule",
		filters={"company": company, "active": 1},
		fields=[
			"name",
			"rule_name",
			"company",
			"branch",
			"department",
			"holiday_list",
			"effective_from",
			"effective_to",
		],
	)

	matching = []
	for r in rules:
		eff_from = getdate(r.effective_from)
		eff_to = getdate(r.effective_to) if r.effective_to else None
		if check_date < eff_from:
			continue
		if eff_to and check_date > eff_to:
			continue

		if r.branch and r.branch != branch:
			continue
		if r.department and r.department != department:
			continue

		rank, label = _rule_specificity(r)
		matching.append((rank, label, r))

	if not matching:
		scope_desc = " / ".join(x for x in [company, branch, department] if x)
		return {
			"status": "missing_rule",
			"message": _("No active Holiday Calendar Rule matches ({0}) on {1}.").format(
				scope_desc, formatdate(check_date)
			),
		}

	max_rank = max(m[0] for m in matching)
	top = [m for m in matching if m[0] == max_rank]

	if len(top) > 1:
		detail = ", ".join(f"{m[2].rule_name} [{m[1]} → {m[2].holiday_list}]" for m in top)
		return {
			"status": "conflict",
			"message": _(
				"Configuration Error: multiple active rules of equal specificity match on {0}: {1}."
			).format(formatdate(check_date), detail),
			"conflicts": [m[2].name for m in top],
		}

	rank, label, winner = top[0]
	return {
		"status": "matched",
		"rule": winner.name,
		"rule_name": winner.rule_name,
		"holiday_list": winner.holiday_list,
		"effective_from": str(winner.effective_from),
		"effective_to": str(winner.effective_to) if winner.effective_to else None,
		"specificity_rank": rank,
		"specificity_label": label,
	}


def _compute_assignment_start_date(emp: dict, rule_res: dict, override_start: str | None = None) -> tuple[str | None, str | None]:
	"""
	Determine valid Holiday List Assignment `from_date` within Holiday List bounds,
	respecting Employee `date_of_joining` and any explicit effective date (e.g. transfer_date).
	"""
	hl_dates = frappe.db.get_value(
		"Holiday List",
		rule_res["holiday_list"],
		["from_date", "to_date"],
		as_dict=True,
	)
	if not hl_dates:
		return None, _("Holiday List {0} not found.").format(rule_res["holiday_list"])

	hl_start = getdate(hl_dates.from_date)
	hl_end = getdate(hl_dates.to_date)

	candidate = getdate(override_start) if override_start else max(hl_start, getdate(rule_res["effective_from"]))
	if emp.get("date_of_joining") and getdate(emp["date_of_joining"]) > candidate:
		candidate = getdate(emp["date_of_joining"])

	if candidate < hl_start:
		candidate = hl_start
	if candidate > hl_end:
		return None, _(
			"Effective start date {0} is after Holiday List {1} end date ({2})."
		).format(formatdate(candidate), rule_res["holiday_list"], formatdate(hl_end))

	return str(candidate), None


def _get_latest_employee_hla(employee: str, up_to_date: str | None = None) -> dict | None:
	filters: dict = {
		"applicable_for": "Employee",
		"assigned_to": employee,
		"docstatus": 1,
	}
	if up_to_date:
		filters["from_date"] = ["<=", up_to_date]

	rows = frappe.get_all(
		"Holiday List Assignment",
		filters=filters,
		fields=["name", "holiday_list", "from_date", "docstatus"],
		order_by="from_date desc, creation desc",
		limit_page_length=1,
	)
	return rows[0] if rows else None


def _evaluate_employee_sync(
	emp: dict,
	as_on: str | None = None,
	effective_override: str | None = None,
) -> dict:
	"""Pure dry-run evaluation for one employee (makes ZERO database changes)."""
	check_date = str(getdate(as_on or today()))
	res = resolve_rule_for_employee(emp, as_on=check_date)

	base = {
		"employee": emp["name"],
		"employee_name": emp.get("employee_name"),
		"company": emp.get("company"),
		"branch": emp.get("branch") or "",
		"department": emp.get("department") or "",
		"current_holiday_list": "",
		"current_from_date": "",
		"proposed_holiday_list": "",
		"matching_rule": "",
		"specificity_label": "",
		"effective_from": "",
		"action": "",
		"message": "",
	}

	latest = _get_latest_employee_hla(emp["name"], up_to_date=check_date)
	if latest:
		base["current_holiday_list"] = latest.holiday_list
		base["current_from_date"] = str(latest.from_date)

	if res["status"] == "missing_rule":
		base["action"] = "Missing Rule"
		base["message"] = res["message"]
		return base

	if res["status"] == "conflict":
		base["action"] = "Conflict Error"
		base["message"] = res["message"]
		return base

	base["proposed_holiday_list"] = res["holiday_list"]
	base["matching_rule"] = res["rule_name"]
	base["specificity_label"] = res["specificity_label"]

	start_date, date_err = _compute_assignment_start_date(emp, res, override_start=effective_override)
	if date_err:
		base["action"] = "Error"
		base["message"] = date_err
		return base

	# Idempotency check: if latest submitted assignment (on or before check_date) already matches
	if latest and latest.holiday_list == res["holiday_list"]:
		base["effective_from"] = str(latest.from_date)
		base["action"] = "Unchanged"
		base["message"] = _("Already assigned to {0}.").format(res["holiday_list"])
		return base

	# Secondary idempotency check: avoid creating an earlier duplicate for the exact same Holiday List
	# when a submitted assignment for it already exists with no conflicting assignment in between.
	any_latest = _get_latest_employee_hla(emp["name"], up_to_date=None)
	if any_latest and any_latest.holiday_list == res["holiday_list"]:
		base["effective_from"] = str(any_latest.from_date)
		base["current_holiday_list"] = any_latest.holiday_list
		base["current_from_date"] = str(any_latest.from_date)
		base["action"] = "Unchanged"
		base["message"] = _("Already assigned to {0} (from {1}).").format(
			res["holiday_list"], formatdate(any_latest.from_date)
		)
		return base

	# Never overwrite or cancel submitted historical/same-day assignments automatically!
	effective_existing = latest or any_latest
	if effective_existing:
		latest_start = getdate(effective_existing.from_date)
		proposed_start = getdate(start_date)
		if proposed_start <= latest_start:
			# On mid-period org change/transfer, prefer today's date if it is after latest_start
			today_d = getdate(today())
			hl_end = getdate(frappe.db.get_value("Holiday List", res["holiday_list"], "to_date"))
			if today_d > latest_start and today_d <= hl_end:
				start_date = str(today_d)
			else:
				base["current_holiday_list"] = effective_existing.holiday_list
				base["current_from_date"] = str(effective_existing.from_date)
				base["effective_from"] = str(proposed_start)
				base["action"] = "Same-Day Warning"
				base["message"] = _(
					"Existing submitted assignment ({0}, {1} from {2}) cannot be overwritten automatically. "
					"Please review Holiday List Assignment manually."
				).format(
					effective_existing.name,
					effective_existing.holiday_list,
					formatdate(effective_existing.from_date),
				)
				return base

		base["effective_from"] = start_date
		base["action"] = "New Effective Assignment"
		base["message"] = _("Creates new assignment from {0}; preserves {1}.").format(
			formatdate(start_date), effective_existing.name
		)
		return base

	base["effective_from"] = start_date
	base["action"] = "Assign"
	base["message"] = _("Assigns {0} starting {1}.").format(res["holiday_list"], formatdate(start_date))
	return base


def _get_scoped_active_employees(
	company: str | None = None,
	branch: str | None = None,
	department: str | None = None,
) -> list[dict]:
	scope = get_user_scope()
	filters: dict = {"status": "Active"}
	if company:
		assert_company_branch_access([company], [])
		filters["company"] = company
	elif scope["companies"] is not None:
		filters["company"] = ["in", scope["companies"]]

	if branch:
		assert_company_branch_access([], [branch])
		filters["branch"] = branch
	elif scope["branches"] is not None:
		filters["branch"] = ["in", scope["branches"]]

	if department:
		filters["department"] = department

	return frappe.get_all(
		"Employee",
		filters=filters,
		fields=["name", "employee_name", "company", "branch", "department", "status", "date_of_joining"],
		order_by="employee_name asc",
		limit_page_length=0,
	)


def preview_rule_sync(
	company: str | None = None,
	branch: str | None = None,
	department: str | None = None,
	as_on: str | None = None,
) -> dict:
	"""Dry-run preview showing every active employee, proposed Holiday List, skipped, missing, and conflicts."""
	require_hm_permission("preview")
	employees = _get_scoped_active_employees(company=company, branch=branch, department=department)
	rows = [_evaluate_employee_sync(emp, as_on=as_on, effective_override=as_on) for emp in employees]

	counts = {
		"total": len(rows),
		"assign": sum(1 for r in rows if r["action"] in ("Assign", "New Effective Assignment")),
		"unchanged": sum(1 for r in rows if r["action"] == "Unchanged"),
		"missing_rule": sum(1 for r in rows if r["action"] == "Missing Rule"),
		"conflict": sum(1 for r in rows if r["action"] == "Conflict Error"),
		"same_day_warning": sum(1 for r in rows if r["action"] == "Same-Day Warning"),
		"errors": sum(1 for r in rows if r["action"] == "Error"),
	}
	return {"rows": rows, "counts": counts, "as_on": str(getdate(as_on or today()))}


def sync_single_employee_by_rules(
	employee: str,
	effective_from: str | None = None,
	reason_action: str = "Rule Sync",
) -> dict:
	"""
	Idempotent single-employee assignment using standard Holiday List Assignment.
	NEVER edits, cancels, or deletes submitted historical assignments.
	"""
	emp = frappe.db.get_value(
		"Employee",
		employee,
		["name", "employee_name", "company", "branch", "department", "status", "date_of_joining"],
		as_dict=True,
	)
	if not emp or emp.status != "Active":
		return {"action": "Skipped", "message": "Employee inactive or not found."}

	ev = _evaluate_employee_sync(emp, as_on=effective_from or today(), effective_override=effective_from)
	if ev["action"] not in ("Assign", "New Effective Assignment"):
		if ev["action"] in ("Conflict Error", "Same-Day Warning", "Error"):
			log_change(
				action=f"{reason_action} - {ev['action']}",
				employee=emp.name,
				new_value=ev,
				company=emp.company,
				branch=emp.branch,
			)
		return ev

	savepoint = f"hm_rule_emp_{frappe.generate_hash(length=8)}"
	frappe.db.savepoint(savepoint)
	try:
		hla = frappe.new_doc("Holiday List Assignment")
		hla.applicable_for = "Employee"
		hla.assigned_to = emp.name
		hla.holiday_list = ev["proposed_holiday_list"]
		hla.from_date = ev["effective_from"]
		hla.custom_hm_managed = 1
		hla.insert(ignore_permissions=True)
		hla.submit()

		log_change(
			action=f"{reason_action} - Assignment Created",
			employee=emp.name,
			previous_value={
				"holiday_list": ev["current_holiday_list"],
				"from_date": ev["current_from_date"],
			}
			if ev["current_holiday_list"]
			else None,
			new_value={
				"holiday_list_assignment": hla.name,
				"holiday_list": ev["proposed_holiday_list"],
				"from_date": ev["effective_from"],
				"rule": ev["matching_rule"],
				"specificity": ev["specificity_label"],
			},
			company=emp.company,
			branch=emp.branch,
		)
		ev["holiday_list_assignment"] = hla.name
		ev["result"] = "Created"
		return ev
	except Exception as exc:
		frappe.db.rollback(save_point=savepoint)
		err_msg = str(exc)[:500]
		log_change(
			action=f"{reason_action} - Error",
			employee=emp.name,
			new_value={"error": err_msg, "proposed_holiday_list": ev["proposed_holiday_list"]},
			company=emp.company,
			branch=emp.branch,
		)
		ev["action"] = "Error"
		ev["message"] = err_msg
		return ev


def execute_rule_sync(
	company: str | None = None,
	branch: str | None = None,
	department: str | None = None,
	as_on: str | None = None,
) -> dict:
	"""
	Transaction-safe bulk sync creating standard Employee-level Holiday List Assignments.
	Uses background jobs when employee count exceeds Settings.large_import_threshold.
	"""
	require_hm_permission("approve")
	employees = _get_scoped_active_employees(company=company, branch=branch, department=department)
	threshold = int(frappe.db.get_single_value("Holiday Management Settings", "large_import_threshold") or 200)

	if len(employees) > threshold:
		frappe.enqueue(
			"holiday_management.services.rule_engine._run_bulk_sync_employees",
			queue="default",
			employees=[e["name"] for e in employees],
			as_on=as_on,
			user=frappe.session.user,
		)
		return {
			"status": "queued",
			"total": len(employees),
			"message": _("Bulk sync for {0} employees has been queued in the background.").format(len(employees)),
		}

	return _run_bulk_sync_employees([e["name"] for e in employees], as_on=as_on, user=frappe.session.user)


def _run_bulk_sync_employees(employees: list[str], as_on: str | None = None, user: str | None = None) -> dict:
	created = 0
	unchanged = 0
	exceptions: list[dict] = []

	for eid in employees:
		res = sync_single_employee_by_rules(
			eid,
			effective_from=as_on,
			reason_action="Bulk Rule Sync",
		)
		if res.get("result") == "Created":
			created += 1
		elif res.get("action") == "Unchanged":
			unchanged += 1
		else:
			exceptions.append(res)

	log_change(
		action="Bulk Rule Sync Completed",
		new_value={
			"total": len(employees),
			"created": created,
			"unchanged": unchanged,
			"exceptions": len(exceptions),
		},
		user=user or frappe.session.user,
	)
	return {
		"status": "completed",
		"total": len(employees),
		"created": created,
		"unchanged": unchanged,
		"exception_count": len(exceptions),
		"exceptions": exceptions,
	}


def get_shift_type_override_warnings() -> list[dict]:
	"""
	PDF 1 Section 6: Verified directly against HRMS v16 `shift_type.py` (lines 311-316 & 402-404).
	If `Shift Type.holiday_list` is set, Auto Attendance overrides the employee's Holiday List Assignment.
	"""
	if not frappe.db.exists("DocType", "Shift Type"):
		return []
	shifts = frappe.get_all(
		"Shift Type",
		filters={"holiday_list": ["is", "set"]},
		fields=["name", "holiday_list", "enable_auto_attendance"],
		order_by="name asc",
	)
	return [
		{
			"shift_type": s.name,
			"holiday_list": s.holiday_list,
			"enable_auto_attendance": int(s.enable_auto_attendance or 0),
			"message": _(
				"Shift Type '{0}' has Holiday List '{1}' set directly. In HRMS v16, this overrides "
				"employee-level Holiday List Assignments during Auto Attendance."
			).format(s.name, s.holiday_list),
		}
		for s in shifts
	]


def get_employee_assignment_overview(employee: str) -> dict:
	"""PDF 1 Section 4C: Review an employee's current, past, and future Holiday List Assignments."""
	require_hm_permission("view_reports")
	emp = frappe.db.get_value(
		"Employee",
		employee,
		["name", "employee_name", "company", "branch", "department", "status", "date_of_joining"],
		as_dict=True,
	)
	if not emp:
		frappe.throw(_("Employee {0} not found.").format(employee))
	assert_company_branch_access([emp.company] if emp.company else [], [emp.branch] if emp.branch else [])

	from erpnext.setup.doctype.employee.employee import get_holiday_list_for_employee

	effective_today = get_holiday_list_for_employee(emp.name, raise_exception=False, as_on=today())
	assignments = frappe.get_all(
		"Holiday List Assignment",
		filters={"applicable_for": "Employee", "assigned_to": emp.name, "docstatus": 1},
		fields=["name", "holiday_list", "from_date", "custom_hm_managed", "creation"],
		order_by="from_date desc, creation desc",
	)

	today_d = getdate(today())
	for a in assignments:
		a["period"] = "Future" if getdate(a.from_date) > today_d else ("Current" if a.holiday_list == effective_today else "Historical")

	rule_eval = resolve_rule_for_employee(emp, as_on=today())
	shift_warnings = get_shift_type_override_warnings()

	return {
		"employee": emp,
		"effective_today": effective_today or "",
		"rule_match": rule_eval,
		"assignments": assignments,
		"shift_type_warnings": shift_warnings,
	}


def generate_rule_sync_error_report_bytes(rows: list[dict]) -> bytes:
	wb = Workbook()
	ws = wb.active
	ws.title = "Sync Exceptions"

	headers = ["Employee ID", "Employee Name", "Company", "Branch", "Department", "Status", "Details"]
	header_fill = PatternFill(start_color="171717", end_color="171717", fill_type="solid")
	header_font = Font(bold=True, color="FFFFFF")

	for idx, h in enumerate(headers, start=1):
		c = ws.cell(row=1, column=idx, value=h)
		c.fill = header_fill
		c.font = header_font
		ws.column_dimensions[c.column_letter].width = 22 if idx < 7 else 55

	for r in rows:
		ws.append([
			r.get("employee"),
			r.get("employee_name"),
			r.get("company"),
			r.get("branch"),
			r.get("department"),
			r.get("action"),
			r.get("message"),
		])

	buf = io.BytesIO()
	wb.save(buf)
	return buf.getvalue()


def has_active_rules_for_company(company: str | None) -> bool:
	if not company or not frappe.db.exists("DocType", "Holiday Calendar Rule"):
		return False
	return bool(frappe.db.exists("Holiday Calendar Rule", {"company": company, "active": 1}))
