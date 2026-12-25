# Architecture & ERPNext v16 Integration

## Reuse-First Strategy

| Requirement | Existing ERPNext/Frappe Module | Approach |
|---|---|---|
| Employees | `Employee` | Reused directly |
| Companies, Branches, Departments | `Company`, `Branch`, `Department` | Reused directly |
| Weekly Offs & Holidays | `Holiday List`, `Holiday` | Integrated via app-managed combined lists (`custom_hm_managed = 1`) |
| Employee Holiday Resolution | `Holiday List Assignment` | Integrated via `custom_hm_managed = 1` assignments |
| Transfer Events | `Employee Transfer`, `Employee` | Hooked via `doc_events` (zero core edits) |
| Access Scope | `User`, `Role`, `User Permission` | Reused & enforced server-side |
| In-App Notifications | `Notification Log` | Reused directly |
| Email Delivery | `frappe.sendmail` | Reused with in-app fallback |
| Background Jobs | `frappe.enqueue` | Reused for large Excel imports |

## How HRMS v16 Resolves Holidays

HRMS v16 hooks `employee_holiday_list = ["hrms.utils.holiday_list.get_holiday_list_for_employee"]`, which resolves holidays exclusively through submitted `Holiday List Assignment` documents ordered by `from_date`.

Because ERPNext `Holiday List` prohibits duplicate dates and only one assignment is active per employee per date:
1. Original non-managed `Holiday List` records are **never edited**.
2. When a calendar is approved, `assignment_engine.py` copies weekly offs from the employee's/company's baseline Holiday List and layers all non-conflicting active holidays from approved calendars into a deduplicated app-managed `Holiday List` (identified via `custom_hm_managed = 1` and `custom_hm_source_hash`).
3. The employee receives a submitted `Holiday List Assignment` flagged with `custom_hm_managed = 1` and linked to `custom_hm_calendar`.
4. Employees with an existing manual employee-level `Holiday List Assignment` are skipped automatically and flagged in Review Employees unless HR explicitly opts them in with a reason.

## Pending Configurable Rules / Future Options

- **Backdated Branch Transfers:** Currently skipped and logged in `Holiday Change History` for HR review.

## Verified HRMS v16 `Shift Type` Integration Check

Verified directly against installed `hrms/hr/doctype/shift_type/shift_type.py` (lines 311–316 and 402–404):

- If **`Shift Type.holiday_list` is set**, Auto Attendance **overrides** employee-level `Holiday List Assignment` records.
- Only when **`Shift Type.holiday_list` is blank** does Auto Attendance fall back to `get_holiday_list_for_employee` / `get_holiday_dates_between_range`.
- Holiday Management automatically checks and displays a **Shift Type Override Warning** on Dashboard, Calendar Rules, and Employee Lookup whenever any `Shift Type` has `holiday_list` set.

## Confirmed Rule Matching Priority (PDF 1 Aligned)

`Holiday Calendar Rule` resolves strictly to standard ERPNext `Holiday List` → standard `Holiday List Assignment` using:
1. `Company + Branch + Department` (Rank 3 — highest specificity)
2. `Company + Branch` **or** `Company + Department` (Rank 2 — equal medium specificity)
3. `Company` only (Rank 1 — lowest specificity)

If two active rules of equal specificity match the same employee and date, sync **stops** and reports a clear configuration error instead of choosing arbitrarily.
