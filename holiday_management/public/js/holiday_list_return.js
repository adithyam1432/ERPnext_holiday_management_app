frappe.ui.form.on("Holiday List", {
	before_save(frm) {
		// New lists or already-confirmed saves proceed immediately
		if (frm.is_new() || frm._hm_confirmed || frm.doc.custom_hm_managed) {
			frm._hm_confirmed = false;
			return;
		}
		if (frm._hm_checking) {
			frappe.validated = false;
			return;
		}

		frappe.validated = false;
		frm._hm_checking = true;

		frappe
			.call({
				method: "holiday_management.api.holiday_api.get_holiday_list_impact",
				args: { holiday_list: frm.doc.name },
			})
			.then((r) => {
				frm._hm_checking = false;
				const impact = r.message || {};
				const empCount = impact.employee_count || 0;
				const rules = impact.rules || [];
				const calendars = impact.calendars || [];

				if (!empCount && !rules.length && !calendars.length) {
					frm._hm_confirmed = true;
					frm.save();
					return;
				}

				const todayStr = frappe.datetime.get_today();
				const hasPastHoliday = (frm.doc.holidays || []).some(
					(row) => row.holiday_date && row.holiday_date < todayStr
				);

				const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
				const scopeParts = [];
				if (calendars.length) {
					const calLabels = calendars.map(
						(c) =>
							`${esc(c.calendar_name)} <span style="color:#737373;">(${esc(c.calendar_year)} · ${esc(c.status)})</span>`
					);
					scopeParts.push(
						`<div><strong>Linked Calendar${calendars.length === 1 ? "" : "s"}:</strong> ${calLabels.join(", ")}</div>`
					);
				}
				if ((impact.companies || []).length)
					scopeParts.push(`<div><strong>Companies:</strong> ${esc(impact.companies.join(", "))}</div>`);
				if ((impact.branches || []).length)
					scopeParts.push(`<div><strong>Branches:</strong> ${esc(impact.branches.join(", "))}</div>`);
				if ((impact.departments || []).length)
					scopeParts.push(`<div><strong>Departments:</strong> ${esc(impact.departments.join(", "))}</div>`);
				if (rules.length)
					scopeParts.push(`<div><strong>Linked Rules:</strong> ${esc(rules.join(", "))}</div>`);

				const hasApprovedCal = calendars.some((c) => c.status === "Approved" || c.status === "Assigned");
				const pastNote = hasPastHoliday
					? `<div style="margin-top:12px;padding:10px 12px;border-radius:7px;background:#fffbeb;border:1px solid #fde68a;color:#92400e;font-size:12.5px;">
						<strong>Note:</strong> This list includes past holiday dates. Changing past dates can affect historical attendance or payroll records${
							hasApprovedCal ? " (past dates on Approved calendars are kept untouched automatically)" : ""
						}.
					</div>`
					: "";

				const summaryLines = [];
				if (calendars.length) {
					summaryLines.push(
						`This Holiday List is already linked with <strong>${calendars.length} Holiday Calendar${
							calendars.length === 1 ? "" : "s"
						}</strong>. Saving changes will <strong>automatically sync</strong> those holiday rows too.`
					);
				}
				if (empCount) {
					summaryLines.push(
						`Changes will also immediately apply to <strong>${empCount} active employee${
							empCount === 1 ? "" : "s"
						}</strong> currently assigned to this Holiday List.`
					);
				}
				if (!summaryLines.length && rules.length) {
					summaryLines.push(
						`This Holiday List is used by <strong>${rules.length} active Calendar Rule${
							rules.length === 1 ? "" : "s"
						}</strong>.`
					);
				}

				const d = new frappe.ui.Dialog({
					title: calendars.length
						? "Update Linked Calendars & Sync Changes?"
						: "Sync Changes to Assigned Employees?",
					fields: [
						{
							fieldtype: "HTML",
							options: `
								<p style="font-size:14px;line-height:1.5;color:#171717;margin-bottom:12px;">
									${summaryLines.join(" ")}
								</p>
								<div style="background:#fafafa;border:1px solid #eaeaea;border-radius:8px;padding:12px 14px;font-size:13px;color:#525252;line-height:1.6;">
									${scopeParts.join("")}
								</div>
								${pastNote}
							`,
						},
					],
					primary_action_label: "Save & Sync Changes",
					secondary_action_label: "Cancel",
					primary_action() {
						d.hide();
						frm._hm_confirmed = true;
						frm._hm_impact_count = empCount;
						frm._hm_impact_cals = calendars.length;
						frm.save();
					},
					secondary_action() {
						d.hide();
					},
				});
				d.show();
			})
			.catch(() => {
				frm._hm_checking = false;
			});
	},

	after_save(frm) {
		if (frm._hm_impact_count !== undefined || frm._hm_impact_cals !== undefined) {
			const cnt = frm._hm_impact_count || 0;
			const calCnt = frm._hm_impact_cals || 0;
			delete frm._hm_impact_count;
			delete frm._hm_impact_cals;
			const parts = [];
			if (calCnt) parts.push(`${calCnt} linked calendar(s)`);
			if (cnt) parts.push(`${cnt} active employee(s)`);
			frappe.show_alert({
				message: `Holiday List updated and synced to ${parts.join(" and ")}.`,
				indicator: "green",
			});
		}

		const returnCal = window.sessionStorage.getItem("hm_return_calendar");
		if (!returnCal) return;
		window.sessionStorage.removeItem("hm_return_calendar");
		frappe.show_alert({
			message: `Holiday List "${frm.doc.name}" saved. Returning to your calendar...`,
			indicator: "green",
		});
		setTimeout(() => {
			window.location.href = `/app/hm-create-calendar?calendar=${encodeURIComponent(
				returnCal
			)}&load_hl=${encodeURIComponent(frm.doc.name)}`;
		}, 350);
	},
});
