app_name = "holiday_management"
app_title = "Holiday Management"
app_publisher = "Holiday Management Team"
app_description = "Enterprise Holiday Management custom app for ERPNext v16"
app_email = "hr-admin@example.com"
app_license = "mit"
required_apps = ["frappe", "erpnext", "hrms"]
app_home = "/app/hm-dashboard"

add_to_apps_screen = [
	{
		"name": app_name,
		"logo": "/assets/holiday_management/images/holiday-management-logo.svg",
		"title": app_title,
		"route": app_home,
		"setup_wizard_text": "Manage company, branch, and department holidays effortlessly.",
		"has_permission": "holiday_management.services.permissions.has_any_hm_access",
		"sequence_id": 3,
	}
]

# Assets (versioned for clean cache invalidation)
app_include_css = ["/assets/holiday_management/css/holiday_management.css?v=22"]
app_include_js = ["/assets/holiday_management/js/holiday_management.js?v=22"]

# Extend standard Holiday List form non-invasively to return to Create Calendar wizard when launched from it
doctype_js = {
	"Holiday List": "public/js/holiday_list_return.js",
}

# Install / Migrate lifecycle hooks
after_install = "holiday_management.install.after_install"
after_migrate = "holiday_management.install.after_migrate"

# Document Events for silent employee lifecycle synchronization
doc_events = {
	"Employee": {
		"after_insert": "holiday_management.services.lifecycle_sync.on_employee_after_insert",
		"on_update": "holiday_management.services.lifecycle_sync.on_employee_on_update",
	},
	"Employee Transfer": {
		"on_submit": "holiday_management.services.lifecycle_sync.on_employee_transfer_submit",
	},
	"Holiday List": {
		"on_update": "holiday_management.services.lifecycle_sync.on_holiday_list_on_update",
	},
}

# Backend permission scoping (Company / Branch User Permissions)
permission_query_conditions = {
	"Holiday Calendar Rule": "holiday_management.services.permissions.get_calendar_rule_permission_query_conditions",
	"Holiday Management Calendar": "holiday_management.services.permissions.get_calendar_permission_query_conditions",
	"Holiday Assignment Record": "holiday_management.services.permissions.get_assignment_record_permission_query_conditions",
	"Holiday Change History": "holiday_management.services.permissions.get_change_history_permission_query_conditions",
	"Holiday Notification Log": "holiday_management.services.permissions.get_notification_log_permission_query_conditions",
	"Holiday Assignment Preview": "holiday_management.services.permissions.get_preview_permission_query_conditions",
	"Holiday Import Log": "holiday_management.services.permissions.get_import_log_permission_query_conditions",
}

has_permission = {
	"Holiday Calendar Rule": "holiday_management.services.permissions.has_scoped_doc_permission",
	"Holiday Management Calendar": "holiday_management.services.permissions.has_calendar_permission",
	"Holiday Assignment Record": "holiday_management.services.permissions.has_scoped_doc_permission",
	"Holiday Change History": "holiday_management.services.permissions.has_scoped_doc_permission",
	"Holiday Notification Log": "holiday_management.services.permissions.has_scoped_doc_permission",
	"Holiday Assignment Preview": "holiday_management.services.permissions.has_preview_permission",
	"Holiday Import Log": "holiday_management.services.permissions.has_import_log_permission",
}

# Ensure audit logs cannot be silently modified or deleted via global workflows
ignore_links_on_delete = [
	"Holiday Change History",
	"Holiday Notification Log",
	"Holiday Assignment Record",
	"Workflow Action",
]

# Export strict typing metadata compatible with ERPNext/HRMS v16 conventions
export_python_type_annotations = True
