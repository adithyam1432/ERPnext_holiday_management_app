# Copyright (c) 2026, Holiday Management Team and contributors
# For license information, please see license.txt

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import formatdate, getdate

MOST_SPECIFIC_RULE = "Most Specific Match"


def get_precedence_mode() -> str | None:
	"""Return configured Holiday Priority mode, or None if unconfigured."""
	if not frappe.db.exists("DocType", "Holiday Management Settings"):
		return MOST_SPECIFIC_RULE
	settings = frappe.get_single("Holiday Management Settings")
	if not settings.precedence_configured or not settings.precedence_order:
		return None
	return settings.precedence_order


def get_precedence_order() -> list[str] | None:
	"""Return legacy ordered precedence list when a linear order is configured."""
	if not frappe.db.exists("DocType", "Holiday Management Settings"):
		return None
	settings = frappe.get_single("Holiday Management Settings")
	return settings.get_precedence_list()


def get_specificity_scope(holiday_entry: dict) -> tuple[int, str]:
	"""
	Exact confirmed Rule Matching Priority:
	- Rank 3: Company + Branch + Department (most specific)
	- Rank 2: Company + Branch OR Company + Department (equal medium specificity)
	- Rank 1: Company only (least specific)
	"""
	has_branch = bool(holiday_entry.get("branch_scope_explicit") or holiday_entry.get("calendar_has_branches"))
	has_dept = bool(holiday_entry.get("dept_scope_explicit") or holiday_entry.get("calendar_has_departments"))

	if has_branch and has_dept:
		return 3, "Company + Branch + Department"
	if has_branch:
		return 2, "Company + Branch"
	if has_dept:
		return 2, "Company + Department"
	return 1, "Company only"


def classify_holiday_level(holiday_entry: dict) -> str:
	"""Determine primary level label for display/legacy linear modes."""
	_rank, label = get_specificity_scope(holiday_entry)
	if label == "Company + Branch + Department":
		return "Department"
	if label == "Company + Department":
		return "Department"
	if label == "Company + Branch":
		return "Branch"
	return "Company"


def _same_holiday_signature(entries: list[dict]) -> bool:
	return (
		len(
			{
				(
					(e.get("holiday_name") or "").strip().lower(),
					e.get("duration") or "Full-day",
				)
				for e in entries
			}
		)
		== 1
	)


def resolve_employee_holidays(
	candidate_holidays: list[dict],
) -> tuple[list[dict], list[dict]]:
	"""
	Given all matching active holiday entries for a single employee:
	- Combine non-conflicting dates.
	- When dates clash:
	  - In 'Most Specific Match' mode (default confirmed rule):
	    Rank 3 (Company + Branch + Department) >
	    Rank 2 (Company + Branch OR Company + Department) >
	    Rank 1 (Company only).
	    If two rules of EQUAL specificity match with different holiday details,
	    STOP and return a clear configuration error. Never choose arbitrarily.
	  - In legacy linear mode, apply Settings order; equal-priority clashes also STOP.
	  - If unconfigured, STOP and prompt to configure Holiday Priority.

	Returns: (resolved_holidays, conflicts)
	"""
	by_date: dict[str, list[dict]] = {}
	for h in candidate_holidays:
		key = str(getdate(h["holiday_date"]))
		by_date.setdefault(key, []).append(h)

	mode = get_precedence_mode()
	linear_order = get_precedence_order() if mode and mode != MOST_SPECIFIC_RULE else None
	resolved: list[dict] = []
	conflicts: list[dict] = []

	for date_key in sorted(by_date.keys()):
		entries = by_date[date_key]
		if len(entries) == 1:
			resolved.append(entries[0])
			continue

		if _same_holiday_signature(entries):
			# Identical holiday defined multiple times -> safe deterministic deduplication
			best = sorted(entries, key=lambda e: (-get_specificity_scope(e)[0], e.get("calendar") or ""))[0]
			resolved.append(best)
			continue

		if not mode:
			names = ", ".join(
				f"{e['holiday_name']} ({get_specificity_scope(e)[1]} - {e.get('calendar_name') or e.get('calendar')})"
				for e in entries
			)
			conflicts.append(
				{
					"holiday_date": date_key,
					"entries": entries,
					"message": _(
						"Configuration Error on {0}: conflicting holidays ({1}). "
						"Please configure Holiday Priority in Settings before assigning."
					).format(formatdate(date_key), names),
				}
			)
			continue

		if mode == MOST_SPECIFIC_RULE:
			scored = [(get_specificity_scope(e)[0], get_specificity_scope(e)[1], e) for e in entries]
			max_rank = max(s[0] for s in scored)
			top_entries = [s for s in scored if s[0] == max_rank]

			if _same_holiday_signature([s[2] for s in top_entries]):
				resolved.append(top_entries[0][2])
				continue

			# Two or more distinct rules with equal specificity -> MUST stop & report clearly!
			detail = ", ".join(
				f"{s[2]['holiday_name']} [{s[1]} · {s[2].get('calendar_name') or s[2].get('calendar')}]"
				for s in top_entries
			)
			conflicts.append(
				{
					"holiday_date": date_key,
					"entries": [s[2] for s in top_entries],
					"message": _(
						"Configuration Error on {0}: multiple holiday rules of equal specificity match ({1}). "
						"Holiday Management never chooses arbitrarily — please review and remove or refine one rule."
					).format(formatdate(date_key), detail),
				}
			)
			continue

		# Legacy explicit linear precedence (if admin switched away from Most Specific Match)
		if linear_order:
			rank_map = {level: idx for idx, level in enumerate(linear_order)}
			ranked = sorted(
				entries,
				key=lambda e: (rank_map.get(classify_holiday_level(e), 99), e.get("calendar") or ""),
			)
			top_rank = rank_map.get(classify_holiday_level(ranked[0]), 99)
			top_ties = [e for e in ranked if rank_map.get(classify_holiday_level(e), 99) == top_rank]
			if _same_holiday_signature(top_ties):
				resolved.append(top_ties[0])
				continue
			names = ", ".join(
				f"{e['holiday_name']} ({e.get('calendar_name') or e.get('calendar')})"
				for e in top_ties
			)
			conflicts.append(
				{
					"holiday_date": date_key,
					"entries": top_ties,
					"message": _(
						"Configuration Error on {0}: conflicting {1}-level holidays with equal priority ({2})."
					).format(formatdate(date_key), classify_holiday_level(top_ties[0]), names),
				}
			)
			continue

	return resolved, conflicts
