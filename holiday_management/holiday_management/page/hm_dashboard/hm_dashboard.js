frappe.pages["hm-dashboard"].on_page_load = async function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: "Holiday Management",
		single_column: true,
	});
	page.main.addClass("hm-shell");
	const $navMount = $(`<div></div>`).appendTo(page.main);
	const $root = $(`<div class="hm-container"></div>`).appendTo(page.main);

	async function render() {
		$root.html(`<div class="hm-card"><div class="hm-empty">Loading holiday overview...</div></div>`);
		const [bootstrap, data] = await Promise.all([HM.loadBootstrap(), HM.api("get_dashboard")]);
		const perms = bootstrap.permissions || {};
		const c = data.cards || {};

		const shortcuts = [];
		if (perms.create) {
			shortcuts.push(`<a href="/app/hm-create-calendar" class="hm-btn hm-btn-primary">Create Holiday Calendar</a>`);
		}

		const draftRows = (data.pending_drafts || []).length
			? data.pending_drafts
					.map(
						(d) => `
				<tr>
					<td><a class="hm-link" href="/app/hm-create-calendar?calendar=${encodeURIComponent(d.name)}">${HM.esc(d.calendar_name)}</a></td>
					<td>${HM.esc(d.calendar_year)}</td>
					<td>${HM.badge(d.status)}</td>
					<td>${HM.esc(d.total_holidays || 0)}</td>
				</tr>`
					)
					.join("")
			: `<tr><td colspan="4" class="hm-empty">No draft calendars waiting for review.</td></tr>`;

		const recentCalRows = (data.recent_calendars || []).length
			? data.recent_calendars
					.map(
						(d) => `
				<tr>
					<td><a class="hm-link" href="/app/hm-calendars?calendar=${encodeURIComponent(d.name)}">${HM.esc(d.calendar_name)}</a></td>
					<td>${HM.esc(d.calendar_year)}</td>
					<td>${HM.badge(d.status)}</td>
					<td>${HM.esc(d.assigned_employee_count || 0)}</td>
				</tr>`
					)
					.join("")
			: `<tr><td colspan="4" class="hm-empty">No holiday calendars created yet.</td></tr>`;

		const holidayRows = (data.recent_holidays || []).length
			? data.recent_holidays
					.map(
						(h) => `
				<tr>
					<td>${HM.esc(h.holiday_name)}</td>
					<td>${HM.esc(HM.formatDate(h.holiday_date))}</td>
					<td>${HM.esc(h.holiday_type)}</td>
					<td>${HM.esc(h.duration)}</td>
				</tr>`
					)
					.join("")
			: `<tr><td colspan="4" class="hm-empty">No active holidays added yet.</td></tr>`;

		const activityHtml = perms.view_history
			? (data.recent_activity || []).length
				? data.recent_activity
						.map(
							(a) => `
					<tr>
						<td><strong>${HM.esc(a.action)}</strong></td>
						<td>${HM.esc(a.holiday_name || a.calendar || a.employee || "—")}</td>
						<td>${HM.esc(a.user)}</td>
						<td>${HM.esc(HM.formatDate(a.timestamp))}</td>
					</tr>`
						)
						.join("")
				: `<tr><td colspan="4" class="hm-empty">No recent activity recorded yet.</td></tr>`
			: `<tr><td colspan="4" class="hm-empty">History is visible to authorized HR users.</td></tr>`;

		$navMount.html(HM.renderNav("hm-dashboard", bootstrap));
		$root.html(`
			<div class="hm-header">
				<div>
					<h1 class="hm-title">Dashboard</h1>
					<p class="hm-subtitle">Overview of your holiday calendars, drafts, and employee assignments.</p>
				</div>
				<div class="hm-actions">${shortcuts.join("")}</div>
			</div>

			${
				(bootstrap.shift_type_warnings || []).length
					? `<div class="hm-alert hm-alert-warning">
						<strong>Shift Type Override Warning (${bootstrap.shift_type_warnings.length}):</strong>
						${HM.esc(bootstrap.shift_type_warnings[0].message)}
					</div>`
					: ""
			}
			${
				!bootstrap.precedence_configured
					? `<div class="hm-alert hm-alert-info">
						<strong>Holiday Priority is not configured yet.</strong>
						Non-conflicting holidays work normally. Same-date clashes across calendars will pause automatic assignment until priority is set.
					</div>`
					: ""
			}

			<div class="hm-kpi-strip">
				<div class="hm-kpi-cell">
					<div class="hm-kpi-label">Calendars</div>
					<div class="hm-kpi-value">${c.total_calendars || 0}</div>
				</div>
				<div class="hm-kpi-cell is-warning">
					<div class="hm-kpi-label">Drafts</div>
					<div class="hm-kpi-value">${c.draft_calendars || 0}</div>
				</div>
				<div class="hm-kpi-cell is-success">
					<div class="hm-kpi-label">Approved</div>
					<div class="hm-kpi-value">${c.approved_calendars || 0}</div>
				</div>
				<div class="hm-kpi-cell">
					<div class="hm-kpi-label">Active Holidays</div>
					<div class="hm-kpi-value">${c.active_holidays || 0}</div>
				</div>
				<div class="hm-kpi-cell">
					<div class="hm-kpi-label">Employees</div>
					<div class="hm-kpi-value">${c.total_assigned_employees || 0}</div>
				</div>
				<div class="hm-kpi-cell ${c.failed_notifications ? "is-danger" : ""}">
					<div class="hm-kpi-label">Failed Alerts</div>
					<div class="hm-kpi-value">${c.failed_notifications || 0}</div>
				</div>
			</div>

			<div class="hm-two-col">
				<div class="hm-card">
					<div class="hm-card-title">Pending Drafts</div>
					<div class="hm-table-wrap">
						<table class="hm-table">
							<thead><tr><th>Calendar</th><th>Year</th><th>Status</th><th>Holidays</th></tr></thead>
							<tbody>${draftRows}</tbody>
						</table>
					</div>
				</div>
				<div class="hm-card">
					<div class="hm-card-title">Recently Created Calendars</div>
					<div class="hm-table-wrap">
						<table class="hm-table">
							<thead><tr><th>Calendar</th><th>Year</th><th>Status</th><th>Employees</th></tr></thead>
							<tbody>${recentCalRows}</tbody>
						</table>
					</div>
				</div>
			</div>

			<div class="hm-two-col">
				<div class="hm-card">
					<div class="hm-card-title">Recently Updated Holidays</div>
					<div class="hm-table-wrap">
						<table class="hm-table">
							<thead><tr><th>Holiday</th><th>Date</th><th>Type</th><th>Duration</th></tr></thead>
							<tbody>${holidayRows}</tbody>
						</table>
					</div>
				</div>
				<div class="hm-card">
					<div class="hm-card-title">
						<span>Recent Activity</span>
						${perms.view_history ? `<a href="/app/hm-history" class="hm-link" style="font-size:12.5px;">View all</a>` : ""}
					</div>
					<div class="hm-table-wrap">
						<table class="hm-table">
							<thead><tr><th>Action</th><th>Item</th><th>User</th><th>Date</th></tr></thead>
							<tbody>${activityHtml}</tbody>
						</table>
					</div>
				</div>
			</div>
		`);
	}

	wrapper._hmRender = render;
	await render();
};

frappe.pages["hm-dashboard"].on_page_show = function (wrapper) {
	if (wrapper._hmRender) wrapper._hmRender();
};
