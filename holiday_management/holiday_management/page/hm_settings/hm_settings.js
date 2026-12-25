frappe.pages["hm-settings"].on_page_load = async function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: "Settings",
		single_column: true,
	});
	page.main.addClass("hm-shell");
	const $navMount = $(`<div></div>`).appendTo(page.main);
	const $root = $(`<div class="hm-container"></div>`).appendTo(page.main);

	let bootstrap = null;

	async function render() {
		if (!bootstrap.is_admin) {
			$navMount.html(HM.renderNav("hm-settings", bootstrap));
			$root.html(`<div class="hm-alert hm-alert-warning">Only System Administrators can access Settings.</div>`);
			return;
		}
		const data = await HM.api("get_settings_data");
		const s = data.settings || {};
		const types = data.holiday_types || [];
		const perms = s.role_permissions || [];

		const permCols = [
			["can_create", "Create"],
			["can_edit", "Edit"],
			["can_approve", "Approve"],
			["can_delete", "Delete"],
			["can_import_excel", "Import"],
			["can_copy_calendar", "Copy"],
			["can_preview", "Preview"],
			["can_modify_preview", "Edit Preview"],
			["can_view_reports", "Reports"],
			["can_export_excel", "Export"],
			["can_view_history", "History"],
			["can_view_notification_history", "Notif Logs"],
			["can_retry_notifications", "Retry"],
		];

		const permRows = perms
			.map(
				(r, idx) => `
			<tr data-role-idx="${idx}">
				<td><strong>${HM.esc(r.role)}</strong></td>
				${permCols
					.map(
						([k]) =>
							`<td style="text-align:center;"><input type="checkbox" class="hm-perm-cb" data-idx="${idx}" data-field="${k}" ${r[k] ? "checked" : ""}></td>`
					)
					.join("")}
			</tr>`
			)
			.join("");

		const typeRows = types
			.map(
				(t) => `
			<tr>
				<td><strong>${HM.esc(t.holiday_type_name)}</strong></td>
				<td>${HM.esc(t.description || "—")}</td>
				<td>${t.is_active ? HM.badge("Active") : HM.badge("Inactive")}</td>
			</tr>`
			)
			.join("");

		$navMount.html(HM.renderNav("hm-settings", bootstrap));
		$root.html(`
			<div class="hm-header">
				<div>
					<h1 class="hm-title">Settings</h1>
					<p class="hm-subtitle">Configure Holiday Types, Holiday Priority, notification defaults, and role permissions.</p>
				</div>
				<div class="hm-actions">
					<button id="hm-save-settings" class="hm-btn hm-btn-primary">Save Settings</button>
				</div>
			</div>

			<div class="hm-two-col">
				<div class="hm-card">
					<div class="hm-card-title">Holiday Priority</div>
					<p style="font-size:13px;color:#525252;line-height:1.5;margin-bottom:12px;">
						<strong>Recommended (Most Specific Match):</strong><br>
						1. Company + Branch + Department<br>
						2. Company + Branch <em>or</em> Company + Department<br>
						3. Company only<br>
						If two rules of equal specificity match the same date, the app stops and shows a clear configuration error instead of choosing arbitrarily.
					</p>
					<label class="hm-checkbox-row">
						<input type="checkbox" id="hm-s-prec-cfg" ${s.precedence_configured ? "checked" : ""}>
						Holiday Priority is enabled
					</label>
					<div class="hm-field" style="margin-top:10px;">
						<label>Rule Matching Priority</label>
						<select id="hm-s-prec-order">
							<option value="">Not Configured</option>
							<option value="Most Specific Match" ${s.precedence_order === "Most Specific Match" ? "selected" : ""}>Most Specific Match (Recommended)</option>
							<option value="Department > Branch > Company" ${s.precedence_order === "Department > Branch > Company" ? "selected" : ""}>Department > Branch > Company</option>
							<option value="Branch > Department > Company" ${s.precedence_order === "Branch > Department > Company" ? "selected" : ""}>Branch > Department > Company</option>
							<option value="Company > Branch > Department" ${s.precedence_order === "Company > Branch > Department" ? "selected" : ""}>Company > Branch > Department</option>
						</select>
					</div>
				</div>

				<div class="hm-card">
					<div class="hm-card-title">Notification Defaults & Email Status</div>
					<div class="hm-alert ${data.email_configured ? "hm-alert-success" : "hm-alert-warning"}" style="margin-bottom:10px;">
						<strong>Email Status:</strong> ${HM.esc(data.email_status_message)}
					</div>
					<label class="hm-checkbox-row"><input type="checkbox" id="hm-s-ne" ${s.default_notify_employees ? "checked" : ""}> Notify affected employees by default</label>
					<label class="hm-checkbox-row"><input type="checkbox" id="hm-s-nh" ${s.default_notify_hr ? "checked" : ""}> Notify relevant HR users by default</label>
					<label class="hm-checkbox-row"><input type="checkbox" id="hm-s-ia" ${s.default_send_in_app ? "checked" : ""}> Use ERPNext in-app notification by default</label>
					<label class="hm-checkbox-row"><input type="checkbox" id="hm-s-em" ${s.default_send_email ? "checked" : ""}> Use email notification by default</label>
				</div>
			</div>

			<div class="hm-card">
				<div class="hm-card-title">
					<span>Holiday Types</span>
					<button id="hm-add-htype" class="hm-btn hm-btn-sm">+ Add Holiday Type</button>
				</div>
				<div class="hm-table-wrap">
					<table class="hm-table">
						<thead><tr><th>Holiday Type</th><th>Description</th><th>Status</th></tr></thead>
						<tbody>${typeRows}</tbody>
					</table>
				</div>
			</div>

			<div class="hm-card">
				<div class="hm-card-title">Role Permissions</div>
				<p style="font-size:13px;color:#64748b;margin-bottom:10px;">Company and Branch access is enforced automatically on the server using ERPNext User Permissions.</p>
				<div class="hm-table-wrap">
					<table class="hm-table">
						<thead>
							<tr>
								<th>Role</th>
								${permCols.map(([, label]) => `<th style="text-align:center;">${HM.esc(label)}</th>`).join("")}
							</tr>
						</thead>
						<tbody>${permRows}</tbody>
					</table>
				</div>
			</div>
		`);

		$root.find("#hm-add-htype").on("click", () => {
			const d = new frappe.ui.Dialog({
				title: "Add Holiday Type",
				fields: [
					{ fieldname: "holiday_type_name", fieldtype: "Data", label: "Holiday Type Name", reqd: 1 },
					{ fieldname: "description", fieldtype: "Small Text", label: "Description" },
					{ fieldname: "color", fieldtype: "Color", label: "Color", default: "#1d4ed8" },
				],
				primary_action_label: "Save",
				async primary_action(vals) {
					d.hide();
					await HM.api("save_holiday_type", { payload: vals });
					frappe.show_alert({ message: "Holiday Type added.", indicator: "green" });
					render();
				},
			});
			d.show();
		});

		$root.find("#hm-save-settings").on("click", async () => {
			const updatedPerms = perms.map((row, idx) => {
				const copy = { ...row };
				$root.find(`.hm-perm-cb[data-idx="${idx}"]`).each(function () {
					copy[$(this).data("field")] = $(this).is(":checked") ? 1 : 0;
				});
				return copy;
			});
			await HM.api("save_settings_data", {
				payload: {
					precedence_configured: $root.find("#hm-s-prec-cfg").is(":checked") ? 1 : 0,
					precedence_order: $root.find("#hm-s-prec-order").val(),
					default_notify_employees: $root.find("#hm-s-ne").is(":checked") ? 1 : 0,
					default_notify_hr: $root.find("#hm-s-nh").is(":checked") ? 1 : 0,
					default_send_in_app: $root.find("#hm-s-ia").is(":checked") ? 1 : 0,
					default_send_email: $root.find("#hm-s-em").is(":checked") ? 1 : 0,
					role_permissions: updatedPerms,
				},
			});
			frappe.show_alert({ message: "Settings saved.", indicator: "green" });
			bootstrap = await HM.loadBootstrap();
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

frappe.pages["hm-settings"].on_page_show = function (wrapper) {
	if (wrapper._hmInit) wrapper._hmInit();
};
