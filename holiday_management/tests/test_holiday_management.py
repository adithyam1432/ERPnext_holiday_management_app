# Copyright (c) 2026, Holiday Management Team and contributors
# For license information, please see license.txt

from __future__ import annotations

import io
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, today
from openpyxl import Workbook

from holiday_management.install import setup_all
from holiday_management.services import (
	assignment_engine,
	conflict_engine,
	excel_service,
	lifecycle_sync,
	notification_service,
	permissions,
	reports_service,
)


def _make_excel_bytes(rows: list[list]) -> bytes:
	wb = Workbook()
	ws = wb.active
	ws.append(excel_service.REQUIRED_COLUMNS)
	for r in rows:
		ws.append(r)
	buf = io.BytesIO()
	wb.save(buf)
	return buf.getvalue()


class TestHolidayManagement(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		setup_all(include_indexes=False)

	def setUp(self):
		frappe.set_user("Administrator")
		# Ensure Holiday Priority starts unconfigured unless a test enables it
		settings = frappe.get_single("Holiday Management Settings")
		settings.precedence_configured = 0
		settings.precedence_order = ""
		settings.save(ignore_permissions=True)

	def _ensure_company_branch_dept(self, suffix: str = "HM"):
		company = frappe.db.get_value("Company", {"is_group": 0}, "name")
		if not company:
			doc = frappe.get_doc(
				{
					"doctype": "Company",
					"company_name": f"Test Co {suffix}",
					"default_currency": "INR",
					"country": "India",
				}
			).insert(ignore_permissions=True)
			company = doc.name

		b1_name = f"HM Branch A {suffix}"
		b2_name = f"HM Branch B {suffix}"
		for bname in (b1_name, b2_name):
			if not frappe.db.exists("Branch", bname):
				frappe.get_doc({"doctype": "Branch", "branch": bname}).insert(ignore_permissions=True)

		d1_name = f"HM Dept Eng {suffix}"
		if not frappe.db.exists("Department", {"department_name": d1_name, "company": company}):
			d1 = frappe.get_doc(
				{"doctype": "Department", "department_name": d1_name, "company": company}
			).insert(ignore_permissions=True)
			dept = d1.name
		else:
			dept = frappe.db.get_value("Department", {"department_name": d1_name, "company": company}, "name")

		return company, b1_name, b2_name, dept

	def _make_employee(self, company: str, branch: str, department: str, first_name: str, doj: str | None = None):
		emp = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": first_name,
				"gender": "Prefer not to say" if frappe.db.exists("Gender", "Prefer not to say") else frappe.get_all("Gender", limit=1, pluck="name")[0],
				"date_of_birth": "1995-01-01",
				"date_of_joining": doj or f"{getdate(today()).year}-01-01",
				"company": company,
				"branch": branch,
				"department": department,
				"status": "Active",
			}
		)
		emp.insert(ignore_permissions=True)
		return emp.name

	def test_01_draft_calendar_does_not_assign(self):
		company, b1, _b2, dept = self._ensure_company_branch_dept("T1")
		year = getdate(today()).year
		cal = frappe.get_doc(
			{
				"doctype": "Holiday Management Calendar",
				"calendar_name": "Test Draft Calendar",
				"calendar_year": year,
				"companies": [{"company": company}],
				"branches": [{"branch": b1, "company": company}],
				"holidays": [
					{
						"holiday_name": "Draft Day",
						"holiday_date": f"{year}-12-20",
						"holiday_type": "Public Holiday",
						"duration": "Full-day",
						"status": "Active",
					}
				],
			}
		).insert(ignore_permissions=True)
		self.assertEqual(cal.status, "Draft")
		assigned = frappe.db.count("Holiday Assignment Record", {"calendar": cal.name})
		self.assertEqual(assigned, 0)

	def test_02_copy_previous_year_updates_target_year(self):
		company, b1, _b2, _dept = self._ensure_company_branch_dept("T2")
		year = getdate(today()).year
		src = frappe.get_doc(
			{
				"doctype": "Holiday Management Calendar",
				"calendar_name": "Source Year Calendar",
				"calendar_year": year,
				"companies": [{"company": company}],
				"branches": [{"branch": b1, "company": company}],
				"holidays": [
					{
						"holiday_name": "Founder Day",
						"holiday_date": f"{year}-06-15",
						"holiday_type": "Company Holiday",
						"duration": "Full-day",
						"status": "Active",
					}
				],
			}
		).insert(ignore_permissions=True)

		copied_name = assignment_engine.copy_calendar_to_year(src.name, year + 1, "Copied Next Year")
		copied = frappe.get_doc("Holiday Management Calendar", copied_name)
		self.assertEqual(copied.status, "Draft")
		self.assertEqual(int(copied.calendar_year), year + 1)
		self.assertEqual(str(copied.holidays[0].holiday_date), f"{year + 1}-06-15")
		# Leap year safety check: 2028-02-29 -> 2029-02-28
		self.assertEqual(assignment_engine._shift_date_to_year("2028-02-29", 2029), "2029-02-28")

	def test_03_excel_validation_and_idempotency(self):
		company, b1, _b2, dept = self._ensure_company_branch_dept("T3")
		year = getdate(today()).year
		data = _make_excel_bytes(
			[
				["Valid Day", f"{year}-08-15", "Desc", "Public Holiday", "Full-day", "Active", company, b1, dept],
				["Valid Day", f"{year}-08-15", "Dup", "Public Holiday", "Full-day", "Active", company, b1, dept],
				["Bad Year", f"{year - 1}-08-15", "Desc", "Public Holiday", "Full-day", "Active", company, b1, dept],
				["Bad Branch", f"{year}-09-15", "Desc", "Public Holiday", "Full-day", "Active", company, "NO_SUCH_BRANCH", ""],
				["", f"{year}-10-15", "Missing name", "Public Holiday", "Full-day", "Active", company, "", ""],
			]
		)
		res = excel_service.validate_excel_upload(data, "test.xlsx", year)
		self.assertEqual(res["valid_count"], 1)
		self.assertEqual(res["invalid_count"], 4)

		imp1 = excel_service.confirm_excel_import(res["import_batch_id"], "Excel Draft Test", year)
		imp2 = excel_service.confirm_excel_import(res["import_batch_id"], "Excel Draft Test", year)
		self.assertEqual(imp1["calendar"], imp2["calendar"])
		self.assertEqual(imp2["status"], "already_imported")

	def test_04_conflict_detection_blocks_without_precedence(self):
		resolved, conflicts = conflict_engine.resolve_employee_holidays(
			[
				{
					"calendar": "C1",
					"calendar_name": "Company Cal",
					"holiday_date": "2027-01-26",
					"holiday_name": "Republic Day",
					"duration": "Full-day",
				},
				{
					"calendar": "C2",
					"calendar_name": "Branch Cal",
					"holiday_date": "2027-01-26",
					"holiday_name": "Branch Day",
					"duration": "Full-day",
					"branch": "Mumbai",
				},
			]
		)
		self.assertEqual(len(resolved), 0)
		self.assertEqual(len(conflicts), 1)
		self.assertIn("Holiday Priority", conflicts[0]["message"])

	def test_05_non_conflicting_calendars_combine(self):
		resolved, conflicts = conflict_engine.resolve_employee_holidays(
			[
				{
					"calendar": "C1",
					"calendar_name": "Company Cal",
					"holiday_date": "2027-01-26",
					"holiday_name": "Republic Day",
					"duration": "Full-day",
				},
				{
					"calendar": "C2",
					"calendar_name": "Branch Cal",
					"holiday_date": "2027-09-04",
					"holiday_name": "Ganesh Chaturthi",
					"duration": "Full-day",
					"branch": "Mumbai",
				},
			]
		)
		self.assertEqual(len(conflicts), 0)
		self.assertEqual(len(resolved), 2)

	def test_06_preview_approve_assign_and_past_lock(self):
		company, b1, _b2, dept = self._ensure_company_branch_dept("T6")
		emp = self._make_employee(company, b1, dept, "PreviewTester")
		year = getdate(today()).year
		future_date = str(add_days(today(), 15))
		if getdate(future_date).year != year:
			year = getdate(future_date).year

		cal = frappe.get_doc(
			{
				"doctype": "Holiday Management Calendar",
				"calendar_name": "Approval Flow Test",
				"calendar_year": year,
				"companies": [{"company": company}],
				"branches": [{"branch": b1, "company": company}],
				"holidays": [
					{
						"holiday_name": "Future Test Holiday",
						"holiday_date": future_date,
						"holiday_type": "Public Holiday",
						"duration": "Full-day",
						"status": "Active",
					}
				],
			}
		).insert(ignore_permissions=True)

		prev_name = assignment_engine.generate_preview(cal.name)
		prev = frappe.get_doc("Holiday Assignment Preview", prev_name)
		self.assertTrue(any(r.employee == emp for r in prev.employees))

		# Still zero assignment records before approval
		self.assertEqual(frappe.db.count("Holiday Assignment Record", {"calendar": cal.name}), 0)

		assign_res = assignment_engine.approve_and_assign_calendar(cal.name, prev_name)
		self.assertEqual(assign_res["status"], "Assigned")
		self.assertTrue(
			frappe.db.exists("Holiday Assignment Record", {"calendar": cal.name, "employee": emp, "status": "Active"})
		)

		# Retry approval should be idempotent
		retry_res = assignment_engine.approve_and_assign_calendar(cal.name, prev_name)
		self.assertTrue(retry_res.get("already_assigned"))

	def test_07_notification_retry_only_failed(self):
		company, b1, _b2, _dept = self._ensure_company_branch_dept("T7")
		year = getdate(today()).year
		cal = frappe.get_doc(
			{
				"doctype": "Holiday Management Calendar",
				"calendar_name": "Notif Retry Test",
				"calendar_year": year,
				"companies": [{"company": company}],
				"branches": [{"branch": b1, "company": company}],
			}
		).insert(ignore_permissions=True)

		failed_log = frappe.get_doc(
			{
				"doctype": "Holiday Notification Log",
				"notification_type": "New Holiday Assignment",
				"channel": "Email",
				"status": "Failed",
				"recipient_type": "Employee",
				"recipient_email": "retry@example.com",
				"calendar": cal.name,
				"subject": "Test",
				"message": "Test retry",
				"error_details": "Temporary outage",
			}
		)
		failed_log.flags.hm_internal = True
		failed_log.insert(ignore_permissions=True)

		sent_log = frappe.get_doc(
			{
				"doctype": "Holiday Notification Log",
				"notification_type": "New Holiday Assignment",
				"channel": "In-App",
				"status": "Sent",
				"recipient_type": "Employee",
				"recipient_user": "Administrator",
				"calendar": cal.name,
				"subject": "Already sent",
				"message": "Do not duplicate",
			}
		)
		sent_log.flags.hm_internal = True
		sent_log.insert(ignore_permissions=True)

		with patch.object(notification_service, "_send_email", return_value=None):
			res = notification_service.retry_failed_notifications(calendar=cal.name)
		self.assertEqual(res["attempted"], 1)
		self.assertEqual(res["sent"], 1)
		self.assertEqual(frappe.db.get_value("Holiday Notification Log", failed_log.name, "status"), "Sent")
		self.assertEqual(frappe.db.get_value("Holiday Notification Log", sent_log.name, "retry_count"), 0)

	def test_08_audit_history_immutable(self):
		hist = frappe.get_doc(
			{
				"doctype": "Holiday Change History",
				"action": "Immutable Test",
				"user": "Administrator",
				"timestamp": today(),
			}
		)
		hist.flags.hm_internal = True
		hist.insert(ignore_permissions=True)

		hist.flags.hm_internal = False
		hist.reason = "Tamper"
		with self.assertRaises(frappe.PermissionError):
			hist.save(ignore_permissions=True)

		with self.assertRaises(frappe.PermissionError):
			hist.delete(ignore_permissions=True)

	def test_09_manual_holiday_list_skipped_and_weekly_offs_preserved(self):
		company, b1, _b2, dept = self._ensure_company_branch_dept("T9")
		year = getdate(today()).year
		future_date = str(add_days(today(), 20))
		if getdate(future_date).year != year:
			year = getdate(future_date).year

		# Create a baseline company Holiday List with a Sunday weekly off
		baseline_name = f"HM Baseline WeeklyOff {year}"
		if not frappe.db.exists("Holiday List", baseline_name):
			bl = frappe.get_doc(
				{
					"doctype": "Holiday List",
					"holiday_list_name": baseline_name,
					"from_date": f"{year}-01-01",
					"to_date": f"{year}-12-31",
					"holidays": [
						{
							"holiday_date": f"{year}-01-03",
							"description": "Sunday",
							"weekly_off": 1,
						}
					],
				}
			).insert(ignore_permissions=True)
		else:
			bl = frappe.get_doc("Holiday List", baseline_name)

		frappe.db.set_value("Company", company, "default_holiday_list", bl.name)

		# Employee 1: normal (no manual HLA)
		emp_normal = self._make_employee(company, b1, dept, "NormalEmp")
		# Employee 2: has manual (non-app-managed) employee HLA
		emp_manual = self._make_employee(company, b1, dept, "ManualEmp")
		manual_hla = frappe.get_doc(
			{
				"doctype": "Holiday List Assignment",
				"applicable_for": "Employee",
				"assigned_to": emp_manual,
				"holiday_list": bl.name,
				"from_date": f"{year}-01-01",
				"custom_hm_managed": 0,
			}
		).insert(ignore_permissions=True)
		manual_hla.submit()

		cal = frappe.get_doc(
			{
				"doctype": "Holiday Management Calendar",
				"calendar_name": "Q1 Q2 Test Calendar",
				"calendar_year": year,
				"companies": [{"company": company}],
				"branches": [{"branch": b1, "company": company}],
				"holidays": [
					{
						"holiday_name": "Q1 Festival",
						"holiday_date": future_date,
						"holiday_type": "Festival Holiday",
						"duration": "Full-day",
						"status": "Active",
					}
				],
			}
		).insert(ignore_permissions=True)

		prev_name = assignment_engine.generate_preview(cal.name)
		prev = frappe.get_doc("Holiday Assignment Preview", prev_name)
		row_manual = next(r for r in prev.employees if r.employee == emp_manual)
		row_normal = next(r for r in prev.employees if r.employee == emp_normal)

		# Q2: Manual HLA employee skipped automatically & flagged
		self.assertEqual(row_manual.included, 0)
		self.assertEqual(row_manual.selection_source, "Manual Assignment Skipped")
		self.assertEqual(row_normal.included, 1)

		assignment_engine.approve_and_assign_calendar(cal.name, prev_name)

		# Manual employee's assignment remains untouched
		self.assertEqual(
			frappe.db.count("Holiday Assignment Record", {"calendar": cal.name, "employee": emp_manual}),
			0,
		)
		# Normal employee got app-managed combined Holiday List with BOTH weekly off and new holiday
		rec = frappe.db.get_value(
			"Holiday Assignment Record",
			{"calendar": cal.name, "employee": emp_normal, "status": "Active"},
			["erpnext_holiday_list"],
			as_dict=True,
		)
		self.assertTrue(rec and rec.erpnext_holiday_list != bl.name)
		self.assertEqual(frappe.db.get_value("Holiday List", rec.erpnext_holiday_list, "custom_hm_managed"), 1)
		hl_dates = {
			str(h.holiday_date): h
			for h in frappe.get_all(
				"Holiday",
				filters={"parent": rec.erpnext_holiday_list},
				fields=["holiday_date", "weekly_off", "custom_hm_managed"],
			)
		}
		self.assertIn(f"{year}-01-03", hl_dates)
		self.assertEqual(hl_dates[f"{year}-01-03"].weekly_off, 1)
		self.assertIn(future_date, hl_dates)
		self.assertEqual(hl_dates[future_date].custom_hm_managed, 1)
		# Original baseline list has zero app-managed holidays
		self.assertEqual(
			frappe.db.count("Holiday", {"parent": bl.name, "custom_hm_managed": 1}),
			0,
		)

	def test_10_past_holiday_locked_on_approved_calendar(self):
		company, b1, _b2, dept = self._ensure_company_branch_dept("T10")
		self._make_employee(company, b1, dept, "PastLockEmp")
		year = getdate(today()).year
		past_date = str(add_days(today(), -5))
		if getdate(past_date).year != year:
			self.skipTest("Run within same calendar year as 5 days ago")

		cal = frappe.get_doc(
			{
				"doctype": "Holiday Management Calendar",
				"calendar_name": "Past Lock Calendar",
				"calendar_year": year,
				"companies": [{"company": company}],
				"branches": [{"branch": b1, "company": company}],
				"holidays": [
					{
						"holiday_name": "Past Holiday",
						"holiday_date": past_date,
						"holiday_type": "Public Holiday",
						"duration": "Full-day",
						"status": "Active",
					}
				],
			}
		).insert(ignore_permissions=True)
		prev_name = assignment_engine.generate_preview(cal.name)
		assignment_engine.approve_and_assign_calendar(cal.name, prev_name)

		cal.reload()
		uid = cal.holidays[0].row_uid

		# Attempting to move date of past holiday must raise ValidationError
		with self.assertRaises(frappe.ValidationError):
			assignment_engine.modify_approved_holiday(
				cal.name,
				uid,
				{"holiday_date": str(add_days(today(), 5))},
			)

		# Attempting to deactivate past holiday must raise ValidationError
		with self.assertRaises(frappe.ValidationError):
			assignment_engine.modify_approved_holiday(
				cal.name,
				uid,
				{"status": "Inactive"},
			)

		# Attempting to delete past holiday must raise ValidationError
		with self.assertRaises(frappe.ValidationError):
			assignment_engine.delete_approved_holiday(cal.name, uid)

	def test_11_lifecycle_new_hire_resign_and_silent_sync(self):
		company, b1, b2, dept = self._ensure_company_branch_dept("T11")
		year = getdate(today()).year
		future_date = str(add_days(today(), 25))
		if getdate(future_date).year != year:
			year = getdate(future_date).year

		seed_emp = self._make_employee(company, b1, dept, "SeedEmp")
		cal = frappe.get_doc(
			{
				"doctype": "Holiday Management Calendar",
				"calendar_name": "Lifecycle Sync Calendar",
				"calendar_year": year,
				"companies": [{"company": company}],
				"branches": [{"branch": b1, "company": company}],
				"holidays": [
					{
						"holiday_name": "Branch A Future Holiday",
						"holiday_date": future_date,
						"holiday_type": "Branch Holiday",
						"duration": "Full-day",
						"status": "Active",
					}
				],
			}
		).insert(ignore_permissions=True)
		prev_name = assignment_engine.generate_preview(cal.name)
		assignment_engine.approve_and_assign_calendar(cal.name, prev_name)

		notif_before = frappe.db.count("Holiday Notification Log", {"calendar": cal.name})

		# New hire in Branch A -> auto-assigned silently
		new_emp = self._make_employee(company, b1, dept, "NewHireEmp", doj=today())
		self.assertTrue(
			frappe.db.exists("Holiday Assignment Record", {"calendar": cal.name, "employee": new_emp, "status": "Active"})
		)
		# Direct branch edit to Branch B -> future Branch A holiday removed silently
		new_emp_doc = frappe.get_doc("Employee", new_emp)
		new_emp_doc.branch = b2
		new_emp_doc.save(ignore_permissions=True)
		self.assertFalse(
			frappe.db.exists("Holiday Assignment Record", {"calendar": cal.name, "employee": new_emp, "status": "Active"})
		)
		# Resignation of seed employee -> future assignment removed silently
		seed_doc = frappe.get_doc("Employee", seed_emp)
		seed_doc.status = "Left"
		seed_doc.relieving_date = today()
		seed_doc.save(ignore_permissions=True)
		self.assertEqual(
			frappe.db.count("Holiday Assignment Record", {"calendar": cal.name, "employee": seed_emp, "status": "Active"}),
			0,
		)
		# Zero notifications generated by any automatic lifecycle event!
		self.assertEqual(frappe.db.count("Holiday Notification Log", {"calendar": cal.name}), notif_before)

	def test_12_branch_scoping_and_creator_excluded_from_notifications(self):
		company, b1, b2, dept = self._ensure_company_branch_dept("T12")
		year = getdate(today()).year
		future_date = str(add_days(today(), 30))
		if getdate(future_date).year != year:
			year = getdate(future_date).year

		self._make_employee(company, b1, dept, "ScopedA")
		self._make_employee(company, b2, dept, "ScopedB")

		# Create two HR Manager users: one restricted to Branch A, one restricted to Branch B
		u_a = "hm_test_a@example.com"
		u_b = "hm_test_b@example.com"
		for email, branch in ((u_a, b1), (u_b, b2)):
			if not frappe.db.exists("User", email):
				frappe.get_doc(
					{
						"doctype": "User",
						"email": email,
						"first_name": email.split("@")[0],
						"enabled": 1,
						"roles": [{"role": "HR Manager"}],
					}
				).insert(ignore_permissions=True)
			if not frappe.db.exists("User Permission", {"user": email, "allow": "Branch", "for_value": branch}):
				frappe.get_doc(
					{
						"doctype": "User Permission",
						"user": email,
						"allow": "Branch",
						"for_value": branch,
					}
				).insert(ignore_permissions=True)

		cal_a = frappe.get_doc(
			{
				"doctype": "Holiday Management Calendar",
				"calendar_name": "Branch A Only",
				"calendar_year": year,
				"companies": [{"company": company}],
				"branches": [{"branch": b1, "company": company}],
				"holidays": [
					{
						"holiday_name": "Branch A Day",
						"holiday_date": future_date,
						"holiday_type": "Branch Holiday",
						"duration": "Full-day",
						"status": "Active",
					}
				],
			}
		).insert(ignore_permissions=True)

		# User B must NOT see Branch A's calendar
		frappe.set_user(u_b)
		visible_to_b = frappe.get_list("Holiday Management Calendar", pluck="name")
		self.assertNotIn(cal_a.name, visible_to_b)
		with self.assertRaises(frappe.PermissionError):
			assignment_engine.generate_preview(cal_a.name)

		# User A approves and notifies relevant HR users (creator u_a must be excluded, u_b excluded by branch scope!)
		frappe.set_user(u_a)
		prev_name = assignment_engine.generate_preview(cal_a.name)
		res = assignment_engine.approve_and_assign_calendar(
			cal_a.name,
			prev_name,
			notify_employees=False,
			notify_hr=True,
			send_in_app=True,
			send_email=False,
		)
		recipients = frappe.get_all(
			"Holiday Notification Log",
			filters={"calendar": cal_a.name},
			pluck="recipient_user",
		)
		self.assertNotIn(u_a, recipients)
		self.assertNotIn(u_b, recipients)
		frappe.set_user("Administrator")

		# Report returns separate holiday row with accurate count
		rep = reports_service.get_hr_overview(company=company, branch=b1, from_date=f"{year}-01-01", to_date=f"{year}-12-31")
		match = [r for r in rep["rows"] if r["calendar"] == cal_a.name]
		self.assertEqual(len(match), 1)
		self.assertEqual(int(match[0]["employee_count"]), 1)

	def test_13_most_specific_match_priority_and_equal_specificity_error(self):
		settings = frappe.get_single("Holiday Management Settings")
		settings.precedence_configured = 1
		settings.precedence_order = "Most Specific Match"
		settings.save(ignore_permissions=True)

		# 1) Company + Branch + Department beats Company + Branch and Company only
		resolved, conflicts = conflict_engine.resolve_employee_holidays(
			[
				{
					"calendar": "C-CO",
					"calendar_name": "Company Cal",
					"holiday_date": "2027-05-01",
					"holiday_name": "Company Day",
					"duration": "Full-day",
				},
				{
					"calendar": "C-BR",
					"calendar_name": "Branch Cal",
					"holiday_date": "2027-05-01",
					"holiday_name": "Branch Day",
					"duration": "Full-day",
					"branch_scope_explicit": True,
				},
				{
					"calendar": "C-CBD",
					"calendar_name": "Branch+Dept Cal",
					"holiday_date": "2027-05-01",
					"holiday_name": "Dept Branch Day",
					"duration": "Full-day",
					"branch_scope_explicit": True,
					"dept_scope_explicit": True,
				},
			]
		)
		self.assertEqual(len(conflicts), 0)
		self.assertEqual(len(resolved), 1)
		self.assertEqual(resolved[0]["holiday_name"], "Dept Branch Day")

		# 2) Company + Branch beats Company only
		resolved, conflicts = conflict_engine.resolve_employee_holidays(
			[
				{
					"calendar": "C-CO",
					"calendar_name": "Company Cal",
					"holiday_date": "2027-06-01",
					"holiday_name": "Company Day",
					"duration": "Full-day",
				},
				{
					"calendar": "C-BR",
					"calendar_name": "Branch Cal",
					"holiday_date": "2027-06-01",
					"holiday_name": "Branch Day",
					"duration": "Full-day",
					"branch_scope_explicit": True,
				},
			]
		)
		self.assertEqual(len(conflicts), 0)
		self.assertEqual(resolved[0]["holiday_name"], "Branch Day")

		# 3) Company + Branch vs Company + Department (EQUAL specificity!) -> MUST stop with error
		resolved, conflicts = conflict_engine.resolve_employee_holidays(
			[
				{
					"calendar": "C-BR",
					"calendar_name": "Branch Cal",
					"holiday_date": "2027-07-01",
					"holiday_name": "Branch Day",
					"duration": "Full-day",
					"branch_scope_explicit": True,
				},
				{
					"calendar": "C-DP",
					"calendar_name": "Dept Cal",
					"holiday_date": "2027-07-01",
					"holiday_name": "Dept Day",
					"duration": "Full-day",
					"dept_scope_explicit": True,
				},
			]
		)
		self.assertEqual(len(resolved), 0)
		self.assertEqual(len(conflicts), 1)
		self.assertIn("equal specificity", conflicts[0]["message"].lower())

		# 4) Two distinct Company-only rules clashing -> MUST stop with error
		resolved, conflicts = conflict_engine.resolve_employee_holidays(
			[
				{
					"calendar": "C-CO1",
					"calendar_name": "Company Cal 1",
					"holiday_date": "2027-08-01",
					"holiday_name": "Day A",
					"duration": "Full-day",
				},
				{
					"calendar": "C-CO2",
					"calendar_name": "Company Cal 2",
					"holiday_date": "2027-08-01",
					"holiday_name": "Day B",
					"duration": "Full-day",
				},
			]
		)
		self.assertEqual(len(resolved), 0)
		self.assertEqual(len(conflicts), 1)
		self.assertIn("equal specificity", conflicts[0]["message"].lower())

	def _make_hl(self, name: str, year: int, holiday_dates: list[str] | None = None) -> str:
		if frappe.db.exists("Holiday List", name):
			return name
		doc = frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": name,
				"from_date": f"{year}-01-01",
				"to_date": f"{year}-12-31",
				"holidays": [
					{
						"holiday_date": d,
						"description": f"Holiday {d}",
						"weekly_off": 0,
					}
					for d in (holiday_dates or [])
				],
			}
		).insert(ignore_permissions=True)
		return doc.name

	def test_14_pdf1_rule_matrix_and_missing_rule(self):
		from holiday_management.services import rule_engine

		company, b1, b2, dept1 = self._ensure_company_branch_dept("T14")
		dept2_name = "HM Dept Service T14"
		if not frappe.db.exists("Department", {"department_name": dept2_name, "company": company}):
			dept2 = frappe.get_doc(
				{"doctype": "Department", "department_name": dept2_name, "company": company}
			).insert(ignore_permissions=True).name
		else:
			dept2 = frappe.db.get_value("Department", {"department_name": dept2_name, "company": company}, "name")

		year = getdate(today()).year
		hl_cbd = self._make_hl(f"Rule HL CBD {year}", year, [f"{year}-03-10"])
		hl_cb = self._make_hl(f"Rule HL CB {year}", year, [f"{year}-03-11"])
		hl_co = self._make_hl(f"Rule HL CO {year}", year, [f"{year}-03-12"])

		for rname, br, dp, hl in (
			(f"T14-CBD-{year}", b1, dept1, hl_cbd),
			(f"T14-CB-{year}", b1, None, hl_cb),
			(f"T14-CO-{year}", None, None, hl_co),
		):
			if not frappe.db.exists("Holiday Calendar Rule", rname):
				frappe.get_doc(
					{
						"doctype": "Holiday Calendar Rule",
						"rule_name": rname,
						"company": company,
						"branch": br,
						"department": dp,
						"holiday_list": hl,
						"effective_from": f"{year}-01-01",
						"active": 1,
					}
				).insert(ignore_permissions=True)

		# Company + Branch + Dept -> hl_cbd
		res1 = rule_engine.resolve_rule_for_employee(
			{"company": company, "branch": b1, "department": dept1}, as_on=f"{year}-06-01"
		)
		self.assertEqual(res1["status"], "matched")
		self.assertEqual(res1["holiday_list"], hl_cbd)

		# Company + Branch + other Dept -> falls back to hl_cb
		res2 = rule_engine.resolve_rule_for_employee(
			{"company": company, "branch": b1, "department": dept2}, as_on=f"{year}-06-01"
		)
		self.assertEqual(res2["status"], "matched")
		self.assertEqual(res2["holiday_list"], hl_cb)

		# Company + other Branch -> falls back to hl_co
		res3 = rule_engine.resolve_rule_for_employee(
			{"company": company, "branch": b2, "department": dept2}, as_on=f"{year}-06-01"
		)
		self.assertEqual(res3["status"], "matched")
		self.assertEqual(res3["holiday_list"], hl_co)

		# Equal specificity: Company + Branch (already exists) vs Company + Department -> conflict!
		hl_cd = self._make_hl(f"Rule HL CD {year}", year, [f"{year}-03-13"])
		cd_rule = f"T14-CD-{year}"
		if not frappe.db.exists("Holiday Calendar Rule", cd_rule):
			frappe.get_doc(
				{
					"doctype": "Holiday Calendar Rule",
					"rule_name": cd_rule,
					"company": company,
					"department": dept2,
					"holiday_list": hl_cd,
					"effective_from": f"{year}-01-01",
					"active": 1,
				}
			).insert(ignore_permissions=True)

		res_conflict = rule_engine.resolve_rule_for_employee(
			{"company": company, "branch": b1, "department": dept2}, as_on=f"{year}-06-01"
		)
		self.assertEqual(res_conflict["status"], "conflict")
		self.assertIn("equal specificity", res_conflict["message"].lower())

		# Missing rule check on unmatched date before effective_from
		res_missing = rule_engine.resolve_rule_for_employee(
			{"company": company, "branch": b1, "department": dept1}, as_on=f"{year - 1}-06-01"
		)
		self.assertEqual(res_missing["status"], "missing_rule")

	def test_15_pdf1_rule_overlap_blocked(self):
		company, b1, _b2, dept = self._ensure_company_branch_dept("T15")
		year = getdate(today()).year
		hl = self._make_hl(f"Rule Overlap HL {year}", year)

		r1 = frappe.get_doc(
			{
				"doctype": "Holiday Calendar Rule",
				"rule_name": f"T15-R1-{year}",
				"company": company,
				"branch": b1,
				"department": dept,
				"holiday_list": hl,
				"effective_from": f"{year}-01-01",
				"effective_to": f"{year}-06-30",
				"active": 1,
			}
		).insert(ignore_permissions=True)

		# Overlapping period for exact same scope must raise ValidationError
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc(
				{
					"doctype": "Holiday Calendar Rule",
					"rule_name": f"T15-R2-{year}",
					"company": company,
					"branch": b1,
					"department": dept,
					"holiday_list": hl,
					"effective_from": f"{year}-06-01",
					"effective_to": f"{year}-12-31",
					"active": 1,
				}
			).insert(ignore_permissions=True)

		# Non-overlapping period succeeds cleanly
		r3 = frappe.get_doc(
			{
				"doctype": "Holiday Calendar Rule",
				"rule_name": f"T15-R3-{year}",
				"company": company,
				"branch": b1,
				"department": dept,
				"holiday_list": hl,
				"effective_from": f"{year}-07-01",
				"effective_to": f"{year}-12-31",
				"active": 1,
			}
		).insert(ignore_permissions=True)
		self.assertTrue(r1.name and r3.name)

	def test_16_pdf1_sync_idempotent_transfer_and_same_day_protection(self):
		from holiday_management.services import rule_engine

		company, b1, b2, dept = self._ensure_company_branch_dept("T16")
		year = getdate(today()).year
		hl_a = self._make_hl(f"Sync HL A {year}", year, [f"{year}-05-10"])
		hl_b = self._make_hl(f"Sync HL B {year}", year, [f"{year}-05-11"])

		for rname, br, hl in ((f"T16-A-{year}", b1, hl_a), (f"T16-B-{year}", b2, hl_b)):
			if not frappe.db.exists("Holiday Calendar Rule", rname):
				frappe.get_doc(
					{
						"doctype": "Holiday Calendar Rule",
						"rule_name": rname,
						"company": company,
						"branch": br,
						"holiday_list": hl,
						"effective_from": f"{year}-01-01",
						"active": 1,
					}
				).insert(ignore_permissions=True)

		emp = self._make_employee(company, b1, dept, "RuleSyncEmp", doj=f"{year}-01-01")
		# Initial sync assigns hl_a
		res1 = rule_engine.sync_single_employee_by_rules(emp, effective_from=f"{year}-01-01")
		self.assertEqual(res1.get("holiday_list_assignment") is not None or res1["action"] == "Unchanged", True)
		count_1 = frappe.db.count("Holiday List Assignment", {"assigned_to": emp, "docstatus": 1})
		self.assertEqual(count_1, 1)

		# Repeat sync is strictly idempotent (zero duplicates)
		res2 = rule_engine.sync_single_employee_by_rules(emp, effective_from=f"{year}-01-01")
		self.assertEqual(res2["action"], "Unchanged")
		self.assertEqual(frappe.db.count("Holiday List Assignment", {"assigned_to": emp, "docstatus": 1}), 1)

		# Same-day conflicting re-assignment produces Same-Day Warning, preserving original submitted record
		frappe.db.set_value("Employee", emp, "branch", b2)
		res3 = rule_engine.sync_single_employee_by_rules(emp, effective_from=f"{year}-01-01")
		self.assertIn(res3["action"], ("New Effective Assignment", "Same-Day Warning"))
		# Original historical submitted record MUST remain submitted (docstatus == 1)
		orig = frappe.get_all(
			"Holiday List Assignment",
			filters={"assigned_to": emp, "holiday_list": hl_a},
			pluck="docstatus",
		)
		self.assertEqual(orig, [1])

	def test_17_leave_application_holiday_calculation(self):
		from hrms.hr.doctype.leave_application.leave_application import get_number_of_leave_days
		from holiday_management.services import rule_engine

		company, b1, _b2, dept = self._ensure_company_branch_dept("T17")
		year = getdate(today()).year
		hol_date = f"{year}-08-18"
		hl = self._make_hl(f"Leave Test HL {year}", year, [hol_date])
		rname = f"T17-Leave-{year}"
		if not frappe.db.exists("Holiday Calendar Rule", rname):
			frappe.get_doc(
				{
					"doctype": "Holiday Calendar Rule",
					"rule_name": rname,
					"company": company,
					"branch": b1,
					"holiday_list": hl,
					"effective_from": f"{year}-01-01",
					"active": 1,
				}
			).insert(ignore_permissions=True)

		emp = self._make_employee(company, b1, dept, "LeaveCheckEmp", doj=f"{year}-01-01")
		rule_engine.sync_single_employee_by_rules(emp, effective_from=f"{year}-01-01")

		leave_type = frappe.db.get_value("Leave Type", {"is_lwp": 0, "include_holiday": 0}, "name")
		if not leave_type:
			leave_type = frappe.get_doc(
				{"doctype": "Leave Type", "leave_type_name": "HM Casual Leave", "include_holiday": 0}
			).insert(ignore_permissions=True).name

		# Verify Holiday List resolution directly AND Leave Application day calculation
		from erpnext.setup.doctype.employee.employee import get_holiday_list_for_employee
		self.assertEqual(get_holiday_list_for_employee(emp, as_on=hol_date), hl)

		# Range Aug 17 -> Aug 19 (3 calendar days) with Aug 18 as holiday MUST equal 2.0 leave days
		days = get_number_of_leave_days(emp, leave_type, f"{year}-08-17", f"{year}-08-19")
		self.assertEqual(float(days), 2.0)

	def test_18_auto_attendance_shift_type_override_and_fallback(self):
		from holiday_management.services import rule_engine

		company, b1, _b2, dept = self._ensure_company_branch_dept("T18")
		year = getdate(today()).year
		hl_emp = self._make_hl(f"Shift Emp HL {year}", year, [f"{year}-09-10"])
		hl_override = self._make_hl(f"Shift Override HL {year}", year, [f"{year}-09-11"])

		rname = f"T18-Shift-{year}"
		if not frappe.db.exists("Holiday Calendar Rule", rname):
			frappe.get_doc(
				{
					"doctype": "Holiday Calendar Rule",
					"rule_name": rname,
					"company": company,
					"branch": b1,
					"holiday_list": hl_emp,
					"effective_from": f"{year}-01-01",
					"active": 1,
				}
			).insert(ignore_permissions=True)

		emp = self._make_employee(company, b1, dept, "ShiftCheckEmp", doj=f"{year}-01-01")
		rule_engine.sync_single_employee_by_rules(emp, effective_from=f"{year}-01-01")

		# 1) Blank Shift Type.holiday_list -> Auto Attendance honors employee's Holiday List Assignment!
		st_blank = frappe.get_doc(
			{
				"doctype": "Shift Type",
				"__newname": "HM Blank Shift Test",
				"start_time": "09:00:00",
				"end_time": "18:00:00",
				"holiday_list": "",
			}
		).insert(ignore_permissions=True)
		self.assertEqual(st_blank.get_holiday_list(emp, f"{year}-09-10"), hl_emp)

		# 2) Shift Type.holiday_list SET -> overrides employee assignment AND our warning detector flags it!
		st_override = frappe.get_doc(
			{
				"doctype": "Shift Type",
				"__newname": "HM Override Shift Test",
				"start_time": "09:00:00",
				"end_time": "18:00:00",
				"holiday_list": hl_override,
			}
		).insert(ignore_permissions=True)
		self.assertEqual(st_override.get_holiday_list(emp, f"{year}-09-10"), hl_override)
		warnings = rule_engine.get_shift_type_override_warnings()
		self.assertTrue(any(w["shift_type"] == st_override.name for w in warnings))

	def test_19_linked_holiday_list_auto_sync(self):
		from holiday_management.services import assignment_engine, lifecycle_sync

		company, b1, _b2, dept = self._ensure_company_branch_dept("T19")
		year = getdate(today()).year
		next_year = year + 1

		hl = frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": f"Linked Sync HL {next_year}",
				"from_date": f"{next_year}-01-01",
				"to_date": f"{next_year}-12-31",
				"holidays": [
					{"holiday_date": f"{next_year}-01-26", "description": "Republic Day", "weekly_off": 0},
					{"holiday_date": f"{next_year}-03-10", "description": "Spring Day", "weekly_off": 0},
					{"holiday_date": f"{next_year}-08-15", "description": "Independence Day", "weekly_off": 0},
				],
			}
		).insert(ignore_permissions=True)

		# Create a Draft calendar linked to `hl` plus one manual extra holiday not in `hl`
		cal = frappe.get_doc(
			{
				"doctype": "Holiday Management Calendar",
				"calendar_name": f"Linked Cal Draft {next_year}",
				"calendar_year": next_year,
				"source_holiday_list": hl.name,
				"companies": [{"company": company}],
				"branches": [{"branch": b1}],
				"holidays": [
					{
						"holiday_name": "Republic Day",
						"holiday_date": f"{next_year}-01-26",
						"holiday_type": "Public Holiday",
						"duration": "Full-day",
						"status": "Active",
					},
					{
						"holiday_name": "Spring Day",
						"holiday_date": f"{next_year}-03-10",
						"holiday_type": "Public Holiday",
						"duration": "Full-day",
						"status": "Active",
					},
					{
						"holiday_name": "Independence Day",
						"holiday_date": f"{next_year}-08-15",
						"holiday_type": "Public Holiday",
						"duration": "Full-day",
						"status": "Active",
					},
					{
						"holiday_name": "Custom Annual Day",
						"holiday_date": f"{next_year}-11-05",
						"holiday_type": "Public Holiday",
						"duration": "Full-day",
						"status": "Active",
					},
				],
			}
		).insert(ignore_permissions=True)

		# Impact check must include Draft linked calendar
		impact = lifecycle_sync.get_holiday_list_impact(hl.name)
		self.assertTrue(any(c["name"] == cal.name for c in impact["calendars"]))
		self.assertIn(company, impact["companies"])
		self.assertIn(b1, impact["branches"])

		# Edit Holiday List: rename Republic Day, remove Spring Day, add Gandhi Jayanti
		hl.reload()
		for row in list(hl.holidays):
			if str(row.holiday_date) == f"{next_year}-01-26":
				row.description = "Republic Day (Updated)"
				row.is_half_day = 1
			elif str(row.holiday_date) == f"{next_year}-03-10":
				hl.remove(row)
		hl.append(
			"holidays",
			{"holiday_date": f"{next_year}-10-02", "description": "Gandhi Jayanti", "weekly_off": 0},
		)
		hl.save(ignore_permissions=True)

		cal.reload()
		by_date = {str(h.holiday_date): h for h in cal.holidays}
		self.assertIn(f"{next_year}-01-26", by_date)
		self.assertEqual(by_date[f"{next_year}-01-26"].holiday_name, "Republic Day (Updated)")
		self.assertEqual(by_date[f"{next_year}-01-26"].duration, "Half-day")
		self.assertNotIn(f"{next_year}-03-10", by_date)
		self.assertIn(f"{next_year}-10-02", by_date)
		self.assertEqual(by_date[f"{next_year}-10-02"].holiday_name, "Gandhi Jayanti")
		# Manual extra holiday added only on calendar must be preserved!
		self.assertIn(f"{next_year}-11-05", by_date)
		self.assertEqual(by_date[f"{next_year}-11-05"].holiday_name, "Custom Annual Day")

		# Past-date protection on Approved calendar
		emp = self._make_employee(company, b1, dept, "LinkedPastEmp", doj=f"{year}-01-01")
		past_date = f"{year}-01-02"
		future_date = f"{year}-12-30"
		hl_cur = frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": f"Linked Past HL {year}",
				"from_date": f"{year}-01-01",
				"to_date": f"{year}-12-31",
				"holidays": [
					{"holiday_date": past_date, "description": "Past Holiday", "weekly_off": 0},
					{"holiday_date": future_date, "description": "Future Holiday", "weekly_off": 0},
				],
			}
		).insert(ignore_permissions=True)
		cal_app = frappe.get_doc(
			{
				"doctype": "Holiday Management Calendar",
				"calendar_name": f"Linked Approved {year}",
				"calendar_year": year,
				"source_holiday_list": hl_cur.name,
				"companies": [{"company": company}],
				"branches": [{"branch": b1}],
				"holidays": [
					{
						"holiday_name": "Past Holiday",
						"holiday_date": past_date,
						"holiday_type": "Public Holiday",
						"duration": "Full-day",
						"status": "Active",
					},
					{
						"holiday_name": "Future Holiday",
						"holiday_date": future_date,
						"holiday_type": "Public Holiday",
						"duration": "Full-day",
						"status": "Active",
					},
				],
			}
		).insert(ignore_permissions=True)
		assignment_engine.approve_and_assign_calendar(cal_app.name)

		# Try removing both past and future holidays from hl_cur
		hl_cur.reload()
		hl_cur.set("holidays", [])
		hl_cur.save(ignore_permissions=True)

		cal_app.reload()
		app_dates = {str(h.holiday_date) for h in cal_app.holidays}
		# Past holiday must stay protected; future holiday removed!
		self.assertIn(past_date, app_dates)
		self.assertNotIn(future_date, app_dates)
		self.assertTrue(emp)




