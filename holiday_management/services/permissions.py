# Copyright (c) 2026, Holiday Management Team and contributors
# For license information, please see license.txt

from __future__ import annotations

import frappe
from frappe import _

PERMISSION_FIELDS = {
	"create": "can_create",
	"edit": "can_edit",
	"approve": "can_approve",
	"delete": "can_delete",
	"import_excel": "can_import_excel",
	"copy_calendar": "can_copy_calendar",
	"preview": "can_preview",
	"modify_preview": "can_modify_preview",
	"view_reports": "can_view_reports",
	"export_excel": "can_export_excel",
	"view_history": "can_view_history",
	"view_notification_history": "can_view_notification_history",
	"retry_notifications": "can_retry_notifications",
}


def is_admin(user: str | None = None) -> bool:
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	return "System Manager" in frappe.get_roles(user)


def get_hm_permissions_for_user(user: str | None = None) -> dict[str, bool]:
	"""Compute effective configurable permissions for the given user across all their roles."""
	user = user or frappe.session.user
	if user == "Administrator":
		return {k: True for k in PERMISSION_FIELDS}

	user_roles = set(frappe.get_roles(user))
	result = {k: False for k in PERMISSION_FIELDS}

	if not frappe.db.exists("DocType", "Holiday Management Settings"):
		if "System Manager" in user_roles:
			return {k: True for k in PERMISSION_FIELDS}
		return result

	settings = frappe.get_single("Holiday Management Settings")
	for row in settings.role_permissions:
		if row.role in user_roles:
			for action_key, fieldname in PERMISSION_FIELDS.items():
				if row.get(fieldname):
					result[action_key] = True

	return result


def has_hm_permission(action: str, user: str | None = None) -> bool:
	if action not in PERMISSION_FIELDS:
		return False
	perms = get_hm_permissions_for_user(user)
	return bool(perms.get(action))


def require_hm_permission(action: str, user: str | None = None) -> None:
	if not has_hm_permission(action, user):
		label = action.replace("_", " ").title()
		frappe.throw(
			_("You do not have permission to perform this action ({0}).").format(label),
			frappe.PermissionError,
		)


def get_user_scope(user: str | None = None) -> dict[str, list[str] | None]:
	"""
	Return allowed Companies and Branches from Frappe User Permission records.
	A value of None means unrestricted (no User Permission configured for that dimension).
	"""
	user = user or frappe.session.user
	if user == "Administrator" or "System Manager" in frappe.get_roles(user):
		return {"companies": None, "branches": None}

	perms = frappe.get_all(
		"User Permission",
		filters={"user": user, "allow": ["in", ["Company", "Branch"]]},
		fields=["allow", "for_value"],
	)
	companies = sorted({p.for_value for p in perms if p.allow == "Company" and p.for_value})
	branches = sorted({p.for_value for p in perms if p.allow == "Branch" and p.for_value})

	return {
		"companies": companies if companies else None,
		"branches": branches if branches else None,
	}


def assert_company_branch_access(
	companies: list[str] | None = None,
	branches: list[str] | None = None,
	user: str | None = None,
) -> None:
	"""Verify that the user can access all specified companies/branches."""
	scope = get_user_scope(user)
	allowed_companies = scope["companies"]
	allowed_branches = scope["branches"]

	if allowed_companies is not None and companies:
		disallowed = [c for c in companies if c and c not in allowed_companies]
		if disallowed:
			frappe.throw(
				_("You do not have access to company: {0}.").format(", ".join(disallowed)),
				frappe.PermissionError,
			)

	if allowed_branches is not None and branches:
		disallowed = [b for b in branches if b and b not in allowed_branches]
		if disallowed:
			frappe.throw(
				_("You do not have access to branch: {0}.").format(", ".join(disallowed)),
				frappe.PermissionError,
			)


def _sql_in(values: list[str]) -> str:
	return ", ".join(frappe.db.escape(v) for v in values)


def get_calendar_permission_query_conditions(user: str | None = None) -> str:
	user = user or frappe.session.user
	if not has_any_hm_access(user):
		return "1=0"

	scope = get_user_scope(user)
	clauses = []
	if scope["companies"] is not None:
		comp_list = _sql_in(scope["companies"])
		clauses.append(
			f"EXISTS (SELECT 1 FROM `tabHoliday Management Calendar Company` hmcc "
			f"WHERE hmcc.parent = `tabHoliday Management Calendar`.name AND hmcc.company IN ({comp_list}))"
		)
	if scope["branches"] is not None:
		br_list = _sql_in(scope["branches"])
		clauses.append(
			f"("
			f"NOT EXISTS (SELECT 1 FROM `tabHoliday Management Calendar Branch` hmcb "
			f"WHERE hmcb.parent = `tabHoliday Management Calendar`.name) "
			f"OR EXISTS (SELECT 1 FROM `tabHoliday Management Calendar Branch` hmcb "
			f"WHERE hmcb.parent = `tabHoliday Management Calendar`.name AND hmcb.branch IN ({br_list}))"
			f")"
		)
	return " AND ".join(clauses)


def has_any_hm_access(user: str | None = None) -> bool:
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	perms = get_hm_permissions_for_user(user)
	return any(perms.values())


def has_calendar_permission(doc, ptype: str = "read", user: str | None = None) -> bool:
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	if not has_any_hm_access(user):
		return False

	# Map Frappe ptype to configurable matrix where applicable
	if ptype == "create" and not has_hm_permission("create", user):
		return False
	if ptype == "write" and not (
		has_hm_permission("edit", user) or has_hm_permission("approve", user)
	):
		return False
	if ptype == "delete" and not has_hm_permission("delete", user):
		return False

	scope = get_user_scope(user)
	doc_companies = [r.company for r in (doc.get("companies") or []) if r.company]
	doc_branches = [r.branch for r in (doc.get("branches") or []) if r.branch]

	if scope["companies"] is not None and doc_companies:
		if not any(c in scope["companies"] for c in doc_companies):
			return False

	if scope["branches"] is not None and doc_branches:
		if not any(b in scope["branches"] for b in doc_branches):
			return False

	return True


def _scoped_table_condition(table: str, user: str | None = None) -> str:
	scope = get_user_scope(user)
	clauses = []
	if scope["companies"] is not None:
		clauses.append(f"(`{table}`.company IN ({_sql_in(scope['companies'])}) OR `{table}`.company IS NULL OR `{table}`.company = '')")
	if scope["branches"] is not None:
		clauses.append(f"(`{table}`.branch IN ({_sql_in(scope['branches'])}) OR `{table}`.branch IS NULL OR `{table}`.branch = '')")
	return " AND ".join(clauses)


def get_calendar_rule_permission_query_conditions(user: str | None = None) -> str:
	user = user or frappe.session.user
	if not has_any_hm_access(user):
		return "1=0"
	return _scoped_table_condition("tabHoliday Calendar Rule", user)


def get_assignment_record_permission_query_conditions(user: str | None = None) -> str:
	user = user or frappe.session.user
	if not has_any_hm_access(user):
		return "1=0"
	return _scoped_table_condition("tabHoliday Assignment Record", user)


def get_change_history_permission_query_conditions(user: str | None = None) -> str:
	user = user or frappe.session.user
	if not has_hm_permission("view_history", user):
		return "1=0"
	return _scoped_table_condition("tabHoliday Change History", user)


def get_notification_log_permission_query_conditions(user: str | None = None) -> str:
	user = user or frappe.session.user
	if not has_hm_permission("view_notification_history", user):
		return "1=0"
	return _scoped_table_condition("tabHoliday Notification Log", user)


def get_preview_permission_query_conditions(user: str | None = None) -> str:
	user = user or frappe.session.user
	if not (has_hm_permission("preview", user) or has_hm_permission("approve", user)):
		return "1=0"
	cal_cond = get_calendar_permission_query_conditions(user)
	if not cal_cond:
		return ""
	return (
		f"`tabHoliday Assignment Preview`.calendar IN "
		f"(SELECT name FROM `tabHoliday Management Calendar` WHERE {cal_cond})"
	)


def get_import_log_permission_query_conditions(user: str | None = None) -> str:
	user = user or frappe.session.user
	if not has_hm_permission("import_excel", user) and not is_admin(user):
		return "1=0"
	if is_admin(user) or "HR Manager" in frappe.get_roles(user):
		return ""
	return f"`tabHoliday Import Log`.imported_by = {frappe.db.escape(user)}"


def has_scoped_doc_permission(doc, ptype: str = "read", user: str | None = None) -> bool:
	user = user or frappe.session.user
	if user == "Administrator":
		return True

	if doc.doctype == "Holiday Change History" and not has_hm_permission("view_history", user):
		return False
	if doc.doctype == "Holiday Notification Log" and not has_hm_permission(
		"view_notification_history", user
	):
		return False
	if doc.doctype == "Holiday Assignment Record" and not has_any_hm_access(user):
		return False
	if doc.doctype == "Holiday Calendar Rule" and not has_any_hm_access(user):
		return False

	scope = get_user_scope(user)
	if scope["companies"] is not None and doc.get("company"):
		if doc.company not in scope["companies"]:
			return False
	if scope["branches"] is not None and doc.get("branch"):
		if doc.branch not in scope["branches"]:
			return False
	return True


def has_preview_permission(doc, ptype: str = "read", user: str | None = None) -> bool:
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	if ptype in ("write", "create") and not (
		has_hm_permission("preview", user) or has_hm_permission("modify_preview", user)
	):
		return False
	if not (has_hm_permission("preview", user) or has_hm_permission("approve", user)):
		return False
	if doc.get("calendar"):
		cal = frappe.get_doc("Holiday Management Calendar", doc.calendar)
		return has_calendar_permission(cal, "read", user)
	return True


def has_import_log_permission(doc, ptype: str = "read", user: str | None = None) -> bool:
	user = user or frappe.session.user
	if is_admin(user) or "HR Manager" in frappe.get_roles(user):
		return True
	if not has_hm_permission("import_excel", user):
		return False
	return doc.get("imported_by") == user


def get_hr_users_for_scope(companies: list[str], branches: list[str]) -> list[str]:
	"""
	Return enabled HR Users / HR Managers who have access to the given companies/branches.
	Uses ERPNext User Permission records strictly.
	"""
	hr_roles = frappe.db.sql(
		"""
		SELECT DISTINCT parent
		FROM `tabHas Role`
		WHERE parenttype = 'User'
		  AND role IN ('HR User', 'HR Manager')
		""",
		as_list=True,
	)
	candidate_users = [r[0] for r in hr_roles if r[0] and r[0] not in ("Guest", "Administrator")]
	if not candidate_users:
		return []

	enabled_users = frappe.get_all(
		"User",
		filters={"name": ["in", candidate_users], "enabled": 1},
		pluck="name",
	)

	result = []
	for user in enabled_users:
		scope = get_user_scope(user)
		comp_ok = (
			scope["companies"] is None
			or not companies
			or any(c in scope["companies"] for c in companies)
		)
		br_ok = (
			scope["branches"] is None
			or not branches
			or any(b in scope["branches"] for b in branches)
		)
		if comp_ok and br_ok:
			result.append(user)

	return sorted(set(result))
