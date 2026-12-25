/* Holiday Management - Shared UI Helpers */

window.HM = window.HM || {};

HM.esc = function (str) {
	return frappe.utils.escape_html(str == null ? "" : String(str));
};

HM.api = function (method, args = {}) {
	return frappe
		.call({
			method: `holiday_management.api.holiday_api.${method}`,
			args,
		})
		.then((r) => r.message);
};

HM.loadBootstrap = async function () {
	const data = await HM.api("get_bootstrap_data");
	HM._bootstrap = data;
	return data;
};

HM.badge = function (label) {
	const key = String(label || "Neutral").toLowerCase().replace(/\s+/g, "-");
	const cls =
		["draft", "preview", "approved", "assigned", "sent", "failed", "pending", "active", "inactive", "removed"].includes(
			key
		)
			? `hm-badge-${key}`
			: "hm-badge-neutral";
	return `<span class="hm-badge ${cls}">${HM.esc(label || "")}</span>`;
};

HM.renderNav = function (activePage, bootstrap) {
	const perms = (bootstrap && bootstrap.permissions) || {};
	const isAdmin = bootstrap && bootstrap.is_admin;

	const items = [
		{ id: "hm-dashboard", label: "Dashboard", show: true },
		{ id: "hm-rules", label: "Calendar Rules", show: true },
		{ id: "hm-calendars", label: "Holiday Calendars", show: true },
		{
			id: "hm-create-calendar",
			label: "Create Calendar",
			show: Boolean(perms.create || perms.import_excel || perms.copy_calendar),
		},
		{ id: "hm-reports", label: "Reports", show: Boolean(perms.view_reports) },
		{
			id: "hm-history",
			label: "History",
			show: Boolean(perms.view_history || perms.view_notification_history),
		},
		{ id: "hm-settings", label: "Settings", show: Boolean(isAdmin) },
	];

	const links = items
		.filter((i) => i.show)
		.map(
			(i) =>
				`<a href="/app/${i.id}" class="${i.id === activePage ? "active" : ""}">${HM.esc(i.label)}</a>`
		)
		.join("");

	return `
		<nav class="hm-nav" aria-label="Holiday Management">
			<div class="hm-nav-inner">
				<div class="hm-nav-brand">
					<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
						<rect x="3" y="4" width="18" height="18" rx="2"></rect>
						<line x1="16" y1="2" x2="16" y2="6"></line>
						<line x1="8" y1="2" x2="8" y2="6"></line>
						<line x1="3" y1="10" x2="21" y2="10"></line>
					</svg>
					Holiday Management
				</div>
				<div class="hm-nav-links">${links}</div>
			</div>
		</nav>
	`;
};

HM.confirm = function ({ title, message, primaryLabel = "Confirm", secondaryLabel = "Go Back", isDanger = false }) {
	return new Promise((resolve) => {
		const d = new frappe.ui.Dialog({
			title,
			fields: [{ fieldtype: "HTML", fieldname: "msg", options: `<p style="font-size:14px;line-height:1.5;color:#334155;">${HM.esc(message)}</p>` }],
			primary_action_label: primaryLabel,
			secondary_action_label: secondaryLabel,
			primary_action() {
				d.hide();
				resolve(true);
			},
			secondary_action() {
				d.hide();
				resolve(false);
			},
		});
		if (isDanger && d.$wrapper) {
			d.get_primary_btn().removeClass("btn-primary").addClass("btn-danger");
		}
		d.show();
	});
};

HM.notificationOptionsHtml = function (prefix, defaults = {}, emailConfigured = false) {
	const emp = defaults.notify_employees ? "checked" : "";
	const hr = defaults.notify_hr ? "checked" : "";
	const inApp = defaults.send_in_app !== false ? "checked" : "";
	const email = defaults.send_email ? "checked" : "";
	const emailNote = emailConfigured
		? `<div class="hm-notif-ready">Email ready</div>`
		: `<div class="hm-notif-fallback">Email not configured — in-app fallback active</div>`;
	return `
		<div class="hm-notif-box">
			<h4>Who Should Be Notified?</h4>
			<p class="hm-notif-hint">Notifications are sent only after the action succeeds. You will not be notified of your own change.</p>
			<div class="hm-notif-section-label">Recipients</div>
			<div class="hm-notif-grid">
				<label class="hm-checkbox-row"><input type="checkbox" id="${prefix}-notify-employees" ${emp}><span>Notify all affected employees</span></label>
				<label class="hm-checkbox-row"><input type="checkbox" id="${prefix}-notify-hr" ${hr}><span>Notify relevant HR users</span></label>
			</div>
			<div class="hm-notif-divider"></div>
			<div class="hm-notif-section-label">Channels</div>
			<div class="hm-notif-grid">
				<label class="hm-checkbox-row"><input type="checkbox" id="${prefix}-send-in-app" ${inApp}><span>ERPNext in-app notification</span></label>
				<label class="hm-checkbox-row"><input type="checkbox" id="${prefix}-send-email" ${email}><span>Email notification</span></label>
				${emailNote}
			</div>
		</div>
	`;
};

HM.readNotificationOptions = function ($container, prefix) {
	return {
		notify_employees: $container.find(`#${prefix}-notify-employees`).is(":checked") ? 1 : 0,
		notify_hr: $container.find(`#${prefix}-notify-hr`).is(":checked") ? 1 : 0,
		send_in_app: $container.find(`#${prefix}-send-in-app`).is(":checked") ? 1 : 0,
		send_email: $container.find(`#${prefix}-send-email`).is(":checked") ? 1 : 0,
	};
};

HM.downloadUrl = function (method, params = {}) {
	const qs = new URLSearchParams(params).toString();
	const url = `/api/method/holiday_management.api.holiday_api.${method}${qs ? "?" + qs : ""}`;
	window.open(url, "_blank");
};

HM.formatDate = function (val) {
	if (!val) return "—";
	try {
		return frappe.datetime.str_to_user(val);
	} catch (e) {
		return val;
	}
};

HM.fileToBase64 = function (file) {
	return new Promise((resolve, reject) => {
		const reader = new FileReader();
		reader.onload = () => {
			const res = String(reader.result || "");
			const idx = res.indexOf(",");
			resolve(idx >= 0 ? res.slice(idx + 1) : res);
		};
		reader.onerror = reject;
		reader.readAsDataURL(file);
	});
};

HM.multiSelectHtml = function ({ id, options = [], selected = [], placeholder = "Select options...", emptyText = "No options available." }) {
	const summary = selected.length
		? selected.length <= 2
			? `<span class="hm-ms-summary">${selected.map(HM.esc).join(", ")}</span>`
			: `<span class="hm-ms-summary">${selected.length} selected (${selected.slice(0, 2).map(HM.esc).join(", ")} +${selected.length - 2})</span>`
		: `<span class="hm-ms-placeholder">${HM.esc(placeholder)}</span>`;

	const itemsHtml = options.length
		? options
				.map((opt) => {
					const val = typeof opt === "string" ? opt : opt.value;
					const label = typeof opt === "string" ? opt : opt.label;
					const checked = selected.includes(val) ? "checked" : "";
					return `<label class="hm-ms-item" data-search="${HM.esc(String(label).toLowerCase())}"><input type="checkbox" value="${HM.esc(val)}" ${checked}><span>${HM.esc(label)}</span></label>`;
				})
				.join("")
		: `<div class="hm-ms-empty">${HM.esc(emptyText)}</div>`;

	const tagsHtml = selected.length
		? `<div class="hm-ms-tags">${selected
				.map((v) => `<span class="hm-ms-tag">${HM.esc(v)}<button type="button" class="hm-ms-remove" data-val="${HM.esc(v)}" aria-label="Remove">×</button></span>`)
				.join("")}</div>`
		: "";

	return `
		<div class="hm-ms" id="${HM.esc(id)}">
			<button type="button" class="hm-ms-trigger">
				${summary}
				<span style="color:#737373;font-size:11px;">▾</span>
			</button>
			<div class="hm-ms-panel">
				<div class="hm-ms-head">
					<input type="text" class="hm-ms-search" placeholder="Search...">
					<div class="hm-ms-actions">
						<span>${selected.length} of ${options.length} selected</span>
						<span>
							<button type="button" class="hm-ms-all">Select all</button>
							<button type="button" class="hm-ms-clear">Clear</button>
						</span>
					</div>
				</div>
				<div class="hm-ms-list">${itemsHtml}</div>
			</div>
		</div>
		${tagsHtml}
	`;
};

HM.bindMultiSelect = function ($root, id, selected, onChange) {
	const $ms = $root.find(`#${id}`);
	if (!$ms.length) return;

	const current = () => [...selected];
	const emit = (next) => {
		selected.splice(0, selected.length, ...next);
		onChange(current());
	};

	$ms.find(".hm-ms-trigger").on("click", function (e) {
		e.stopPropagation();
		const isOpen = $ms.hasClass("open");
		$root.find(".hm-ms.open").removeClass("open");
		if (!isOpen) {
			$ms.addClass("open");
			$ms.find(".hm-ms-search").trigger("focus");
		}
	});

	$ms.find(".hm-ms-panel").on("click", (e) => e.stopPropagation());

	$ms.find(".hm-ms-search").on("input", function () {
		const q = ($(this).val() || "").trim().toLowerCase();
		$ms.find(".hm-ms-item").each(function () {
			const hay = $(this).data("search") || "";
			$(this).toggle(!q || String(hay).includes(q));
		});
	});

	$ms.find(".hm-ms-item input[type='checkbox']").on("change", function () {
		const v = $(this).val();
		const next = new Set(selected);
		if ($(this).is(":checked")) next.add(v);
		else next.delete(v);
		emit([...next]);
	});

	$ms.find(".hm-ms-all").on("click", function () {
		const all = [];
		$ms.find(".hm-ms-item:visible input[type='checkbox']").each(function () {
			all.push($(this).val());
		});
		emit([...new Set([...selected, ...all])]);
	});

	$ms.find(".hm-ms-clear").on("click", () => emit([]));

	$ms.next(".hm-ms-tags").find(".hm-ms-remove").on("click", function () {
		const v = $(this).data("val");
		emit(selected.filter((x) => x !== v));
	});

	$(document).off(`click.hmms_${id}`).on(`click.hmms_${id}`, () => $ms.removeClass("open"));
};
