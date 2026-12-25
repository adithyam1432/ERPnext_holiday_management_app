# Copyright (c) 2026, Holiday Management Team and contributors
# For license information, please see license.txt

from __future__ import annotations

import hashlib
import io
import json
import uuid
from datetime import date, datetime

import frappe
from frappe import _
from frappe.utils import getdate, now_datetime
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from holiday_management.services.audit import log_change
from holiday_management.services.permissions import (
	assert_company_branch_access,
	get_user_scope,
	require_hm_permission,
)

REQUIRED_COLUMNS = [
	"Holiday Name",
	"Holiday Date",
	"Description",
	"Holiday Type",
	"Duration",
	"Holiday Status",
	"Company",
	"Branch",
	"Department",
]


def generate_template_bytes() -> bytes:
	"""Generate a clean downloadable Excel import template with instructions."""
	wb = Workbook()
	ws = wb.active
	ws.title = "Holidays"

	header_fill = PatternFill(start_color="1D4ED8", end_color="1D4ED8", fill_type="solid")
	header_font = Font(bold=True, color="FFFFFF")

	for col_idx, col_name in enumerate(REQUIRED_COLUMNS, start=1):
		cell = ws.cell(row=1, column=col_idx, value=col_name)
		cell.fill = header_fill
		cell.font = header_font
		ws.column_dimensions[cell.column_letter].width = 22

	sample_year = getdate().year
	ws.append([
		"New Year's Day",
		f"{sample_year}-01-01",
		"Annual New Year celebration",
		"Public Holiday",
		"Full-day",
		"Active",
		"",
		"",
		"",
	])

	info = wb.create_sheet("Instructions")
	info.append(["Column", "Required", "Accepted Values / Notes"])
	info.append(["Holiday Name", "Yes", "Text, e.g., Independence Day"])
	info.append(["Holiday Date", "Yes", "YYYY-MM-DD format matching target calendar year"])
	info.append(["Description", "No", "Short description of the holiday"])
	info.append(["Holiday Type", "Yes", "Must match an active Holiday Type in Settings"])
	info.append(["Duration", "Yes", "Full-day or Half-day"])
	info.append(["Holiday Status", "Yes", "Active or Inactive"])
	info.append(["Company", "Yes", "Must match an existing ERPNext Company"])
	info.append(["Branch", "No", "Optional: must match an existing ERPNext Branch"])
	info.append(["Department", "No", "Optional: must match an existing Department in that Company"])
	info.column_dimensions["A"].width = 20
	info.column_dimensions["B"].width = 12
	info.column_dimensions["C"].width = 58

	buf = io.BytesIO()
	wb.save(buf)
	return buf.getvalue()


def generate_error_report_bytes(errors: list[dict]) -> bytes:
	"""Generate downloadable Excel validation error report."""
	wb = Workbook()
	ws = wb.active
	ws.title = "Validation Errors"

	headers = ["Row Number", "Holiday Name", "Holiday Date", "Errors"]
	header_fill = PatternFill(start_color="B91C1C", end_color="B91C1C", fill_type="solid")
	header_font = Font(bold=True, color="FFFFFF")

	for idx, h in enumerate(headers, start=1):
		c = ws.cell(row=1, column=idx, value=h)
		c.fill = header_fill
		c.font = header_font
		ws.column_dimensions[c.column_letter].width = 20 if idx < 4 else 65

	for err in errors:
		ws.append([
			err.get("row_number"),
			err.get("holiday_name") or "",
			err.get("holiday_date") or "",
			"; ".join(err.get("errors") or []),
		])

	buf = io.BytesIO()
	wb.save(buf)
	return buf.getvalue()


def _parse_excel_date(value) -> tuple[str | None, str | None]:
	if value is None or str(value).strip() == "":
		return None, "Holiday Date is missing."
	if isinstance(value, (datetime, date)):
		return value.strftime("%Y-%m-%d"), None
	raw = str(value).strip()
	for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
		try:
			dt = datetime.strptime(raw, fmt).date()
			return dt.strftime("%Y-%m-%d"), None
		except ValueError:
			continue
	return None, f"Invalid date format '{raw}'. Use YYYY-MM-DD."


def validate_excel_upload(file_bytes: bytes, file_name: str, target_year: int) -> dict:
	"""
	Parse and validate EVERY row of an uploaded Excel file on the backend.
	Creates a Holiday Import Log with a unique import_batch_id for idempotent confirmation.
	"""
	require_hm_permission("import_excel")
	target_year = int(target_year)

	file_hash = hashlib.sha256(file_bytes).hexdigest()
	try:
		wb = load_workbook(io.BytesIO(file_bytes), data_only=True)
	except Exception as exc:
		frappe.throw(_("Could not read Excel file. Please upload a valid .xlsx file. Details: {0}").format(exc))

	ws = wb.active
	header_row = [str(c.value).strip() if c.value is not None else "" for c in ws[1]]
	missing_cols = [c for c in REQUIRED_COLUMNS if c not in header_row]
	if missing_cols:
		frappe.throw(
			_("Excel file is missing required column(s): {0}").format(", ".join(missing_cols))
		)

	col_index = {name: header_row.index(name) for name in REQUIRED_COLUMNS}
	scope = get_user_scope()

	known_companies = set(frappe.get_all("Company", pluck="name"))
	known_branches = set(frappe.get_all("Branch", pluck="name"))
	dept_rows = frappe.get_all("Department", fields=["name", "company"])
	known_departments = {d.name: d.company for d in dept_rows}
	known_types = set(frappe.get_all("Holiday Type", filters={"is_active": 1}, pluck="name"))

	valid_records: list[dict] = []
	invalid_records: list[dict] = []
	seen_keys: set[tuple] = set()

	for row_idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
		# Skip completely blank rows
		if not any(cell is not None and str(cell).strip() != "" for cell in row):
			continue

		def val(col: str) -> str:
			raw = row[col_index[col]]
			return str(raw).strip() if raw is not None else ""

		raw_date = row[col_index["Holiday Date"]]
		holiday_name = val("Holiday Name")
		description = val("Description")
		holiday_type = val("Holiday Type")
		duration = val("Duration")
		status = val("Holiday Status")
		company = val("Company")
		branch = val("Branch")
		department = val("Department")

		errors: list[str] = []

		if not holiday_name:
			errors.append("Holiday Name is missing.")

		parsed_date, date_err = _parse_excel_date(raw_date)
		if date_err:
			errors.append(date_err)
		elif parsed_date and getdate(parsed_date).year != target_year:
			errors.append(f"Date {parsed_date} does not match target year {target_year}.")

		if not holiday_type:
			errors.append("Holiday Type is missing.")
		elif holiday_type not in known_types:
			errors.append(f"Unknown or inactive Holiday Type '{holiday_type}'.")

		if not duration:
			errors.append("Duration is missing.")
		elif duration not in ("Full-day", "Half-day"):
			errors.append(f"Invalid Duration '{duration}'. Must be 'Full-day' or 'Half-day'.")

		if not status:
			errors.append("Holiday Status is missing.")
		elif status not in ("Active", "Inactive"):
			errors.append(f"Invalid Holiday Status '{status}'. Must be 'Active' or 'Inactive'.")

		if not company:
			errors.append("Company is missing.")
		elif company not in known_companies:
			errors.append(f"Unknown Company '{company}'.")
		elif scope["companies"] is not None and company not in scope["companies"]:
			errors.append(f"You do not have access to Company '{company}'.")

		if branch:
			if branch not in known_branches:
				errors.append(f"Unknown Branch '{branch}'.")
			elif scope["branches"] is not None and branch not in scope["branches"]:
				errors.append(f"You do not have access to Branch '{branch}'.")

		if department:
			if department not in known_departments:
				errors.append(f"Unknown Department '{department}'.")
			elif company and known_departments[department] and known_departments[department] != company:
				errors.append(
					f"Department '{department}' belongs to company '{known_departments[department]}', not '{company}'."
				)

		if not errors:
			dup_key = (parsed_date, holiday_name.lower(), company, branch, department)
			if dup_key in seen_keys:
				errors.append("Duplicate row found in uploaded file.")
			else:
				seen_keys.add(dup_key)

		record = {
			"row_number": row_idx,
			"holiday_name": holiday_name,
			"holiday_date": parsed_date or (str(raw_date).strip() if raw_date is not None else ""),
			"description": description,
			"holiday_type": holiday_type,
			"duration": duration,
			"status": status,
			"company": company,
			"branch": branch,
			"department": department,
		}

		if errors:
			record["errors"] = errors
			invalid_records.append(record)
		else:
			valid_records.append(record)

	batch_id = f"HMIMP-{uuid.uuid4().hex[:12].upper()}"
	log = frappe.new_doc("Holiday Import Log")
	log.import_batch_id = batch_id
	log.file_name = file_name
	log.file_hash = file_hash
	log.status = "Validated"
	log.total_rows = len(valid_records) + len(invalid_records)
	log.valid_rows = len(valid_records)
	log.invalid_rows = len(invalid_records)
	log.imported_by = frappe.session.user
	log.imported_on = now_datetime()
	log.payload_json = json.dumps(
		{"target_year": target_year, "valid_records": valid_records},
		default=str,
	)
	log.error_report_json = json.dumps(invalid_records, default=str)
	log.insert(ignore_permissions=True)

	return {
		"import_batch_id": batch_id,
		"file_name": file_name,
		"target_year": target_year,
		"total_rows": log.total_rows,
		"valid_count": log.valid_rows,
		"invalid_count": log.invalid_rows,
		"valid_records": valid_records,
		"invalid_records": invalid_records,
	}


def confirm_excel_import(
	import_batch_id: str,
	calendar_name: str,
	target_year: int | None = None,
	description: str = "",
) -> dict:
	"""
	Idempotently import confirmed valid rows from a validated batch into a NEW Draft calendar.
	- Prevents duplicate imports when refreshed or retried.
	- Enqueues background processing for large imports exceeding settings.large_import_threshold.
	"""
	require_hm_permission("import_excel")
	if not frappe.db.exists("Holiday Import Log", import_batch_id):
		frappe.throw(_("Import batch {0} not found.").format(import_batch_id))

	log = frappe.get_doc("Holiday Import Log", import_batch_id)
	if log.status == "Imported" and log.calendar:
		return {
			"status": "already_imported",
			"calendar": log.calendar,
			"message": _("This import batch was already imported."),
		}
	if log.status == "Queued":
		return {
			"status": "queued",
			"calendar": log.calendar,
			"message": _("This import is already running in the background."),
		}

	# Secondary idempotency check against existing calendar import_batch_id
	existing_cal = frappe.db.get_value(
		"Holiday Management Calendar", {"import_batch_id": import_batch_id}, "name"
	)
	if existing_cal:
		log.status = "Imported"
		log.calendar = existing_cal
		log.save(ignore_permissions=True)
		return {"status": "already_imported", "calendar": existing_cal}

	payload = json.loads(log.payload_json or "{}")
	valid_records = payload.get("valid_records") or []
	year = int(target_year or payload.get("target_year") or getdate().year)

	if not valid_records:
		frappe.throw(_("There are no valid rows to import."))

	companies = sorted({r["company"] for r in valid_records if r.get("company")})
	branches = sorted({r["branch"] for r in valid_records if r.get("branch")})
	assert_company_branch_access(companies, branches)

	threshold = frappe.db.get_single_value("Holiday Management Settings", "large_import_threshold") or 200
	if len(valid_records) > int(threshold):
		log.status = "Queued"
		log.save(ignore_permissions=True)
		frappe.enqueue(
			"holiday_management.services.excel_service._execute_import_job",
			queue="default",
			import_batch_id=import_batch_id,
			calendar_name=calendar_name,
			target_year=year,
			description=description,
			user=frappe.session.user,
		)
		return {
			"status": "queued",
			"import_batch_id": import_batch_id,
			"message": _("Large import ({0} rows) queued in the background.").format(len(valid_records)),
		}

	cal_name = _execute_import_job(
		import_batch_id=import_batch_id,
		calendar_name=calendar_name,
		target_year=year,
		description=description,
		user=frappe.session.user,
	)
	return {"status": "imported", "calendar": cal_name, "imported_count": len(valid_records)}


def _execute_import_job(
	import_batch_id: str,
	calendar_name: str,
	target_year: int,
	description: str = "",
	user: str | None = None,
) -> str:
	existing_cal = frappe.db.get_value(
		"Holiday Management Calendar", {"import_batch_id": import_batch_id}, "name"
	)
	if existing_cal:
		return existing_cal

	log = frappe.get_doc("Holiday Import Log", import_batch_id)
	payload = json.loads(log.payload_json or "{}")
	valid_records = payload.get("valid_records") or []

	companies = sorted({r["company"] for r in valid_records if r.get("company")})
	branches_map = {}
	depts_map = {}
	for r in valid_records:
		if r.get("branch"):
			branches_map[r["branch"]] = r.get("company")
		if r.get("department"):
			depts_map[r["department"]] = r.get("company")

	cal = frappe.new_doc("Holiday Management Calendar")
	cal.calendar_name = calendar_name.strip()
	cal.calendar_year = int(target_year)
	cal.description = description
	cal.status = "Draft"
	cal.import_batch_id = import_batch_id

	for c in companies:
		cal.append("companies", {"company": c})
	for br, comp in sorted(branches_map.items()):
		cal.append("branches", {"branch": br, "company": comp})
	for dept, comp in sorted(depts_map.items()):
		cal.append("departments", {"department": dept, "company": comp})

	for r in valid_records:
		cal.append(
			"holidays",
			{
				"holiday_name": r["holiday_name"],
				"holiday_date": r["holiday_date"],
				"description": r.get("description") or "",
				"holiday_type": r["holiday_type"],
				"duration": r["duration"],
				"status": r["status"],
				"company": r.get("company") or None,
				"branch": r.get("branch") or None,
				"department": r.get("department") or None,
			},
		)

	cal.insert(ignore_permissions=True)
	log.status = "Imported"
	log.calendar = cal.name
	log.save(ignore_permissions=True)

	log_change(
		action="Excel Imported into Draft",
		calendar=cal.name,
		new_value={
			"import_batch_id": import_batch_id,
			"file_name": log.file_name,
			"imported_rows": len(valid_records),
		},
		user=user or frappe.session.user,
		company=companies[0] if len(companies) == 1 else None,
	)
	return cal.name


def export_hr_overview_bytes(rows: list[dict]) -> bytes:
	"""Export HR Overview report rows into an Excel file."""
	wb = Workbook()
	ws = wb.active
	ws.title = "Holiday Overview"

	headers = [
		"Holiday Name",
		"Holiday Date",
		"Holiday Type",
		"Duration",
		"Company",
		"Branch",
		"Employee Count",
	]
	header_fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
	header_font = Font(bold=True, color="FFFFFF")

	for idx, h in enumerate(headers, start=1):
		c = ws.cell(row=1, column=idx, value=h)
		c.fill = header_fill
		c.font = header_font
		ws.column_dimensions[c.column_letter].width = 22

	for r in rows:
		ws.append([
			r.get("holiday_name"),
			r.get("holiday_date"),
			r.get("holiday_type"),
			r.get("duration"),
			r.get("company"),
			r.get("branch") or "All Branches",
			r.get("employee_count"),
		])

	buf = io.BytesIO()
	wb.save(buf)
	return buf.getvalue()
