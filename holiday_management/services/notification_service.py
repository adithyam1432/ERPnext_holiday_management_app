# Copyright (c) 2026, Holiday Management Team and contributors
# For license information, please see license.txt

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import formatdate, now_datetime

from holiday_management.services.audit import log_change
from holiday_management.services.permissions import get_hr_users_for_scope, require_hm_permission


def is_email_configured() -> tuple[bool, str]:
	"""Check whether ERPNext has an enabled default outgoing Email Account."""
	email_account = frappe.db.get_value(
		"Email Account",
		{"enable_outgoing": 1, "default_outgoing": 1},
		["name", "email_id"],
		as_dict=True,
	)
	if email_account:
		return True, email_account.email_id or email_account.name

	any_outgoing = frappe.db.get_value(
		"Email Account",
		{"enable_outgoing": 1},
		["name", "email_id"],
		as_dict=True,
	)
	if any_outgoing:
		return True, any_outgoing.email_id or any_outgoing.name

	return False, _("No outgoing email account is configured.")


def build_message(
	notification_type: str,
	calendar_name: str,
	holiday_name: str | None = None,
	holiday_date: str | None = None,
	old_date: str | None = None,
	duration: str | None = None,
	total_holidays: int | None = None,
) -> tuple[str, str]:
	"""Fixed English-only system-generated notification templates (not editable by HR)."""
	date_str = formatdate(holiday_date) if holiday_date else ""
	old_date_str = formatdate(old_date) if old_date else ""

	if notification_type == "New Holiday Assignment":
		subject = f"Holiday Calendar Assigned: {calendar_name}"
		if holiday_name and date_str:
			body = (
				f"A new holiday has been assigned under {calendar_name}: "
				f"{holiday_name} on {date_str} ({duration or 'Full-day'})."
			)
		else:
			count_text = f" ({total_holidays} active holidays)" if total_holidays is not None else ""
			body = (
				f"The holiday calendar '{calendar_name}'{count_text} has been approved and assigned. "
				f"Please review the updated holiday schedule in ERPNext."
			)
		return subject, body

	if notification_type == "Holiday Date Changed":
		subject = f"Holiday Date Changed: {holiday_name or calendar_name}"
		body = (
			f"The date for holiday '{holiday_name}' in '{calendar_name}' has changed "
			f"from {old_date_str} to {date_str}."
		)
		return subject, body

	if notification_type == "Holiday Updated":
		subject = f"Holiday Updated: {holiday_name or calendar_name}"
		body = (
			f"The holiday '{holiday_name}' on {date_str} in '{calendar_name}' has been updated "
			f"(Duration: {duration or 'Full-day'})."
		)
		return subject, body

	if notification_type == "Holiday Deleted":
		subject = f"Holiday Removed: {holiday_name or calendar_name}"
		body = (
			f"The holiday '{holiday_name}' scheduled for {date_str} in '{calendar_name}' "
			f"has been removed. Applicable future assignments have been updated."
		)
		return subject, body

	if notification_type == "Holiday Marked Inactive":
		subject = f"Holiday Deactivated: {holiday_name or calendar_name}"
		body = (
			f"The holiday '{holiday_name}' scheduled for {date_str} in '{calendar_name}' "
			f"has been marked inactive. Applicable future assignments have been updated."
		)
		return subject, body

	subject = f"Holiday Update: {calendar_name}"
	body = f"Holiday calendar '{calendar_name}' has been updated."
	return subject, body


def _resolve_employee_contact(employee: str) -> dict:
	emp = frappe.db.get_value(
		"Employee",
		employee,
		["name", "employee_name", "user_id", "company_email", "personal_email", "company", "branch"],
		as_dict=True,
	)
	if not emp:
		return {}
	email = emp.company_email or emp.personal_email
	if not email and emp.user_id:
		email = frappe.db.get_value("User", emp.user_id, "email")
	return {
		"employee": emp.name,
		"employee_name": emp.employee_name,
		"user": emp.user_id,
		"email": email,
		"company": emp.company,
		"branch": emp.branch,
	}


def _send_in_app(user: str, subject: str, message: str, calendar: str) -> None:
	if not user or not frappe.db.exists("User", user):
		raise ValueError("No valid ERPNext user linked to receive in-app notification.")
	notif = frappe.new_doc("Notification Log")
	notif.for_user = user
	notif.from_user = frappe.session.user or "Administrator"
	notif.type = "Alert"
	notif.document_type = "Holiday Management Calendar"
	notif.document_name = calendar
	notif.subject = subject
	notif.email_content = message
	notif.insert(ignore_permissions=True)


def _send_email(email: str, subject: str, message: str, calendar: str) -> None:
	if not email:
		raise ValueError("No email address available for this recipient.")
	configured, info = is_email_configured()
	if not configured:
		raise RuntimeError(info)
	frappe.sendmail(
		recipients=[email],
		subject=subject,
		message=f"<p>{frappe.utils.escape_html(message)}</p>",
		reference_doctype="Holiday Management Calendar",
		reference_name=calendar,
		now=False,
	)


def _create_log_and_deliver(
	*,
	notification_type: str,
	channel: str,
	recipient_type: str,
	recipient_user: str | None,
	recipient_email: str | None,
	employee: str | None,
	calendar: str,
	holiday_row_uid: str | None,
	holiday_name: str | None,
	holiday_date: str | None,
	subject: str,
	message: str,
	triggered_by: str,
	company: str | None,
	branch: str | None,
) -> dict:
	log = frappe.new_doc("Holiday Notification Log")
	log.flags.hm_internal = True
	log.notification_type = notification_type
	log.channel = channel
	log.recipient_type = recipient_type
	log.recipient_user = recipient_user
	log.recipient_email = recipient_email
	log.employee = employee
	log.calendar = calendar
	log.holiday_row_uid = holiday_row_uid
	log.holiday_name = holiday_name
	log.holiday_date = holiday_date
	log.subject = subject
	log.message = message
	log.triggered_by = triggered_by
	log.company = company
	log.branch = branch
	log.status = "Pending"
	log.retry_count = 0

	try:
		if channel == "In-App":
			_send_in_app(recipient_user or "", subject, message, calendar)
		else:
			_send_email(recipient_email or "", subject, message, calendar)
		log.status = "Sent"
		log.sent_on = now_datetime()
		log.error_details = ""
	except Exception as exc:
		log.status = "Failed"
		log.error_details = str(exc)[:1000]

	log.insert(ignore_permissions=True)
	return {"name": log.name, "status": log.status, "channel": channel}


def send_holiday_notifications(
	*,
	calendar: str,
	notification_type: str,
	affected_employees: list[str],
	notify_employees: bool = False,
	notify_hr: bool = False,
	send_in_app: bool = True,
	send_email: bool = False,
	holiday_row_uid: str | None = None,
	holiday_name: str | None = None,
	holiday_date: str | None = None,
	old_date: str | None = None,
	duration: str | None = None,
	total_holidays: int | None = None,
	excluded_users: list[str] | None = None,
) -> dict:
	"""
	Centralized notification dispatch.
	NEVER raises to cancel a completed holiday assignment.
	Excludes the action creator/actor from all recipients.
	Falls back to In-App notification if Email is selected and unconfigured.
	"""
	summary = {"sent": 0, "failed": 0, "skipped": 0, "logs": []}
	if not (notify_employees or notify_hr) or not (send_in_app or send_email):
		return summary

	cal_doc = frappe.get_doc("Holiday Management Calendar", calendar)
	actor = frappe.session.user or "Administrator"
	excluded = {actor}
	if excluded_users:
		excluded.update(u for u in excluded_users if u)

	subject, message = build_message(
		notification_type=notification_type,
		calendar_name=cal_doc.calendar_name,
		holiday_name=holiday_name,
		holiday_date=holiday_date,
		old_date=old_date,
		duration=duration,
		total_holidays=total_holidays,
	)

	channels = []
	if send_in_app:
		channels.append("In-App")
	if send_email:
		channels.append("Email")

	email_ok, _email_info = is_email_configured()
	if send_email and not email_ok and "In-App" not in channels:
		# Fallback to In-App notification while still recording the Email failure
		channels.append("In-App")

	companies = [r.company for r in cal_doc.companies if r.company]
	branches = [r.branch for r in cal_doc.branches if r.branch]
	sent_user_channel: set[tuple[str, str]] = set()

	# 1. Affected Employees
	if notify_employees and affected_employees:
		for emp_id in sorted(set(affected_employees)):
			contact = _resolve_employee_contact(emp_id)
			if not contact:
				continue
			if contact["user"] and contact["user"] in excluded:
				summary["skipped"] += 1
				continue

			for ch in channels:
				dedup_key = (f"EMP:{emp_id}", ch)
				if dedup_key in sent_user_channel:
					continue
				sent_user_channel.add(dedup_key)

				res = _create_log_and_deliver(
					notification_type=notification_type,
					channel=ch,
					recipient_type="Employee",
					recipient_user=contact["user"],
					recipient_email=contact["email"],
					employee=emp_id,
					calendar=calendar,
					holiday_row_uid=holiday_row_uid,
					holiday_name=holiday_name,
					holiday_date=holiday_date,
					subject=subject,
					message=message,
					triggered_by=actor,
					company=contact["company"],
					branch=contact["branch"],
				)
				summary["logs"].append(res["name"])
				summary["sent" if res["status"] == "Sent" else "failed"] += 1

	# 2. Relevant HR users (scoped strictly to company/branch, creator excluded)
	if notify_hr:
		hr_users = get_hr_users_for_scope(companies, branches)
		for user in hr_users:
			if user in excluded:
				summary["skipped"] += 1
				continue
			email = frappe.db.get_value("User", user, "email")
			for ch in channels:
				dedup_key = (f"HR:{user}", ch)
				if dedup_key in sent_user_channel:
					continue
				sent_user_channel.add(dedup_key)

				res = _create_log_and_deliver(
					notification_type=notification_type,
					channel=ch,
					recipient_type="HR User",
					recipient_user=user,
					recipient_email=email,
					employee=None,
					calendar=calendar,
					holiday_row_uid=holiday_row_uid,
					holiday_name=holiday_name,
					holiday_date=holiday_date,
					subject=subject,
					message=message,
					triggered_by=actor,
					company=companies[0] if len(companies) == 1 else None,
					branch=branches[0] if len(branches) == 1 else None,
				)
				summary["logs"].append(res["name"])
				summary["sent" if res["status"] == "Sent" else "failed"] += 1

	log_change(
		action="Notifications Dispatched",
		calendar=calendar,
		holiday_row_uid=holiday_row_uid,
		holiday_name=holiday_name,
		holiday_date=holiday_date,
		new_value={
			"notification_type": notification_type,
			"sent": summary["sent"],
			"failed": summary["failed"],
			"skipped": summary["skipped"],
		},
		company=companies[0] if len(companies) == 1 else None,
		branch=branches[0] if len(branches) == 1 else None,
	)
	return summary


def retry_failed_notifications(
	log_names: list[str] | None = None,
	calendar: str | None = None,
) -> dict:
	"""
	Retry ONLY failed deliveries. Never duplicates successful messages or recreates assignments.
	"""
	require_hm_permission("retry_notifications")

	filters: dict = {"status": "Failed"}
	if log_names:
		filters["name"] = ["in", log_names]
	if calendar:
		filters["calendar"] = calendar

	# Respect user's company/branch scope via get_list
	failed_logs = frappe.get_list(
		"Holiday Notification Log",
		filters=filters,
		pluck="name",
	)

	sent = 0
	failed = 0
	for name in failed_logs:
		log = frappe.get_doc("Holiday Notification Log", name)
		if log.status != "Failed":
			continue
		log.flags.hm_internal = True
		log.retry_count = (log.retry_count or 0) + 1
		try:
			if log.channel == "In-App":
				_send_in_app(log.recipient_user or "", log.subject, log.message, log.calendar)
			else:
				_send_email(log.recipient_email or "", log.subject, log.message, log.calendar)
			log.status = "Sent"
			log.sent_on = now_datetime()
			log.error_details = ""
			sent += 1
		except Exception as exc:
			log.status = "Failed"
			log.error_details = str(exc)[:1000]
			failed += 1
		log.save(ignore_permissions=True)

	log_change(
		action="Notification Retry",
		calendar=calendar,
		new_value={"attempted": len(failed_logs), "sent": sent, "failed": failed},
	)
	return {"attempted": len(failed_logs), "sent": sent, "failed": failed}
