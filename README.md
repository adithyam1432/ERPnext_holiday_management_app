# Holiday Management for ERPNext v16

A production-ready custom Frappe Framework application for managing company, branch, and department holiday calendars with ERPNext v16 & HRMS v16 integration.

## Key Features

- **Dedicated App Icon & Clean HR Workspace:** Dashboard, Calendar Rules, Holiday Calendars, Create Calendar, Reports, History, Settings.
- **Guided 5-Step Calendar Creation:** Create Manually (with searchable Branch & Department dropdowns) or Copy Previous Year (automatically updates holiday dates to the target year while keeping the calendar in Draft for review).
- **Standard Holiday List Reuse & Linked Auto-Sync:** Load from existing ERPNext `Holiday List` records or add a new one directly in Step 3. Editing a linked `Holiday List` prompts HR with all connected calendars and automatically syncs changes (preserving past-dated holidays on Approved calendars and extra manually added holidays).
- **Calendar Rules & Conflict Detection:** Maps Company, Branch, and Department to standard `Holiday List` records using Most Specific Match priority (`Company + Branch + Department` → `Company + Branch` or `Company + Department` → `Company`). Equal specificity stops with a clear configuration error.
- **Manual Holiday List Protection:** Employees with existing manual `Holiday List Assignment` records are automatically skipped and flagged during Review Employees until HR manually opts them in with a reason.
- **Silent Employee Lifecycle Sync:** Automatically handles new hires, resignations, department changes, and branch transfers (`Employee Transfer.transfer_date` when today/future; backdated transfers skipped and logged) without sending notifications.
- **Direct Editing on Approved Calendars:** Future holidays can be edited, deactivated, or deleted with immediate employee sync and audit logging. Past holiday dates are locked to protect attendance and payroll history.
- **Centralized Notifications:** Independent Employee/HR and In-App/Email toggles, fixed English templates, creator excluded, email fallback to in-app, and Retry Failed Notifications.
- **HR Overview Report & Excel Export:** Holiday-wise counts with clickable employee drill-down, pagination, and backend Company/Branch permission enforcement.
- **Immutable Audit Trail:** Records all calendar, holiday, exception, assignment, sync, and notification events.

## Requirements

- Frappe `16.x`
- ERPNext `16.x`
- HRMS `16.x`
- Python `>=3.10`
- `openpyxl>=3.1.0`

## Installation

```bash
cd <your-frappe-bench>

# 1. Fetch the app from GitHub
bench get-app https://github.com/adithyam1432/ERPnext_holiday_management_app.git

# 2. Install on your ERPNext v16 site
bench --site <your-site> install-app holiday_management
bench --site <your-site> migrate
bench build --app holiday_management
bench --site <your-site> clear-cache
```

## Running Automated Tests

```bash
bench --site <your-site> run-tests --app holiday_management
```

## Backup & Rollback Plan

1. **Before Installing/Migrating on Production:**
   ```bash
   bench --site <your-site> backup --with-files
   ```
2. **Rollback (if needed):**
   - Uninstall app: `bench --site <your-site> uninstall-app holiday_management`
   - Restore backup if database restoration is required:
     `bench --site <your-site> restore <path-to-sql.gz>`
   - Note: Original ERPNext `Holiday List` records and non-managed `Holiday List Assignment` records are never modified or deleted by this app.

## Documentation

- [Integration & Architecture Guide](docs/ARCHITECTURE.md)
- [Administrator Guide](docs/ADMIN_GUIDE.md)
- [HR User Guide](docs/HR_USER_GUIDE.md)
