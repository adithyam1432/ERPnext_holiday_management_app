# Copyright (c) 2026, Holiday Management Team and contributors
# For license information, please see license.txt

from __future__ import annotations

import frappe
from frappe.utils import getdate, today

from holiday_management.services.assignment_engine import sync_employee_for_year
from holiday_management.services.audit import log_change
from holiday_management.services.rule_engine import (
	has_active_rules_for_company,
	sync_single_employee_by_rules,
)


def _get_active_years_for_company(company: str | None) -> list[int]:
	if not company:
		return []
	rows = frappe.db.sql(
		"""
		SELECT DISTINCT hmc.calendar_year
		FROM `tabHoliday Management Calendar` hmc
		INNER JOIN `tabHoliday Management Calendar Company` hmcc
			ON hmcc.parent = hmc.name
		WHERE hmcc.company = %s
		  AND hmc.status IN ('Approved', 'Assigned')
		  AND hmc.calendar_year >= %s
		ORDER BY hmc.calendar_year ASC
		""",
		(company, getdate(today()).year),
		as_list=True,
	)
	return [int(r[0]) for r in rows]


def _sync_employee_silently(
	employee: str,
	company: str,
	effective_from: str,
	reason_action: str,
	previous_value: dict | None = None,
	new_value: dict | None = None,
) -> None:
	"""
	Silent, idempotent lifecycle sync. NEVER sends notifications to HR or employees.
	Records every action in Holiday Change History.
	Supports both PDF 1 Holiday Calendar Rules and Holiday Management Calendars.
	"""
	# 1. PDF 1: Standard Holiday Calendar Rule -> Holiday List -> Holiday List Assignment
	rule_sync_result = None
	if has_active_rules_for_company(company) and "Resignation" not in reason_action:
		rule_sync_result = sync_single_employee_by_rules(
			employee=employee,
			effective_from=effective_from,
			reason_action=reason_action,
		)
		# If no rule is active on effective_from yet (e.g. changing branch in Dec for next-year rules),
		# also evaluate upcoming active rules for the company so future transfers aren't missed.
		if rule_sync_result.get("action") == "Missing Rule":
			upcoming_dates = frappe.db.sql(
				"""
				SELECT DISTINCT effective_from
				FROM `tabHoliday Calendar Rule`
				WHERE company = %s
				  AND active = 1
				  AND effective_from > %s
				ORDER BY effective_from ASC
				LIMIT 1
				""",
				(company, effective_from),
				as_list=True,
			)
			if upcoming_dates:
				rule_sync_result = sync_single_employee_by_rules(
					employee=employee,
					effective_from=str(upcoming_dates[0][0]),
					reason_action=reason_action,
				)

	# 2. Holiday Management Calendar sync (when approved calendars exist)
	years = _get_active_years_for_company(company)
	results = {}
	for year in years:
		try:
			res = sync_employee_for_year(
				employee=employee,
				year=year,
				effective_from=effective_from,
				source="Employee Sync",
			)
			results[str(year)] = res
		except Exception as exc:
			results[str(year)] = {"status": "error", "error": str(exc)[:500]}

	branch = frappe.db.get_value("Employee", employee, "branch")
	# Always record lifecycle event in Change History (even when no rule matched or only rule_sync ran)
	if rule_sync_result is not None or results:
		log_change(
			action=reason_action,
			employee=employee,
			previous_value=previous_value,
			new_value={
				"effective_from": effective_from,
				"rule_sync": {
					"action": rule_sync_result.get("action"),
					"proposed_holiday_list": rule_sync_result.get("proposed_holiday_list"),
					"message": rule_sync_result.get("message"),
				}
				if rule_sync_result
				else None,
				"calendar_results": results,
				**(new_value or {}),
			},
			reason="Automatic silent employee synchronization",
			company=company,
			branch=branch,
		)


def on_employee_after_insert(doc, method: str | None = None) -> None:
	"""New Employee -> automatically assign future applicable holidays silently."""
	if doc.status != "Active" or not doc.company:
		return
	effective = max(str(getdate(doc.date_of_joining)), str(getdate(today()))) if doc.date_of_joining else today()
	_sync_employee_silently(
		employee=doc.name,
		company=doc.company,
		effective_from=effective,
		reason_action="Employee Sync - New Hire",
		new_value={"branch": doc.branch, "department": doc.department},
	)


def on_employee_on_update(doc, method: str | None = None) -> None:
	"""
	Handle Employee lifecycle changes silently and idempotently:
	- Resignation / inactive status
	- Department change
	- Direct Branch edit (Q4: effective date = today)
	"""
	if doc.flags.get("hm_from_transfer"):
		return

	before = doc.get_doc_before_save()
	if not before:
		return

	# 1. Resignation / becoming inactive
	if before.status == "Active" and doc.status != "Active":
		cutoff = str(getdate(doc.relieving_date)) if doc.relieving_date else today()
		_sync_employee_silently(
			employee=doc.name,
			company=doc.company,
			effective_from=cutoff,
			reason_action="Employee Sync - Resignation / Inactive",
			previous_value={"status": before.status},
			new_value={"status": doc.status, "relieving_date": doc.relieving_date},
		)
		return

	# 2. Branch change (direct edit on Employee -> max(today, future date_of_joining))
	if before.branch != doc.branch:
		effective = (
			max(str(getdate(doc.date_of_joining)), str(getdate(today())))
			if doc.date_of_joining
			else today()
		)
		_sync_employee_silently(
			employee=doc.name,
			company=doc.company,
			effective_from=effective,
			reason_action="Employee Sync - Branch Change",
			previous_value={"branch": before.branch},
			new_value={"branch": doc.branch},
		)
		return

	# 3. Department change
	if before.department != doc.department:
		effective = (
			max(str(getdate(doc.date_of_joining)), str(getdate(today())))
			if doc.date_of_joining
			else today()
		)
		_sync_employee_silently(
			employee=doc.name,
			company=doc.company,
			effective_from=effective,
			reason_action="Employee Sync - Department Change",
			previous_value={"department": before.department},
			new_value={"department": doc.department},
		)


def on_employee_transfer_submit(doc, method: str | None = None) -> None:
	"""
	Q4: Employee Transfer submit handler.
	- Uses transfer_date when today or future.
	- Skips backdated transfers and logs a history note for HR review.
	- Silent (no notifications).
	"""
	transfer_date = getdate(doc.transfer_date) if doc.transfer_date else getdate(today())
	today_date = getdate(today())
	target_employee = doc.new_employee_id or doc.employee
	target_company = doc.new_company or doc.company

	if transfer_date < today_date:
		log_change(
			action="Employee Sync - Backdated Transfer Skipped",
			employee=target_employee,
			new_value={
				"transfer_doc": doc.name,
				"transfer_date": str(transfer_date),
				"note": "Backdated transfer recalculation is deferred; review manually if needed.",
			},
			reason="Backdated transfer skipped per configuration",
			company=target_company,
		)
		return

	_sync_employee_silently(
		employee=target_employee,
		company=target_company,
		effective_from=str(transfer_date),
		reason_action="Employee Sync - Employee Transfer",
		new_value={"transfer_doc": doc.name, "transfer_date": str(transfer_date)},
	)


def get_holiday_list_impact(holiday_list: str) -> dict:
	"""Compute active employees, companies, branches, departments, rules, and linked calendars using a Holiday List."""
	if not holiday_list or not frappe.db.exists("Holiday List", holiday_list):
		return {
			"holiday_list": holiday_list,
			"employee_count": 0,
			"companies": [],
			"branches": [],
			"departments": [],
			"rules": [],
			"calendars": [],
		}

	# Submitted Employee-level Holiday List Assignments pointing to this list
	assigned_emps = frappe.get_all(
		"Holiday List Assignment",
		filters={
			"applicable_for": "Employee",
			"holiday_list": holiday_list,
			"docstatus": 1,
		},
		pluck="assigned_to",
	)
	emp_rows = []
	if assigned_emps:
		emp_rows = frappe.get_all(
			"Employee",
			filters={"name": ["in", list(set(assigned_emps))], "status": "Active"},
			fields=["name", "company", "branch", "department"],
		)

	rules = []
	if frappe.db.exists("DocType", "Holiday Calendar Rule"):
		rules = frappe.get_all(
			"Holiday Calendar Rule",
			filters={"holiday_list": holiday_list, "active": 1},
			fields=["name", "company", "branch", "department"],
		)

	companies_set = {r.company for r in emp_rows if r.company} | {r.company for r in rules if r.company}
	branches_set = {r.branch for r in emp_rows if r.branch} | {r.branch for r in rules if r.branch}
	departments_set = {r.department for r in emp_rows if r.department} | {r.department for r in rules if r.department}

	calendars = []
	if frappe.db.exists("DocType", "Holiday Management Calendar") and frappe.db.has_column(
		"Holiday Management Calendar", "source_holiday_list"
	):
		cal_rows = frappe.get_all(
			"Holiday Management Calendar",
			filters={"source_holiday_list": holiday_list},
			fields=["name", "calendar_name", "calendar_year", "status"],
			order_by="calendar_year desc, calendar_name asc",
		)
		for c in cal_rows:
			c_companies = frappe.get_all(
				"Holiday Management Calendar Company",
				filters={"parent": c.name},
				pluck="company",
			)
			c_branches = frappe.get_all(
				"Holiday Management Calendar Branch",
				filters={"parent": c.name},
				pluck="branch",
			)
			c_depts = frappe.get_all(
				"Holiday Management Calendar Department",
				filters={"parent": c.name},
				pluck="department",
			)
			calendars.append(
				{
					"name": c.name,
					"calendar_name": c.calendar_name,
					"calendar_year": c.calendar_year,
					"status": c.status,
					"companies": c_companies,
					"branches": c_branches,
					"departments": c_depts,
				}
			)
			companies_set.update(c_companies)
			branches_set.update(c_branches)
			departments_set.update(c_depts)

	return {
		"holiday_list": holiday_list,
		"employee_count": len(emp_rows),
		"companies": sorted(companies_set),
		"branches": sorted(branches_set),
		"departments": sorted(departments_set),
		"rules": [r.name for r in rules],
		"calendars": calendars,
	}


def _sync_linked_calendars_from_holiday_list(
	holiday_list: str,
	old_non_weekly: dict[str, dict],
	new_non_weekly: dict[str, dict],
) -> list[dict]:
	"""
	Automatically apply added/modified/removed non-weekly holidays from a standard ERPNext
	Holiday List to all Holiday Management Calendars linked via source_holiday_list.
	- Preserves custom extra holidays manually added inside each calendar.
	- Preserves past-dated holidays on Approved/Assigned calendars (Q5 lock).
	- Re-syncs active employees on Approved/Assigned calendars silently.
	"""
	from holiday_management.services.assignment_engine import _shift_date_to_year

	if not frappe.db.exists("DocType", "Holiday Management Calendar") or not frappe.db.has_column(
		"Holiday Management Calendar", "source_holiday_list"
	):
		return []

	linked_names = frappe.get_all(
		"Holiday Management Calendar",
		filters={"source_holiday_list": holiday_list},
		pluck="name",
	)
	if not linked_names:
		return []

	default_type = "Public Holiday"
	if not frappe.db.exists("Holiday Type", default_type):
		default_type = frappe.db.get_value("Holiday Type", {"is_active": 1}, "name") or "Public Holiday"

	added_src = {d: v for d, v in new_non_weekly.items() if d not in old_non_weekly}
	removed_src = {d: v for d, v in old_non_weekly.items() if d not in new_non_weekly}
	modified_src = {
		d: (old_non_weekly[d], new_non_weekly[d])
		for d in old_non_weekly
		if d in new_non_weekly and old_non_weekly[d] != new_non_weekly[d]
	}

	if not added_src and not removed_src and not modified_src:
		return []

	today_date = getdate(today())
	synced_summary: list[dict] = []

	for cal_name in linked_names:
		sp = f"hm_hl_sync_{cal_name.replace('-', '_')}"
		frappe.db.savepoint(sp)
		try:
			cal_doc = frappe.get_doc("Holiday Management Calendar", cal_name)
			target_year = int(cal_doc.calendar_year)
			is_approved = cal_doc.status in ("Approved", "Assigned")
			changed = False
			skipped_past = []
			change_log = {"added": [], "updated": [], "removed": []}

			def _norm_name(val: str | None) -> str:
				return (val or "").strip().lower()

			# 1. Removals
			for src_date, old_val in removed_src.items():
				cal_date = _shift_date_to_year(src_date, target_year)
				old_desc = _norm_name(old_val.get("description") or "Holiday")
				for row in list(cal_doc.holidays):
					if str(getdate(row.holiday_date)) == cal_date and _norm_name(row.holiday_name) == old_desc:
						if is_approved and getdate(row.holiday_date) < today_date:
							skipped_past.append(f"{row.holiday_name} ({cal_date})")
							continue
						cal_doc.remove(row)
						change_log["removed"].append({"holiday_name": row.holiday_name, "holiday_date": cal_date})
						changed = True

			# 2. Modifications (same date, updated description or duration)
			for src_date, (old_val, new_val) in modified_src.items():
				cal_date = _shift_date_to_year(src_date, target_year)
				old_desc = _norm_name(old_val.get("description") or "Holiday")
				new_desc = (new_val.get("description") or "Holiday").strip()
				new_duration = "Half-day" if new_val.get("is_half_day") else "Full-day"
				for row in cal_doc.holidays:
					if str(getdate(row.holiday_date)) == cal_date and _norm_name(row.holiday_name) == old_desc:
						if is_approved and getdate(row.holiday_date) < today_date and row.duration != new_duration:
							skipped_past.append(f"{row.holiday_name} ({cal_date} duration)")
						else:
							row.duration = new_duration
						row.holiday_name = new_desc[:140]
						row.description = new_desc
						change_log["updated"].append(
							{
								"holiday_date": cal_date,
								"old_name": old_val.get("description"),
								"new_name": new_desc,
								"duration": new_duration,
							}
						)
						changed = True

			# 3. Additions
			existing_keys = {
				(str(getdate(r.holiday_date)), _norm_name(r.holiday_name))
				for r in cal_doc.holidays
			}
			for src_date, new_val in sorted(added_src.items()):
				cal_date = _shift_date_to_year(src_date, target_year)
				new_desc = (new_val.get("description") or "Holiday").strip()
				key = (cal_date, _norm_name(new_desc[:140]))
				if key in existing_keys:
					continue
				cal_doc.append(
					"holidays",
					{
						"holiday_name": new_desc[:140],
						"holiday_date": cal_date,
						"description": new_desc,
						"holiday_type": default_type,
						"duration": "Half-day" if new_val.get("is_half_day") else "Full-day",
						"status": "Active",
					},
				)
				existing_keys.add(key)
				change_log["added"].append({"holiday_name": new_desc[:140], "holiday_date": cal_date})
				changed = True

			if not changed:
				synced_summary.append(
					{
						"name": cal_doc.name,
						"calendar_name": cal_doc.calendar_name,
						"changed": False,
						"skipped_past": skipped_past,
					}
				)
				continue

			cal_doc.last_sync_status = f"Synced from {holiday_list} on {today()}"
			cal_doc.flags.hm_skip_audit = True
			cal_doc.save(ignore_permissions=True)

			emp_synced_count = 0
			if is_approved:
				year_start = f"{target_year}-01-01"
				eff_from = (
					max(year_start, str(today_date))
					if target_year == today_date.year
					else year_start
				)
				assigned_emps = frappe.get_all(
					"Holiday Assignment Record",
					filters={"calendar": cal_doc.name, "status": "Active"},
					distinct=True,
					pluck="employee",
				)
				for emp in assigned_emps:
					if frappe.db.get_value("Employee", emp, "status") != "Active":
						continue
					res = sync_employee_for_year(
						employee=emp,
						year=target_year,
						effective_from=eff_from,
						source="Holiday List Sync",
						trigger_calendar=cal_doc.name,
					)
					if res.get("status") == "synced":
						emp_synced_count += 1

			companies = [c.company for c in cal_doc.companies if c.company]
			branches = [b.branch for b in cal_doc.branches if b.branch]
			log_change(
				action="Calendar Synced from Holiday List",
				calendar=cal_doc.name,
				holiday_name=holiday_list,
				new_value={
					**change_log,
					"skipped_past": skipped_past,
					"employees_synced": emp_synced_count,
				},
				reason=f"Automatically synced after standard Holiday List '{holiday_list}' was updated",
				company=companies[0] if len(companies) == 1 else None,
				branch=branches[0] if len(branches) == 1 else None,
			)
			synced_summary.append(
				{
					"name": cal_doc.name,
					"calendar_name": cal_doc.calendar_name,
					"changed": True,
					"employees_synced": emp_synced_count,
					"skipped_past": skipped_past,
				}
			)
		except Exception as exc:
			frappe.db.rollback(save_point=sp)
			frappe.log_error(
				title=f"Holiday List sync failed for {cal_name}",
				message=str(exc),
			)
			synced_summary.append(
				{
					"name": cal_name,
					"changed": False,
					"error": str(exc)[:300],
				}
			)

	return synced_summary


def on_holiday_list_on_update(doc, method: str | None = None) -> None:
	"""Sync linked Holiday Management Calendars and audit edits to standard ERPNext Holiday Lists."""
	if doc.is_new() or doc.get("custom_hm_managed") or frappe.flags.get("hm_syncing_from_hl"):
		return
	before = doc.get_doc_before_save()
	if not before:
		return

	def _snap(rows):
		return {
			str(getdate(r.holiday_date)): {
				"description": (frappe.utils.strip_html_tags(r.description or "")).strip(),
				"weekly_off": int(r.weekly_off or 0),
				"is_half_day": int(r.is_half_day or 0),
			}
			for r in (rows or [])
		}

	old_map = _snap(before.holidays)
	new_map = _snap(doc.holidays)
	if old_map == new_map:
		return

	old_non_weekly = {d: v for d, v in old_map.items() if not v.get("weekly_off")}
	new_non_weekly = {d: v for d, v in new_map.items() if not v.get("weekly_off")}

	frappe.flags.hm_syncing_from_hl = True
	try:
		linked_sync_results = _sync_linked_calendars_from_holiday_list(
			doc.name, old_non_weekly, new_non_weekly
		)
	finally:
		frappe.flags.hm_syncing_from_hl = False

	impact = get_holiday_list_impact(doc.name)
	if not impact["employee_count"] and not impact["rules"] and not impact["calendars"]:
		return

	added = {d: v for d, v in new_map.items() if d not in old_map}
	removed = {d: v for d, v in old_map.items() if d not in new_map}
	modified = {
		d: {"old": old_map[d], "new": new_map[d]}
		for d in old_map
		if d in new_map and old_map[d] != new_map[d]
	}

	log_change(
		action="Holiday List Updated (Synced to Employees)",
		holiday_name=doc.name,
		previous_value={"removed": removed, "modified": {k: v["old"] for k, v in modified.items()}},
		new_value={
			"added": added,
			"modified": {k: v["new"] for k, v in modified.items()},
			"affected_employees": impact["employee_count"],
			"companies": impact["companies"],
			"branches": impact["branches"],
			"departments": impact["departments"],
			"rules": impact["rules"],
			"linked_calendars": [c["calendar_name"] for c in impact["calendars"]],
			"calendar_sync_results": linked_sync_results,
		},
		reason="Standard Holiday List updated; synced to linked calendars and applied to assigned employees",
		company=impact["companies"][0] if len(impact["companies"]) == 1 else None,
		branch=impact["branches"][0] if len(impact["branches"]) == 1 else None,
	)

