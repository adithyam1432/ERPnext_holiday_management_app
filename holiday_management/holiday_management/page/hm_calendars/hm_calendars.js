frappe.pages["hm-calendars"].on_page_load = async function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: "Holiday Calendars",
		single_column: true,
	});
	page.main.addClass("hm-shell");
	const $navMount = $(`<div></div>`).appendTo(page.main);
	const $root = $(`<div class="hm-container"></div>`).appendTo(page.main);

	let bootstrap = null;
	let filters = { status: "", year: "", search: "" };

	function getQueryParam(key) {
		return new URLSearchParams(window.location.search).get(key);
	}

	async function renderList() {
		const calendars = await HM.api("list_calendars", filters);
		const perms = bootstrap.permissions || {};

		const rowsHtml = calendars.length
			? calendars
					.map(
						(c) => {
							const hlName = c.source_holiday_list || c.assigned_holiday_list || "";
							const hlCell = hlName
								? `<a class="hm-link" href="/app/holiday-list/${encodeURIComponent(hlName)}">${HM.esc(hlName)}</a>`
								: `<span style="color:#a3a3a3;">—</span>`;
							return `
				<tr>
					<td>
						<a class="hm-link hm-open-cal" data-name="${HM.esc(c.name)}">${HM.esc(c.calendar_name)}</a>
						<div style="font-size:12px;color:#64748b;">${HM.esc((c.companies || []).join(", ") || "—")}</div>
					</td>
					<td>${HM.esc(c.calendar_year)}</td>
					<td>${HM.esc((c.branches || []).length ? c.branches.join(", ") : "All Branches")}</td>
					<td>${hlCell}</td>
					<td>${HM.badge(c.status)}</td>
					<td>${HM.esc(c.active_holidays || 0)} / ${HM.esc(c.total_holidays || 0)}</td>
					<td>${HM.esc(c.assigned_employee_count || 0)}</td>
					<td>
						<div class="hm-actions">
							<button class="hm-btn hm-btn-sm hm-open-cal" data-name="${HM.esc(c.name)}">Open</button>
							${
								(c.status === "Draft" || c.status === "Preview") && perms.edit
									? `<a class="hm-btn hm-btn-sm hm-btn-primary" href="/app/hm-create-calendar?calendar=${encodeURIComponent(c.name)}">Continue</a>`
									: ""
							}
						</div>
					</td>
				</tr>`;
						}
					)
					.join("")
			: `<tr><td colspan="8"><div class="hm-empty"><div class="hm-empty-title">No holiday calendars found</div>Create your first calendar manually, by importing Excel, or by copying a previous year.</div></td></tr>`;

		$navMount.html(HM.renderNav("hm-calendars", bootstrap));
		$root.html(`
			<div class="hm-header">
				<div>
					<h1 class="hm-title">Holiday Calendars</h1>
					<p class="hm-subtitle">View drafts, review approved calendars, and edit upcoming holidays.</p>
				</div>
				<div class="hm-actions">
					${perms.create ? `<a href="/app/hm-create-calendar" class="hm-btn hm-btn-primary">Create Holiday Calendar</a>` : ""}
				</div>
			</div>

			<div class="hm-card">
				<div class="hm-form-grid" style="margin-bottom:14px;">
					<div class="hm-field">
						<label>Search</label>
						<input id="hm-cal-search" placeholder="Calendar name..." value="${HM.esc(filters.search)}">
					</div>
					<div class="hm-field">
						<label>Status</label>
						<select id="hm-cal-status">
							<option value="">All Statuses</option>
							<option value="Draft" ${filters.status === "Draft" ? "selected" : ""}>Draft</option>
							<option value="Preview" ${filters.status === "Preview" ? "selected" : ""}>Preview</option>
							<option value="Approved" ${filters.status === "Approved" ? "selected" : ""}>Approved</option>
							<option value="Assigned" ${filters.status === "Assigned" ? "selected" : ""}>Assigned</option>
						</select>
					</div>
					<div class="hm-field">
						<label>Year</label>
						<input id="hm-cal-year" type="number" placeholder="e.g. 2027" value="${HM.esc(filters.year)}">
					</div>
					<div class="hm-field" style="display:flex;align-items:flex-end;">
						<button id="hm-cal-filter-btn" class="hm-btn hm-btn-primary">Apply Filter</button>
					</div>
				</div>

				<div class="hm-table-wrap">
					<table class="hm-table">
						<thead>
							<tr>
								<th>Calendar</th><th>Year</th><th>Branches</th><th>Holiday List</th><th>Status</th><th>Active Holidays</th><th>Employees</th><th>Actions</th>
							</tr>
						</thead>
						<tbody>${rowsHtml}</tbody>
					</table>
				</div>
			</div>
		`);

		$root.find("#hm-cal-filter-btn").on("click", () => {
			filters.search = $root.find("#hm-cal-search").val();
			filters.status = $root.find("#hm-cal-status").val();
			filters.year = $root.find("#hm-cal-year").val();
			renderList();
		});
		$root.find(".hm-open-cal").on("click", function () {
			renderDetail($(this).data("name"));
		});
	}

	async function renderDetail(name) {
		const cal = await HM.api("get_calendar_detail", { calendar_name: name });
		const perms = bootstrap.permissions || {};
		const isApproved = cal.status === "Approved" || cal.status === "Assigned";
		const todayStr = frappe.datetime.get_today();

		const holRows = (cal.holidays || []).length
			? cal.holidays
					.map((h) => {
						const isPast = h.holiday_date < todayStr;
						return `
				<tr>
					<td>
						<strong>${HM.esc(h.holiday_name)}</strong>
						${h.description ? `<div style="font-size:12px;color:#64748b;">${HM.esc(h.description)}</div>` : ""}
					</td>
					<td>
						${HM.esc(HM.formatDate(h.holiday_date))}
						${isApproved && isPast ? `<span class="hm-badge hm-badge-neutral" style="margin-left:6px;">Past (Locked)</span>` : ""}
					</td>
					<td>${HM.esc(h.holiday_type)}</td>
					<td>${HM.esc(h.duration)}</td>
					<td>${HM.badge(h.status)}</td>
					<td>
						<div class="hm-actions">
							${
								isApproved && perms.edit
									? `<button class="hm-btn hm-btn-sm hm-edit-hol" data-uid="${HM.esc(h.row_uid)}">Edit</button>`
									: ""
							}
							${
								isApproved && perms.delete && !isPast
									? `<button class="hm-btn hm-btn-sm hm-btn-danger hm-del-hol" data-uid="${HM.esc(h.row_uid)}" data-name="${HM.esc(h.holiday_name)}">Delete</button>`
									: ""
							}
						</div>
					</td>
				</tr>`;
					})
					.join("")
			: `<tr><td colspan="6" class="hm-empty">No holidays in this calendar.</td></tr>`;

		$navMount.html(HM.renderNav("hm-calendars", bootstrap));
		$root.html(`
			<div class="hm-header">
				<div>
					<button id="hm-back-list" class="hm-btn hm-btn-sm" style="margin-bottom:8px;">← Back to Holiday Calendars</button>
					<h1 class="hm-title">${HM.esc(cal.calendar_name)} ${HM.badge(cal.status)}</h1>
					<p class="hm-subtitle">Year ${HM.esc(cal.calendar_year)} • ${(cal.companies || []).map((c) => HM.esc(c.company)).join(", ") || "—"} • ${cal.assigned_employee_count || 0} employees assigned${
						cal.source_holiday_list
							? ` • Linked Holiday List: <a class="hm-link" href="/app/holiday-list/${encodeURIComponent(cal.source_holiday_list)}">${HM.esc(cal.source_holiday_list)}</a>`
							: ""
					}</p>
				</div>
				<div class="hm-actions">
					${
						!isApproved && perms.edit
							? `<a class="hm-btn hm-btn-primary" href="/app/hm-create-calendar?calendar=${encodeURIComponent(cal.name)}">Edit & Assign</a>`
							: ""
					}
				</div>
			</div>

			${
				isApproved
					? `<div class="hm-alert hm-alert-info">
						Changes to future holidays on an approved calendar update affected employee assignments immediately without needing re-approval. Past holiday dates are locked to protect attendance and payroll history.
					</div>`
					: ""
			}

			<div class="hm-card">
				<div class="hm-card-title">Holidays (${(cal.holidays || []).length})</div>
				<div class="hm-table-wrap hm-scroll-table">
					<table class="hm-table">
						<thead>
							<tr><th>Holiday Name</th><th>Date</th><th>Type</th><th>Duration</th><th>Status</th><th>Actions</th></tr>
						</thead>
						<tbody>${holRows}</tbody>
					</table>
				</div>
			</div>
		`);

		$root.find("#hm-back-list").on("click", renderList);

		$root.find(".hm-edit-hol").on("click", function () {
			const uid = $(this).data("uid");
			const row = (cal.holidays || []).find((h) => h.row_uid === uid);
			if (!row) return;
			const isPast = row.holiday_date < todayStr;
			const d = new frappe.ui.Dialog({
				title: `Edit Holiday: ${row.holiday_name}`,
				fields: [
					{ fieldname: "holiday_name", fieldtype: "Data", label: "Holiday Name", default: row.holiday_name, reqd: 1 },
					{ fieldname: "holiday_date", fieldtype: "Date", label: "Holiday Date", default: row.holiday_date, reqd: 1, read_only: isPast ? 1 : 0 },
					{ fieldname: "holiday_type", fieldtype: "Select", label: "Holiday Type", options: (bootstrap.holiday_types || []).map((t) => t.name).join("\n"), default: row.holiday_type },
					{ fieldname: "duration", fieldtype: "Select", label: "Duration", options: "Full-day\nHalf-day", default: row.duration, read_only: isPast ? 1 : 0 },
					{ fieldname: "status", fieldtype: "Select", label: "Status", options: "Active\nInactive", default: row.status, read_only: isPast ? 1 : 0 },
					{ fieldname: "description", fieldtype: "Small Text", label: "Description", default: row.description || "" },
					{ fieldtype: "HTML", fieldname: "notif_html", options: HM.notificationOptionsHtml("edit-hol", bootstrap.notification_defaults, bootstrap.email_configured) },
				],
				primary_action_label: "Save Changes",
				async primary_action(vals) {
					const notif = HM.readNotificationOptions(d.$wrapper, "edit-hol");
					d.hide();
					await HM.api("edit_approved_holiday", {
						calendar_name: cal.name,
						row_uid: uid,
						updates: {
							holiday_name: vals.holiday_name,
							holiday_date: vals.holiday_date,
							holiday_type: vals.holiday_type,
							duration: vals.duration,
							status: vals.status,
							description: vals.description,
						},
						...notif,
					});
					frappe.show_alert({ message: "Holiday updated and affected employees synced.", indicator: "green" });
					renderDetail(cal.name);
				},
			});
			d.show();
		});

		$root.find(".hm-del-hol").on("click", function () {
			const uid = $(this).data("uid");
			const hname = $(this).data("name");
			const d = new frappe.ui.Dialog({
				title: "Delete This Holiday?",
				fields: [
					{
						fieldtype: "HTML",
						options: `<p style="font-size:14px;color:#334155;">This will remove <strong>${HM.esc(hname)}</strong> from the calendar and remove its applicable future employee assignments. Historical records will be preserved.</p>`,
					},
					{
						fieldtype: "HTML",
						options: HM.notificationOptionsHtml("del-hol", bootstrap.notification_defaults, bootstrap.email_configured),
					},
				],
				primary_action_label: "Delete Holiday",
				secondary_action_label: "Cancel",
				async primary_action() {
					const notif = HM.readNotificationOptions(d.$wrapper, "del-hol");
					d.hide();
					await HM.api("delete_approved_holiday", {
						calendar_name: cal.name,
						row_uid: uid,
						...notif,
					});
					frappe.show_alert({ message: "Holiday deleted and future assignments updated.", indicator: "green" });
					renderDetail(cal.name);
				},
			});
			d.get_primary_btn().removeClass("btn-primary").addClass("btn-danger");
			d.show();
		});
	}

	async function init() {
		bootstrap = await HM.loadBootstrap();
		const calParam = getQueryParam("calendar");
		if (calParam) {
			await renderDetail(calParam);
		} else {
			await renderList();
		}
	}

	wrapper._hmInit = init;
	await init();
};

frappe.pages["hm-calendars"].on_page_show = function (wrapper) {
	if (wrapper._hmInit) wrapper._hmInit();
};
