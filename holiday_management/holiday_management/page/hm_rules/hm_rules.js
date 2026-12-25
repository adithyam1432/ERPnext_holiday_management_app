frappe.pages["hm-rules"].on_page_load = async function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: "Calendar Rules",
		single_column: true,
	});
	page.main.addClass("hm-shell");
	const $navMount = $(`<div></div>`).appendTo(page.main);
	const $root = $(`<div class="hm-container"></div>`).appendTo(page.main);

	let bootstrap = null;
	let activeTab = "rules"; // rules | sync | exceptions | lookup
	let syncFilters = { company: "", branch: "", department: "", as_on: frappe.datetime.get_today() };
	let previewData = null;
	let lookupEmployee = "";
	let lookupData = null;

	function actionBadge(action) {
		if (action === "Assign" || action === "New Effective Assignment") return HM.badge("Active").replace("Active", action);
		if (action === "Unchanged") return HM.badge("Neutral").replace("Neutral", "Unchanged");
		if (action === "Missing Rule" || action === "Same-Day Warning") return HM.badge("Pending").replace("Pending", action);
		return HM.badge("Failed").replace("Failed", action);
	}

	function openRuleDialog(existing = null) {
		const d = new frappe.ui.Dialog({
			title: existing ? `Edit Rule: ${existing.rule_name}` : "New Holiday Calendar Rule",
			fields: [
				{ fieldname: "rule_name", fieldtype: "Data", label: "Rule Name", reqd: 1, default: existing ? existing.rule_name : "", read_only: existing ? 1 : 0 },
				{
					fieldname: "company",
					fieldtype: "Link",
					options: "Company",
					label: "Company",
					reqd: 1,
					default: existing ? existing.company : "",
					onchange() {
						const comp = d.get_value("company");
						const curBr = d.get_value("branch");
						const bcMap = bootstrap.branch_company_map || {};
						if (curBr && bcMap[curBr] && bcMap[curBr] !== comp) {
							d.set_value("branch", "");
						}
						d.set_value("department", "");
					},
				},
				{
					fieldname: "branch",
					fieldtype: "Link",
					options: "Branch",
					label: "Branch (Optional)",
					default: existing ? existing.branch : "",
					get_query() {
						return {
							query: "holiday_management.api.holiday_api.branch_link_query",
							filters: { company: d.get_value("company") || "" },
						};
					},
					onchange() {
						d.set_value("department", "");
					},
				},
				{
					fieldname: "department",
					fieldtype: "Link",
					options: "Department",
					label: "Department (Optional)",
					default: existing ? existing.department : "",
					get_query() {
						return {
							query: "holiday_management.api.holiday_api.department_link_query",
							filters: {
								company: d.get_value("company") || "",
								branch: d.get_value("branch") || "",
							},
						};
					},
				},
				{ fieldname: "holiday_list", fieldtype: "Link", options: "Holiday List", label: "Standard Holiday List", reqd: 1, default: existing ? existing.holiday_list : "" },
				{ fieldname: "effective_from", fieldtype: "Date", label: "Effective From", reqd: 1, default: existing ? existing.effective_from : frappe.datetime.get_today() },
				{ fieldname: "effective_to", fieldtype: "Date", label: "Effective To (Optional)", default: existing ? existing.effective_to : "" },
				{ fieldname: "active", fieldtype: "Check", label: "Active", default: existing ? existing.active : 1 },
				{ fieldname: "notes", fieldtype: "Small Text", label: "Notes", default: existing ? existing.notes : "" },
			],
			primary_action_label: existing ? "Save Rule" : "Create Rule",
			async primary_action(vals) {
				await HM.api("save_calendar_rule", {
					payload: { ...vals, name: existing ? existing.name : null },
				});
				d.hide();
				frappe.show_alert({ message: "Holiday Calendar Rule saved.", indicator: "green" });
				render();
			},
		});
		d.show();
	}

	async function renderRulesTab() {
		const rules = await HM.api("list_calendar_rules", {});
		const perms = bootstrap.permissions || {};

		const rowsHtml = rules.length
			? rules
					.map(
						(r, idx) => `
				<tr>
					<td><strong>${HM.esc(r.rule_name)}</strong></td>
					<td>${HM.esc(r.company)}</td>
					<td>${HM.esc(r.branch || "All")}</td>
					<td>${HM.esc(r.department || "All")}</td>
					<td><a class="hm-link" href="/app/holiday-list/${encodeURIComponent(r.holiday_list)}">${HM.esc(r.holiday_list)}</a></td>
					<td>${HM.esc(r.specificity_label)}</td>
					<td>${HM.esc(HM.formatDate(r.effective_from))}${r.effective_to ? ` → ${HM.esc(HM.formatDate(r.effective_to))}` : ""}</td>
					<td>${r.active ? HM.badge("Active") : HM.badge("Inactive")}</td>
					<td>
						<div class="hm-actions">
							${perms.edit ? `<button class="hm-btn hm-btn-sm hm-edit-rule" data-idx="${idx}">Edit</button>` : ""}
							${perms.delete ? `<button class="hm-btn hm-btn-sm hm-btn-danger hm-del-rule" data-name="${HM.esc(r.name)}">Delete</button>` : ""}
						</div>
					</td>
				</tr>`
					)
					.join("")
			: `<tr><td colspan="9"><div class="hm-empty"><div class="hm-empty-title">No Holiday Calendar Rules defined yet</div>Create rules mapping Company, Branch, and Department directly to standard ERPNext Holiday Lists.</div></td></tr>`;

		return {
			html: `
				<div class="hm-card">
					<div class="hm-card-title">
						<span>Holiday Calendar Rules (${rules.length})</span>
						${perms.create ? `<button id="hm-new-rule" class="hm-btn hm-btn-primary hm-btn-sm">+ New Rule</button>` : ""}
					</div>
					<p class="hm-subtitle" style="margin-bottom:16px;">
						Matching priority: <strong>Company + Branch + Department</strong> → <strong>Company + Branch</strong> or <strong>Company + Department</strong> → <strong>Company only</strong>. Equal specificity stops with a clear error.
					</p>
					<div class="hm-table-wrap">
						<table class="hm-table">
							<thead>
								<tr><th>Rule</th><th>Company</th><th>Branch</th><th>Department</th><th>Holiday List</th><th>Priority Scope</th><th>Effective Period</th><th>Status</th><th>Actions</th></tr>
							</thead>
							<tbody>${rowsHtml}</tbody>
						</table>
					</div>
				</div>
			`,
			bind() {
				$root.find("#hm-new-rule").on("click", () => openRuleDialog(null));
				$root.find(".hm-edit-rule").on("click", function () {
					openRuleDialog(rules[Number($(this).data("idx"))]);
				});
				$root.find(".hm-del-rule").on("click", async function () {
					const name = $(this).data("name");
					const ok = await HM.confirm({
						title: "Delete Calendar Rule?",
						message: `Remove rule "${name}"? Existing submitted Holiday List Assignments will remain untouched.`,
						primaryLabel: "Delete Rule",
						secondaryLabel: "Cancel",
						isDanger: true,
					});
					if (!ok) return;
					await HM.api("delete_calendar_rule", { rule_name: name });
					frappe.show_alert({ message: "Rule deleted.", indicator: "green" });
					render();
				});
			},
		};
	}

	async function renderSyncTab(onlyExceptions = false) {
		if (!previewData) {
			previewData = await HM.api("preview_rule_sync", syncFilters);
		}
		const perms = bootstrap.permissions || {};
		const c = previewData.counts || {};
		const rows = onlyExceptions
			? (previewData.rows || []).filter((r) => !["Assign", "New Effective Assignment", "Unchanged"].includes(r.action))
			: previewData.rows || [];

		const rowsHtml = rows.length
			? rows
					.map(
						(r) => `
				<tr>
					<td>${HM.esc(r.employee)}</td>
					<td><strong>${HM.esc(r.employee_name)}</strong></td>
					<td>${HM.esc(r.company)}</td>
					<td>${HM.esc(r.branch || "—")}</td>
					<td>${HM.esc(r.department || "—")}</td>
					<td>${HM.esc(r.proposed_holiday_list || "—")}</td>
					<td>${HM.esc(r.effective_from ? HM.formatDate(r.effective_from) : "—")}</td>
					<td>${actionBadge(r.action)}</td>
					<td style="font-size:12.5px;max-width:260px;">${HM.esc(r.message)}</td>
				</tr>`
					)
					.join("")
			: `<tr><td colspan="9"><div class="hm-empty">${onlyExceptions ? "No missing rules, conflicts, or warnings found." : "No active employees found matching filters."}</div></td></tr>`;

		return {
			html: `
				<div class="hm-card">
					<div class="hm-card-title">
						<span>${onlyExceptions ? "Employees Missing a Rule & Exceptions" : "Preview / Dry-Run Bulk Sync"}</span>
						<div class="hm-actions">
							${perms.export_excel ? `<button id="hm-rule-dl-exc" class="hm-btn hm-btn-sm">Export Exceptions</button>` : ""}
							${
								!onlyExceptions && perms.approve && c.assign > 0
									? `<button id="hm-rule-run-sync" class="hm-btn hm-btn-primary hm-btn-sm">Confirm & Sync (${c.assign})</button>`
									: ""
							}
						</div>
					</div>

					<div class="hm-form-grid" style="margin-bottom:18px;">
						<div class="hm-field">
							<label>Company</label>
							<select id="hm-rs-company">
								<option value="">All Companies</option>
								${(bootstrap.companies || []).map((co) => `<option value="${HM.esc(co)}" ${syncFilters.company === co ? "selected" : ""}>${HM.esc(co)}</option>`).join("")}
							</select>
						</div>
						<div class="hm-field">
							<label>Branch</label>
							<select id="hm-rs-branch">
								<option value="">All Branches</option>
								${(bootstrap.branches || [])
									.filter((br) => !syncFilters.company || !(bootstrap.branch_company_map || {})[br] || (bootstrap.branch_company_map || {})[br] === syncFilters.company)
									.map((br) => `<option value="${HM.esc(br)}" ${syncFilters.branch === br ? "selected" : ""}>${HM.esc(br)}</option>`)
									.join("")}
							</select>
						</div>
						<div class="hm-field">
							<label>Department</label>
							<select id="hm-rs-dept">
								<option value="">All Departments</option>
								${(() => {
									const bdMap = bootstrap.branch_departments_map || {};
									const mapped = syncFilters.branch ? bdMap[syncFilters.branch] || [] : [];
									const opts = (bootstrap.departments || []).filter((d) => {
										if (syncFilters.company && d.company !== syncFilters.company) return false;
										if (mapped.length && !mapped.includes(d.name)) return false;
										return true;
									});
									return opts
										.map((d) => `<option value="${HM.esc(d.name)}" ${syncFilters.department === d.name ? "selected" : ""}>${HM.esc(d.name)}</option>`)
										.join("");
								})()}
							</select>
						</div>
						<div class="hm-field">
							<label>Effective Date</label>
							<input id="hm-rs-date" type="date" value="${HM.esc(syncFilters.as_on)}">
						</div>
					</div>

					<div class="hm-kpi-strip">
						<div class="hm-kpi-cell"><div class="hm-kpi-label">Active Employees</div><div class="hm-kpi-value">${c.total || 0}</div></div>
						<div class="hm-kpi-cell is-success"><div class="hm-kpi-label">To Assign</div><div class="hm-kpi-value">${c.assign || 0}</div></div>
						<div class="hm-kpi-cell"><div class="hm-kpi-label">Unchanged</div><div class="hm-kpi-value">${c.unchanged || 0}</div></div>
						<div class="hm-kpi-cell is-warning"><div class="hm-kpi-label">Missing Rule</div><div class="hm-kpi-value">${c.missing_rule || 0}</div></div>
						<div class="hm-kpi-cell ${c.conflict ? "is-danger" : ""}"><div class="hm-kpi-label">Conflicts</div><div class="hm-kpi-value">${c.conflict || 0}</div></div>
						<div class="hm-kpi-cell ${c.same_day_warning ? "is-warning" : ""}"><div class="hm-kpi-label">Same-Day Warnings</div><div class="hm-kpi-value">${c.same_day_warning || 0}</div></div>
					</div>

					<div class="hm-scroll-table">
						<table class="hm-table">
							<thead>
								<tr><th>Employee ID</th><th>Name</th><th>Company</th><th>Branch</th><th>Department</th><th>Proposed List</th><th>Effective From</th><th>Status</th><th>Details</th></tr>
							</thead>
							<tbody>${rowsHtml}</tbody>
						</table>
					</div>
				</div>
			`,
			bind() {
				const refreshNow = async () => {
					previewData = await HM.api("preview_rule_sync", syncFilters);
					render();
				};
				$root.find("#hm-rs-company").on("change", function () {
					syncFilters.company = $(this).val();
					syncFilters.branch = "";
					syncFilters.department = "";
					refreshNow();
				});
				$root.find("#hm-rs-branch").on("change", function () {
					syncFilters.branch = $(this).val();
					syncFilters.department = "";
					refreshNow();
				});
				$root.find("#hm-rs-dept").on("change", function () {
					syncFilters.department = $(this).val();
					refreshNow();
				});
				$root.find("#hm-rs-date").on("change", function () {
					syncFilters.as_on = $(this).val();
					refreshNow();
				});
				$root.find("#hm-rule-dl-exc").on("click", () => {
					HM.downloadUrl("download_rule_sync_exceptions", syncFilters);
				});
				$root.find("#hm-rule-run-sync").on("click", async () => {
					const ok = await HM.confirm({
						title: "Run Bulk Holiday List Assignment?",
						message: `Create standard Holiday List Assignment records for ${c.assign} employee(s)? Historical submitted assignments will be preserved and unchanged employees skipped.`,
						primaryLabel: "Confirm & Assign",
						secondaryLabel: "Go Back",
					});
					if (!ok) return;
					const res = await HM.api("run_rule_sync", syncFilters);
					if (res.status === "queued") {
						frappe.msgprint(res.message);
					} else {
						frappe.show_alert({
							message: `Sync complete: ${res.created} assigned, ${res.unchanged} unchanged, ${res.exception_count} exception(s).`,
							indicator: res.exception_count ? "orange" : "green",
						});
					}
					previewData = await HM.api("preview_rule_sync", syncFilters);
					render();
				});
			},
		};
	}

	function renderLookupTab() {
		let detailHtml = `<div class="hm-empty">Enter an Employee ID above to review their current, historical, and future Holiday List Assignments.</div>`;
		if (lookupData) {
			const e = lookupData.employee;
			const rm = lookupData.rule_match || {};
			const rows = (lookupData.assignments || []).length
				? lookupData.assignments
						.map(
							(a) => `
					<tr>
						<td><a class="hm-link" href="/app/holiday-list-assignment/${encodeURIComponent(a.name)}">${HM.esc(a.name)}</a></td>
						<td><a class="hm-link" href="/app/holiday-list/${encodeURIComponent(a.holiday_list)}">${HM.esc(a.holiday_list)}</a></td>
						<td>${HM.esc(HM.formatDate(a.from_date))}</td>
						<td>${HM.badge(a.period === "Current" ? "Active" : a.period === "Future" ? "Preview" : "Neutral").replace(/Active|Preview|Neutral/, a.period)}</td>
					</tr>`
						)
						.join("")
				: `<tr><td colspan="4" class="hm-empty">No submitted Holiday List Assignments found for this employee.</td></tr>`;

			const ruleLabel =
				rm.rule_name ||
				(rm.status === "missing_rule"
					? "No Rule Active Today"
					: rm.status === "conflict"
					? "Conflict Error"
					: "—");

			detailHtml = `
				<div class="hm-kpi-grid" style="margin-top:16px;">
					<div class="hm-kpi">
						<div class="hm-kpi-label">Employee</div>
						<div style="font-size:15px;font-weight:600;"><a class="hm-link" href="/desk/employee/${encodeURIComponent(e.name)}">${HM.esc(e.employee_name)}</a></div>
						<div style="font-size:12px;color:#737373;margin-top:2px;">${HM.esc(e.company)} · ${HM.esc(e.branch || "No Branch")} · ${HM.esc(e.department || "No Dept")}</div>
					</div>
					<div class="hm-kpi is-success">
						<div class="hm-kpi-label">Effective Today</div>
						<div style="font-size:15px;font-weight:600;">${HM.esc(lookupData.effective_today || "None Assigned")}</div>
					</div>
					<div class="hm-kpi">
						<div class="hm-kpi-label">Matching Rule (Today)</div>
						<div style="font-size:14px;font-weight:600;">${HM.esc(ruleLabel)}</div>
						<div style="font-size:12px;color:#737373;margin-top:2px;">${HM.esc(rm.specificity_label || rm.message || "")}</div>
					</div>
				</div>
				<div class="hm-table-wrap">
					<table class="hm-table">
						<thead><tr><th>Assignment ID</th><th>Holiday List</th><th>Effective From</th><th>Period</th></tr></thead>
						<tbody>${rows}</tbody>
					</table>
				</div>
			`;
		}

		return {
			html: `
				<div class="hm-card">
					<div class="hm-card-title">Review Employee Current & Future Assignment</div>
					<div style="display:flex;gap:12px;width:100%;">
						<input id="hm-lookup-emp" class="hm-field-input" placeholder="Enter Employee ID (e.g. HR-EMP-00419)" value="${HM.esc(lookupEmployee)}" style="flex:1;min-height:44px;padding:10px 14px;border:1px solid #d9d9d9;border-radius:8px;font-size:14px;">
						<button id="hm-lookup-btn" class="hm-btn hm-btn-primary" style="min-width:120px;height:44px;">Check</button>
					</div>
					${detailHtml}
				</div>
			`,
			bind() {
				$root.find("#hm-lookup-btn").on("click", async () => {
					lookupEmployee = ($root.find("#hm-lookup-emp").val() || "").trim();
					if (!lookupEmployee) return;
					lookupData = await HM.api("get_employee_assignment_overview", { employee: lookupEmployee });
					render();
				});
			},
		};
	}

	async function render() {
		const warnings = bootstrap.shift_type_warnings || [];
		const warningHtml = warnings.length
			? `<div class="hm-alert hm-alert-warning">
				<strong>Shift Type Override Warning (${warnings.length}):</strong>
				${warnings.map((w) => HM.esc(w.message)).join("<br>")}
			</div>`
			: "";

		const tabView =
			activeTab === "rules"
				? await renderRulesTab()
				: activeTab === "sync"
				? await renderSyncTab(false)
				: activeTab === "exceptions"
				? await renderSyncTab(true)
				: renderLookupTab();

		$navMount.html(HM.renderNav("hm-rules", bootstrap));
		$root.html(`
			<div class="hm-header">
				<div>
					<h1 class="hm-title">Calendar Rules</h1>
					<p class="hm-subtitle">Map Company, Branch, and Department to standard ERPNext Holiday Lists and assign safely.</p>
				</div>
				<div class="hm-actions">
					<a href="/app/holiday-list" class="hm-btn hm-btn-sm">Holiday Lists</a>
					<a href="/app/holiday-list-assignment" class="hm-btn hm-btn-sm">Holiday List Assignments</a>
				</div>
			</div>

			${warningHtml}

			<div class="hm-tabs">
				<button class="hm-tab ${activeTab === "rules" ? "active" : ""}" data-tab="rules">Rules</button>
				<button class="hm-tab ${activeTab === "sync" ? "active" : ""}" data-tab="sync">Sync & Preview</button>
				<button class="hm-tab ${activeTab === "exceptions" ? "active" : ""}" data-tab="exceptions">Missing Rules & Exceptions</button>
				<button class="hm-tab ${activeTab === "lookup" ? "active" : ""}" data-tab="lookup">Employee Lookup</button>
			</div>

			${tabView.html}
		`);

		$root.find(".hm-tab").on("click", function () {
			activeTab = $(this).data("tab");
			render();
		});
		tabView.bind();
	}

	async function init() {
		bootstrap = await HM.loadBootstrap();
		await render();
	}

	wrapper._hmInit = init;
	await init();
};

frappe.pages["hm-rules"].on_page_show = function (wrapper) {
	if (wrapper._hmInit) wrapper._hmInit();
};
