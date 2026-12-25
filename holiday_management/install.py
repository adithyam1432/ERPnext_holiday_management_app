# Copyright (c) 2026, Holiday Management Team and contributors
# For license information, please see license.txt

from __future__ import annotations

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

DEFAULT_HOLIDAY_TYPES = [
	{
		"holiday_type_name": "Public Holiday",
		"description": "Official national or state public holiday",
		"color": "#1d4ed8",
		"is_active": 1,
	},
	{
		"holiday_type_name": "Festival Holiday",
		"description": "Cultural or festival holiday",
		"color": "#7c3aed",
		"is_active": 1,
	},
	{
		"holiday_type_name": "Company Holiday",
		"description": "Common holiday observed across the company",
		"color": "#0f766e",
		"is_active": 1,
	},
	{
		"holiday_type_name": "Branch Holiday",
		"description": "Holiday specific to one or more branches",
		"color": "#b45309",
		"is_active": 1,
	},
	{
		"holiday_type_name": "Department Holiday",
		"description": "Holiday specific to one or more departments",
		"color": "#be123c",
		"is_active": 1,
	},
	{
		"holiday_type_name": "Optional Holiday",
		"description": "Optional or restricted holiday",
		"color": "#475569",
		"is_active": 1,
	},
]

DEFAULT_ROLE_PERMISSIONS = [
	{
		"role": "System Manager",
		"can_create": 1,
		"can_edit": 1,
		"can_approve": 1,
		"can_delete": 1,
		"can_import_excel": 1,
		"can_copy_calendar": 1,
		"can_preview": 1,
		"can_modify_preview": 1,
		"can_view_reports": 1,
		"can_export_excel": 1,
		"can_view_history": 1,
		"can_view_notification_history": 1,
		"can_retry_notifications": 1,
	},
	{
		"role": "HR Manager",
		"can_create": 1,
		"can_edit": 1,
		"can_approve": 1,
		"can_delete": 1,
		"can_import_excel": 1,
		"can_copy_calendar": 1,
		"can_preview": 1,
		"can_modify_preview": 1,
		"can_view_reports": 1,
		"can_export_excel": 1,
		"can_view_history": 1,
		"can_view_notification_history": 1,
		"can_retry_notifications": 1,
	},
	{
		"role": "HR User",
		"can_create": 1,
		"can_edit": 1,
		"can_approve": 0,
		"can_delete": 0,
		"can_import_excel": 1,
		"can_copy_calendar": 1,
		"can_preview": 1,
		"can_modify_preview": 0,
		"can_view_reports": 1,
		"can_export_excel": 0,
		"can_view_history": 0,
		"can_view_notification_history": 0,
		"can_retry_notifications": 0,
	},
]


def get_custom_fields() -> dict:
	return {
		"Holiday List": [
			{
				"fieldname": "custom_hm_managed",
				"label": "Managed by Holiday Management",
				"fieldtype": "Check",
				"default": "0",
				"read_only": 1,
				"insert_after": "is_half_day",
				"description": "Automatically created and managed by the Holiday Management app.",
			},
			{
				"fieldname": "custom_hm_source_hash",
				"label": "Holiday Management Source Hash",
				"fieldtype": "Data",
				"read_only": 1,
				"hidden": 1,
				"insert_after": "custom_hm_managed",
			},
		],
		"Holiday List Assignment": [
			{
				"fieldname": "custom_hm_managed",
				"label": "Managed by Holiday Management",
				"fieldtype": "Check",
				"default": "0",
				"read_only": 1,
				"insert_after": "from_date",
				"description": "Automatically created and managed by the Holiday Management app.",
			},
			{
				"fieldname": "custom_hm_calendar",
				"label": "Source Holiday Calendar",
				"fieldtype": "Link",
				"options": "Holiday Management Calendar",
				"read_only": 1,
				"insert_after": "custom_hm_managed",
			},
		],
		"Holiday": [
			{
				"fieldname": "custom_hm_managed",
				"label": "Managed by Holiday Management",
				"fieldtype": "Check",
				"default": "0",
				"read_only": 1,
				"insert_after": "is_half_day",
			},
		],
		"Branch": [
			{
				"fieldname": "custom_company",
				"label": "Company",
				"fieldtype": "Link",
				"options": "Company",
				"insert_after": "branch",
				"description": "Company this branch belongs to (used for cascading Company → Branch suggestions).",
			},
			{
				"fieldname": "custom_departments",
				"label": "Departments in This Branch",
				"fieldtype": "Table",
				"options": "Branch Department Mapping",
				"insert_after": "custom_company",
				"description": "Departments available in this branch (used for cascading Branch → Department suggestions).",
			},
		],
	}


def after_install() -> None:
	setup_all()


def after_migrate() -> None:
	setup_all()


def setup_all(include_indexes: bool = True) -> None:
	create_custom_fields(get_custom_fields(), update=True)
	seed_holiday_types()
	seed_settings()
	if include_indexes:
		ensure_indexes()


def seed_holiday_types() -> None:
	if not frappe.db.exists("DocType", "Holiday Type"):
		return
	for item in DEFAULT_HOLIDAY_TYPES:
		if not frappe.db.exists("Holiday Type", item["holiday_type_name"]):
			doc = frappe.new_doc("Holiday Type")
			doc.update(item)
			doc.insert(ignore_permissions=True)


def seed_settings() -> None:
	if not frappe.db.exists("DocType", "Holiday Management Settings"):
		return
	settings = frappe.get_single("Holiday Management Settings")
	changed = False

	if not settings.role_permissions:
		for perm in DEFAULT_ROLE_PERMISSIONS:
			if frappe.db.exists("Role", perm["role"]):
				settings.append("role_permissions", perm)
				changed = True

	if not settings.precedence_configured and not settings.precedence_order:
		settings.precedence_configured = 1
		settings.precedence_order = "Most Specific Match"
		changed = True

	if settings.large_import_threshold is None or settings.large_import_threshold <= 0:
		settings.large_import_threshold = 200
		changed = True

	if changed:
		settings.save(ignore_permissions=True)


def ensure_indexes() -> None:
	"""Create composite indexes for fast filtering and duplicate prevention."""
	index_specs = [
		(
			"Holiday Assignment Record",
			["employee", "holiday_date", "status"],
			"hm_emp_date_status_idx",
		),
		(
			"Holiday Assignment Record",
			["calendar", "holiday_row_uid", "status"],
			"hm_cal_uid_status_idx",
		),
		(
			"Holiday Assignment Record",
			["status", "company", "branch", "holiday_date"],
			"hm_report_filter_idx",
		),
		(
			"Holiday Notification Log",
			["status", "channel", "calendar"],
			"hm_notif_status_chan_idx",
		),
		(
			"Holiday Change History",
			["calendar", "timestamp"],
			"hm_hist_cal_ts_idx",
		),
	]
	for doctype, fields, index_name in index_specs:
		if not frappe.db.table_exists(doctype):
			continue
		frappe.db.add_index(doctype, fields, index_name=index_name)
