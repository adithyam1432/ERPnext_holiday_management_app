frappe.pages["hm-history"].on_page_load = async function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: "History",
		single_column: true,
	});
	page.main.addClass("hm-shell");
	const $navMount = $(`<div></div>`).appendTo(page.main);
	const $root = $(`<div class="hm-container"></div>`).appendTo(page.main);

	let bootstrap = null;
	let activeTab = "changes";
	let notifFilter = { status: "", channel: "" };

	async function render() {
		const perms = bootstrap.permissions || {};
		if (!perms.view_history && !perms.view_notification_history) {
			$navMount.html(HM.renderNav("hm-history", bootstrap));
			$root.html(`<div class="hm-alert hm-alert-warning">You do not have permission to view history logs.</div>`);
			return;
		}
		if (activeTab === "changes" && !perms.view_history) activeTab = "notifications";
		if (activeTab === "notifications" && !perms.view_notification_history) activeTab = "changes";

		let bodyHtml = "";
		if (activeTab === "changes") {
			const data = await HM.api("get_change_history", { page: 1, page_size: 100 });
			const rows = (data.rows || []).length
				? data.rows
						.map(
							(r) => `
					<tr>
						<td><strong>${HM.esc(r.action)}</strong></td>
						<td>${HM.esc(r.holiday_name || r.calendar || "—")}</td>
						<td>${HM.esc(r.employee || "—")}</td>
						<td>${HM.esc(r.reason || "—")}</td>
						<td>${HM.esc(r.user)}</td>
						<td>${HM.esc(HM.formatDate(r.timestamp))}</td>
					</tr>`
						)
						.join("")
				: `<tr><td colspan="6" class="hm-empty">No change history entries yet.</td></tr>`;

			bodyHtml = `
				<div class="hm-card">
					<div class="hm-card-title">Change History (Read-only Audit Trail)</div>
					<div class="hm-table-wrap">
						<table class="hm-table">
							<thead><tr><th>Action</th><th>Calendar / Holiday</th><th>Employee</th><th>Reason</th><th>User</th><th>Date & Time</th></tr></thead>
							<tbody>${rows}</tbody>
						</table>
					</div>
				</div>
			`;
		} else {
			const data = await HM.api("get_notification_history", { ...notifFilter, page: 1, page_size: 100 });
			const failedCount = (data.rows || []).filter((r) => r.status === "Failed").length;
			const rows = (data.rows || []).length
				? data.rows
						.map(
							(r) => `
					<tr>
						<td>${HM.esc(r.notification_type)}</td>
						<td>${HM.esc(r.recipient_user || r.recipient_email || "—")}<div style="font-size:11.5px;color:#64748b;">${HM.esc(r.recipient_type)}</div></td>
						<td>${HM.esc(r.channel)}</td>
						<td>${HM.badge(r.status)}</td>
						<td>${HM.esc(r.retry_count || 0)}</td>
						<td style="max-width:220px;font-size:12.5px;color:#b91c1c;">${HM.esc(r.error_details || "")}</td>
						<td>${HM.esc(HM.formatDate(r.sent_on || r.creation))}</td>
					</tr>`
						)
						.join("")
				: `<tr><td colspan="7" class="hm-empty">No notification records yet.</td></tr>`;

			bodyHtml = `
				<div class="hm-card">
					<div class="hm-card-title">
						<span>Notification History</span>
						${
							perms.retry_notifications && failedCount > 0
								? `<button id="hm-retry-failed" class="hm-btn hm-btn-sm hm-btn-primary">Retry Failed Notifications (${failedCount})</button>`
								: ""
						}
					</div>
					<div class="hm-form-grid" style="margin-bottom:18px;">
						<div class="hm-field">
							<label>Status</label>
							<select id="hm-nf-status">
								<option value="">All</option>
								<option value="Sent" ${notifFilter.status === "Sent" ? "selected" : ""}>Sent</option>
								<option value="Failed" ${notifFilter.status === "Failed" ? "selected" : ""}>Failed</option>
								<option value="Pending" ${notifFilter.status === "Pending" ? "selected" : ""}>Pending</option>
							</select>
						</div>
						<div class="hm-field">
							<label>Channel</label>
							<select id="hm-nf-channel">
								<option value="">All</option>
								<option value="In-App" ${notifFilter.channel === "In-App" ? "selected" : ""}>In-App</option>
								<option value="Email" ${notifFilter.channel === "Email" ? "selected" : ""}>Email</option>
							</select>
						</div>
					</div>
					<div class="hm-table-wrap">
						<table class="hm-table">
							<thead><tr><th>Type</th><th>Recipient</th><th>Channel</th><th>Status</th><th>Retries</th><th>Error</th><th>Date</th></tr></thead>
							<tbody>${rows}</tbody>
						</table>
					</div>
				</div>
			`;
		}

		$navMount.html(HM.renderNav("hm-history", bootstrap));
		$root.html(`
			<div class="hm-header">
				<div>
					<h1 class="hm-title">History</h1>
					<p class="hm-subtitle">Review audit history and notification delivery logs.</p>
				</div>
			</div>
			<div class="hm-tabs">
				${perms.view_history ? `<button class="hm-tab ${activeTab === "changes" ? "active" : ""}" data-tab="changes">Change History</button>` : ""}
				${perms.view_notification_history ? `<button class="hm-tab ${activeTab === "notifications" ? "active" : ""}" data-tab="notifications">Notification History</button>` : ""}
			</div>
			${bodyHtml}
		`);

		$root.find(".hm-tab").on("click", function () {
			activeTab = $(this).data("tab");
			render();
		});
		$root.find("#hm-nf-status").on("change", function () { notifFilter.status = $(this).val(); render(); });
		$root.find("#hm-nf-channel").on("change", function () { notifFilter.channel = $(this).val(); render(); });
		$root.find("#hm-retry-failed").on("click", async () => {
			const res = await HM.api("retry_notifications", {});
			frappe.show_alert({
				message: `Retry complete: ${res.sent} sent, ${res.failed} failed.`,
				indicator: res.failed ? "orange" : "green",
			});
			render();
		});
	}

	async function init() {
		bootstrap = await HM.loadBootstrap();
		await render();
	}

	wrapper._hmInit = init;
	await init();
};

frappe.pages["hm-history"].on_page_show = function (wrapper) {
	if (wrapper._hmInit) wrapper._hmInit();
};
