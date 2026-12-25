frappe.pages["hm-create-calendar"].on_page_load = async function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: "Create Holiday Calendar",
		single_column: true,
	});
	page.main.addClass("hm-shell");
	const $navMount = $(`<div></div>`).appendTo(page.main);
	const $root = $(`<div class="hm-container"></div>`).appendTo(page.main);

	let bootstrap = null;
	let mode = "manual"; // manual | excel | copy
	let step = 1;
	let inlineError = "";
	let state = {
		name: null,
		calendar_name: "",
		calendar_year: new Date().getFullYear() + 1,
		description: "",
		source_holiday_list: null,
		companies: [],
		branches: [],
		departments: [],
		holidays: [],
		preview: null,
		importResult: null,
	};

	let previewFilters = { search: "", department: "", branch: "", status: "" };

	function getQueryParam(key) {
		return new URLSearchParams(window.location.search).get(key);
	}

	async function loadExistingDraft(name) {
		const doc = await HM.api("get_calendar_detail", { calendar_name: name });
		state.name = doc.name;
		state.calendar_name = doc.calendar_name;
		state.calendar_year = doc.calendar_year;
		state.description = doc.description || "";
		state.source_holiday_list = doc.source_holiday_list || null;
		state.companies = (doc.companies || []).map((c) => c.company);
		state.branches = (doc.branches || []).map((b) => b.branch);
		state.departments = (doc.departments || []).map((d) => d.department);
		state.holidays = (doc.holidays || []).map((h) => ({
			row_uid: h.row_uid,
			holiday_name: h.holiday_name,
			holiday_date: h.holiday_date,
			description: h.description || "",
			holiday_type: h.holiday_type,
			duration: h.duration,
			status: h.status,
			company: h.company || "",
			branch: h.branch || "",
			department: h.department || "",
		}));
		if (doc.latest_preview) {
			state.preview = await HM.api("get_preview", { preview_name: doc.latest_preview });
			step = 4;
		} else {
			step = 1;
		}
		mode = "manual";
	}

	function renderModeTabs() {
		const perms = bootstrap.permissions || {};
		return `
			<div class="hm-tabs">
				${perms.create ? `<button class="hm-tab ${mode === "manual" ? "active" : ""}" data-mode="manual">Create Manually</button>` : ""}
				${perms.copy_calendar ? `<button class="hm-tab ${mode === "copy" ? "active" : ""}" data-mode="copy">Copy Previous Year</button>` : ""}
			</div>
		`;
	}

	function renderStepBar() {
		const steps = [
			{ n: 1, label: "Details" },
			{ n: 2, label: "Branches" },
			{ n: 3, label: "Holidays" },
			{ n: 4, label: "Employees" },
			{ n: 5, label: "Approve" },
		];
		return `
			<div class="hm-steps">
				${steps
					.map(
						(s, idx) => `
					<div class="hm-step ${s.n === step ? "active" : s.n < step ? "done" : ""}" data-step="${s.n}">
						<span class="hm-step-num">${s.n < step ? "✓" : s.n}</span>
						<span>${HM.esc(s.label)}</span>
					</div>
					${idx < steps.length - 1 ? `<div class="hm-step-line ${s.n < step ? "done" : ""}"></div>` : ""}`
					)
					.join("")}
			</div>
		`;
	}

	async function saveDraftQuiet() {
		const res = await HM.api("save_draft_calendar", {
			payload: {
				name: state.name,
				calendar_name: state.calendar_name,
				calendar_year: state.calendar_year,
				description: state.description,
				source_holiday_list: state.source_holiday_list || null,
				companies: state.companies,
				branches: state.branches,
				departments: state.departments,
				holidays: state.holidays,
			},
		});
		state.name = res.name;
		return res;
	}

	function renderManualStep() {
		const perms = bootstrap.permissions || {};

		if (step === 1) {
			const hasCompanies = (bootstrap.companies || []).length > 0;
			const companySection = hasCompanies
				? `<div class="hm-chips" id="hm-company-chips">
					${bootstrap.companies
						.map(
							(c) => `<div class="hm-chip ${state.companies.includes(c) ? "selected" : ""}" data-val="${HM.esc(c)}">${HM.esc(c)}</div>`
						)
						.join("")}
				</div>`
				: `<div class="hm-empty-box">
					<span>No company exists in ERPNext yet. Add a company first to create holiday calendars.</span>
					<a href="/app/company/new-company" class="hm-btn hm-btn-sm">Add Company →</a>
				</div>`;

			return `
				<div class="hm-card">
					<div class="hm-card-title">Step 1 · Calendar Details</div>
					${inlineError ? `<div class="hm-inline-error">${HM.esc(inlineError)}</div>` : ""}
					<div class="hm-form-grid">
						<div class="hm-field">
							<label>Calendar Name *</label>
							<input id="hm-f-name" placeholder="e.g. India Office Holidays 2027" value="${HM.esc(state.calendar_name)}">
						</div>
						<div class="hm-field">
							<label>Calendar Year *</label>
							<input id="hm-f-year" type="number" value="${HM.esc(state.calendar_year)}">
						</div>
					</div>
					<div class="hm-field" style="margin-top:18px;">
						<label>Company / Companies *</label>
						${companySection}
					</div>
					<div class="hm-field" style="margin-top:18px;">
						<label>Description</label>
						<textarea id="hm-f-desc" rows="2" placeholder="Optional note about this holiday calendar...">${HM.esc(state.description)}</textarea>
					</div>
					<div class="hm-footer-bar">
						<button id="hm-save-draft" class="hm-btn">Save as Draft</button>
						<button id="hm-next-2" class="hm-btn hm-btn-primary">Continue →</button>
					</div>
				</div>
			`;
		}

		if (step === 2) {
			const bcMap = bootstrap.branch_company_map || {};
			const bdMap = bootstrap.branch_departments_map || {};

			// Suggest ONLY branches belonging to selected company/companies
			const filteredBranches = (bootstrap.branches || []).filter((b) => {
				if (!state.companies.length) return true;
				const mappedComp = bcMap[b];
				return !mappedComp || state.companies.includes(mappedComp);
			});

			// Suggest ONLY departments belonging to selected company + branch(es)
			let branchMappedDepts = null;
			if (state.branches.length) {
				const union = new Set();
				let anyBranchHasMappings = false;
				state.branches.forEach((b) => {
					const list = bdMap[b] || [];
					if (list.length) {
						anyBranchHasMappings = true;
						list.forEach((d) => union.add(d));
					}
				});
				if (anyBranchHasMappings) {
					branchMappedDepts = union;
				}
			}

			const filteredDepts = (bootstrap.departments || []).filter((d) => {
				if (state.companies.length && !state.companies.includes(d.company)) return false;
				if (branchMappedDepts && !branchMappedDepts.has(d.name)) return false;
				return true;
			});

			return `
				<div class="hm-card">
					<div class="hm-card-title">Step 2 · Who Gets These Holidays?</div>
					<p class="hm-subtitle" style="margin-bottom:18px;">Use the checkbox dropdowns to pick specific branches and departments. Suggestions automatically filter based on your selection. Leave blank to include all.</p>

					<div class="hm-two-col">
						<div class="hm-field">
							<label>Branches (Optional)${state.companies.length ? ` — for ${HM.esc(state.companies.join(", "))}` : ""}</label>
							${HM.multiSelectHtml({
								id: "hm-ms-branches",
								options: filteredBranches,
								selected: state.branches,
								placeholder: "Select branches (optional)...",
								emptyText: "No branches linked to the selected company.",
							})}
						</div>

						<div class="hm-field">
							<label>Departments (Optional)${state.branches.length ? " — for selected branch" : ""}</label>
							${HM.multiSelectHtml({
								id: "hm-ms-depts",
								options: filteredDepts.map((d) => d.name),
								selected: state.departments,
								placeholder: "Select departments (optional)...",
								emptyText: "No departments mapped for this selection.",
							})}
						</div>
					</div>

					<div class="hm-footer-bar">
						<button id="hm-prev-1" class="hm-btn">← Back</button>
						<div class="hm-actions">
							<button id="hm-save-draft" class="hm-btn">Save as Draft</button>
							<button id="hm-next-3" class="hm-btn hm-btn-primary">Continue →</button>
						</div>
					</div>
				</div>
			`;
		}

		if (step === 3) {
			const hRows = state.holidays.length
				? state.holidays
						.map(
							(h, i) => `
					<tr>
						<td><strong>${HM.esc(h.holiday_name)}</strong>${h.description ? `<div style="font-size:12px;color:#64748b;">${HM.esc(h.description)}</div>` : ""}</td>
						<td>${HM.esc(HM.formatDate(h.holiday_date))}</td>
						<td>${HM.esc(h.holiday_type)}</td>
						<td>${HM.esc(h.duration)}</td>
						<td>${HM.badge(h.status)}</td>
						<td>
							<div class="hm-actions">
								<button class="hm-btn hm-btn-sm hm-edit-row" data-idx="${i}">Edit</button>
								<button class="hm-btn hm-btn-sm hm-btn-danger hm-remove-row" data-idx="${i}">Delete</button>
							</div>
						</td>
					</tr>`
						)
						.join("")
				: `<tr><td colspan="6"><div class="hm-empty">No holidays added yet. Click <strong>Add Holiday</strong> below to begin.</div></td></tr>`;

			return `
				<div class="hm-card">
					<div class="hm-card-title">
						<span>Step 3 — Add Holidays (${state.holidays.length})</span>
						<div class="hm-actions">
							<button id="hm-new-hl-btn" class="hm-btn hm-btn-sm">+ Add Holiday List</button>
							<button id="hm-load-hl-btn" class="hm-btn hm-btn-sm">Load from Holiday List</button>
							<button id="hm-add-hol-btn" class="hm-btn hm-btn-primary hm-btn-sm">+ Add Holiday</button>
						</div>
					</div>
					${
						state.source_holiday_list
							? `<div style="margin:-4px 0 14px;font-size:12.5px;color:#525252;">
								Linked Holiday List: <a href="/app/holiday-list/${encodeURIComponent(state.source_holiday_list)}" style="color:#171717;font-weight:550;text-decoration:underline;text-decoration-color:#d4d4d4;">${HM.esc(state.source_holiday_list)}</a>
								<span style="color:#737373;">— future edits to this list will ask permission and sync here automatically.</span>
							</div>`
							: ""
					}
					<div class="hm-table-wrap hm-scroll-table">
						<table class="hm-table">
							<thead>
								<tr><th>Holiday Name</th><th>Date</th><th>Holiday Type</th><th>Duration</th><th>Status</th><th>Actions</th></tr>
							</thead>
							<tbody>${hRows}</tbody>
						</table>
					</div>
					<div class="hm-footer-bar">
						<button id="hm-prev-2" class="hm-btn">← Back</button>
						<div class="hm-actions">
							<button id="hm-save-draft" class="hm-btn">Save as Draft</button>
							<button id="hm-next-4" class="hm-btn hm-btn-primary">Review Employees →</button>
						</div>
					</div>
				</div>
			`;
		}

		if (step === 4) {
			const p = state.preview || {};
			const emps = p.employees || [];
			const filtered = emps.filter((e) => {
				if (previewFilters.search) {
					const q = previewFilters.search.toLowerCase();
					if (
						!(e.employee || "").toLowerCase().includes(q) &&
						!(e.employee_name || "").toLowerCase().includes(q)
					)
						return false;
				}
				if (previewFilters.department && e.department !== previewFilters.department) return false;
				if (previewFilters.branch && e.branch !== previewFilters.branch) return false;
				if (previewFilters.status === "included" && !e.included) return false;
				if (previewFilters.status === "excluded" && e.included) return false;
				if (previewFilters.status === "manual_skipped" && e.selection_source !== "Manual Assignment Skipped") return false;
				return true;
			});

			const empRows = filtered.length
				? filtered
						.map(
							(e) => `
					<tr>
						<td>${HM.esc(e.employee)}</td>
						<td><strong>${HM.esc(e.employee_name)}</strong></td>
						<td>${HM.esc(e.department || "—")}</td>
						<td>${HM.esc(e.branch || "—")}</td>
						<td>${HM.esc(e.employee_status || "—")}</td>
						<td>
							${e.included ? HM.badge("Active").replace("Active", "Included") : HM.badge("Inactive").replace("Inactive", "Excluded")}
							${e.has_manual_assignment ? `<div style="font-size:11.5px;color:#b45309;">Has manual Holiday List (${HM.esc(e.existing_holiday_list || "")})</div>` : ""}
						</td>
						<td>
							${
								perms.modify_preview
									? e.included
										? `<button class="hm-btn hm-btn-sm hm-btn-danger hm-ov-btn" data-emp="${HM.esc(e.employee)}" data-action="remove">Remove</button>`
										: `<button class="hm-btn hm-btn-sm hm-ov-btn" data-emp="${HM.esc(e.employee)}" data-action="add">Include</button>`
									: ""
							}
						</td>
					</tr>`
						)
						.join("")
				: `<tr><td colspan="7" class="hm-empty">No employees match the current filter.</td></tr>`;

			return `
				<div class="hm-card">
					<div class="hm-card-title">
						<span>Step 4 — Review Employees</span>
						<div class="hm-actions">
							${perms.modify_preview ? `<button id="hm-add-exc-emp" class="hm-btn hm-btn-sm">+ Add Exception Employee</button>` : ""}
							<button id="hm-refresh-preview" class="hm-btn hm-btn-sm">Refresh List</button>
						</div>
					</div>

					${
						p.has_conflicts
							? `<div class="hm-alert hm-alert-danger"><strong>Conflicting Holiday Dates Found:</strong><br>${HM.esc(p.conflict_summary).replace(/\n/g, "<br>")}</div>`
							: ""
					}

					<div class="hm-kpi-grid" style="margin-bottom:14px;">
						<div class="hm-kpi"><div class="hm-kpi-label">Employees Who Will Receive Holidays</div><div class="hm-kpi-value">${p.total_included || 0}</div></div>
						<div class="hm-kpi"><div class="hm-kpi-label">Excluded</div><div class="hm-kpi-value">${p.total_excluded || 0}</div></div>
						<div class="hm-kpi is-warning"><div class="hm-kpi-label">Skipped (Manual Holiday List)</div><div class="hm-kpi-value">${p.manual_assignment_skipped || 0}</div></div>
					</div>

					<div class="hm-form-grid" style="margin-bottom:12px;">
						<div class="hm-field"><label>Search Employee</label><input id="hm-pf-search" value="${HM.esc(previewFilters.search)}" placeholder="ID or name..."></div>
						<div class="hm-field">
							<label>Department</label>
							<select id="hm-pf-dept">
								<option value="">All Departments</option>
								${[...new Set(emps.map((e) => e.department).filter(Boolean))].map((d) => `<option value="${HM.esc(d)}" ${previewFilters.department === d ? "selected" : ""}>${HM.esc(d)}</option>`).join("")}
							</select>
						</div>
						<div class="hm-field">
							<label>Branch</label>
							<select id="hm-pf-branch">
								<option value="">All Branches</option>
								${[...new Set(emps.map((e) => e.branch).filter(Boolean))].map((b) => `<option value="${HM.esc(b)}" ${previewFilters.branch === b ? "selected" : ""}>${HM.esc(b)}</option>`).join("")}
							</select>
						</div>
						<div class="hm-field">
							<label>Selection</label>
							<select id="hm-pf-status">
								<option value="">All</option>
								<option value="included" ${previewFilters.status === "included" ? "selected" : ""}>Included</option>
								<option value="excluded" ${previewFilters.status === "excluded" ? "selected" : ""}>Excluded</option>
								<option value="manual_skipped" ${previewFilters.status === "manual_skipped" ? "selected" : ""}>Skipped (Manual List)</option>
							</select>
						</div>
					</div>

					<div class="hm-scroll-table">
						<table class="hm-table">
							<thead>
								<tr><th>Employee ID</th><th>Employee Name</th><th>Department</th><th>Branch</th><th>Status</th><th>Inclusion</th><th>Action</th></tr>
							</thead>
							<tbody>${empRows}</tbody>
						</table>
					</div>

					<div class="hm-actions" style="margin-top:20px;justify-content:space-between;">
						<button id="hm-prev-3" class="hm-btn">← Back</button>
						<button id="hm-next-5" class="hm-btn hm-btn-primary" ${p.has_conflicts ? "disabled" : ""}>Next: Approve and Assign →</button>
					</div>
				</div>
			`;
		}

		// Step 5 - Approve and Assign
		const p = state.preview || {};
		return `
			<div class="hm-card">
				<div class="hm-card-title">Step 5 — Approve and Assign</div>
				<div class="hm-alert hm-alert-success">
					<strong>Ready to assign:</strong> ${HM.esc(state.holidays.filter((h) => h.status === "Active").length)} active holidays will be assigned to <strong>${p.total_included || 0} employees</strong> in <strong>${HM.esc(state.calendar_name)} (${HM.esc(state.calendar_year)})</strong>.
				</div>

				<div class="hm-footer-bar">
					<button id="hm-prev-4" class="hm-btn">← Go Back</button>
					${
						perms.approve
							? `<button id="hm-approve-btn" class="hm-btn hm-btn-success">Approve and Assign</button>`
							: `<span class="hm-badge hm-badge-draft">You need Approve permission to assign holidays.</span>`
					}
				</div>
			</div>
		`;
	}

	function renderExcelMode() {
		const res = state.importResult;
		let resultHtml = "";
		if (res) {
			const invalidRows = (res.invalid_records || [])
				.map(
					(r) => `
				<tr>
					<td>${r.row_number}</td>
					<td>${HM.esc(r.holiday_name)}</td>
					<td>${HM.esc(r.holiday_date)}</td>
					<td style="color:#b91c1c;">${HM.esc((r.errors || []).join("; "))}</td>
				</tr>`
				)
				.join("");

			const validRows = (res.valid_records || []).slice(0, 25)
				.map(
					(r) => `
				<tr>
					<td>${r.row_number}</td>
					<td>${HM.esc(r.holiday_name)}</td>
					<td>${HM.esc(r.holiday_date)}</td>
					<td>${HM.esc(r.holiday_type)}</td>
					<td>${HM.esc(r.duration)}</td>
					<td>${HM.esc(r.company)}</td>
					<td>${HM.esc(r.branch || "All")}</td>
				</tr>`
				)
				.join("");

			resultHtml = `
				<div class="hm-kpi-grid" style="margin-top:16px;">
					<div class="hm-kpi"><div class="hm-kpi-label">Total Rows</div><div class="hm-kpi-value">${res.total_rows}</div></div>
					<div class="hm-kpi is-success"><div class="hm-kpi-label">Valid Rows</div><div class="hm-kpi-value">${res.valid_count}</div></div>
					<div class="hm-kpi ${res.invalid_count ? "is-danger" : ""}"><div class="hm-kpi-label">Error in This Row</div><div class="hm-kpi-value">${res.invalid_count}</div></div>
				</div>

				${
					res.invalid_count
						? `<div class="hm-card" style="border-color:#fecaca;">
							<div class="hm-card-title">
								<span style="color:#b91c1c;">Rows with Errors (${res.invalid_count})</span>
								<button id="hm-dl-errors" class="hm-btn hm-btn-sm hm-btn-danger">Download Error Report</button>
							</div>
							<div class="hm-table-wrap"><table class="hm-table"><thead><tr><th>Row</th><th>Holiday Name</th><th>Date</th><th>Errors</th></tr></thead><tbody>${invalidRows}</tbody></table></div>
						</div>`
						: ""
				}

				${
					res.valid_count
						? `<div class="hm-card">
							<div class="hm-card-title">Valid Rows Ready to Import (${res.valid_count})</div>
							<div class="hm-table-wrap"><table class="hm-table"><thead><tr><th>Row</th><th>Holiday</th><th>Date</th><th>Type</th><th>Duration</th><th>Company</th><th>Branch</th></tr></thead><tbody>${validRows}</tbody></table></div>
							<div class="hm-form-grid" style="margin-top:16px;">
								<div class="hm-field"><label>Draft Calendar Name *</label><input id="hm-imp-cal-name" value="${HM.esc(`Imported Holidays ${res.target_year}`)}"></div>
								<div class="hm-field"><label>Description</label><input id="hm-imp-cal-desc" placeholder="Optional description"></div>
							</div>
							<div class="hm-actions" style="margin-top:14px;">
								<button id="hm-confirm-import" class="hm-btn hm-btn-primary">Confirm and Import to Draft</button>
							</div>
						</div>`
						: ""
				}
			`;
		}

		return `
			<div class="hm-card">
				<div class="hm-card-title">
					<span>Import Holidays from Excel</span>
					<button id="hm-dl-template" class="hm-btn hm-btn-sm">Download Excel Template</button>
				</div>
				<p class="hm-subtitle" style="margin-bottom:14px;">Upload your .xlsx file. Every row is checked on the server before anything is imported into a Draft calendar.</p>
				<div class="hm-form-grid">
					<div class="hm-field">
						<label>Target Year *</label>
						<input id="hm-imp-year" type="number" value="${HM.esc(state.calendar_year)}">
					</div>
					<div class="hm-field">
						<label>Excel File (.xlsx) *</label>
						<input id="hm-imp-file" type="file" accept=".xlsx">
					</div>
					<div class="hm-field" style="display:flex;align-items:flex-end;">
						<button id="hm-validate-file" class="hm-btn hm-btn-primary">Upload and Check File</button>
					</div>
				</div>
				${resultHtml}
			</div>
		`;
	}

	async function renderCopyMode() {
		const calendars = await HM.api("list_calendars", {});
		const options = calendars
			.map((c) => `<option value="${HM.esc(c.name)}">${HM.esc(c.calendar_name)} (${c.calendar_year} — ${c.status})</option>`)
			.join("");
		return `
			<div class="hm-card">
				<div class="hm-card-title">Copy Previous Year</div>
				<div class="hm-alert hm-alert-info">
					Holiday names, types, durations, and branch settings are copied to a new Draft calendar, and <strong>holiday years are automatically updated to the target year</strong>. Please review movable festival dates before approving.
				</div>
				<div class="hm-form-grid">
					<div class="hm-field">
						<label>Source Calendar *</label>
						<select id="hm-copy-src"><option value="">Select calendar...</option>${options}</select>
					</div>
					<div class="hm-field">
						<label>Target Year *</label>
						<input id="hm-copy-year" type="number" value="${new Date().getFullYear() + 1}">
					</div>
					<div class="hm-field">
						<label>New Calendar Name *</label>
						<input id="hm-copy-name" placeholder="e.g. Company Holidays 2027">
					</div>
				</div>
				<div class="hm-actions" style="margin-top:16px;">
					<button id="hm-copy-submit" class="hm-btn hm-btn-primary">Copy Previous Year</button>
				</div>
			</div>
		`;
	}

	function openHolidayModal(existing = null, idx = null) {
		const types = (bootstrap.holiday_types || []).map((t) => t.name);
		const d = new frappe.ui.Dialog({
			title: existing ? "Edit Holiday" : "Add Holiday",
			fields: [
				{ fieldname: "holiday_name", fieldtype: "Data", label: "Holiday Name", reqd: 1, default: existing ? existing.holiday_name : "" },
				{ fieldname: "holiday_date", fieldtype: "Date", label: "Holiday Date", reqd: 1, default: existing ? existing.holiday_date : `${state.calendar_year}-01-01` },
				{ fieldname: "holiday_type", fieldtype: "Select", label: "Holiday Type", options: types.join("\n"), reqd: 1, default: existing ? existing.holiday_type : types[0] || "" },
				{ fieldname: "duration", fieldtype: "Select", label: "Duration", options: "Full-day\nHalf-day", reqd: 1, default: existing ? existing.duration : "Full-day" },
				{ fieldname: "status", fieldtype: "Select", label: "Status", options: "Active\nInactive", reqd: 1, default: existing ? existing.status : "Active" },
				{ fieldname: "description", fieldtype: "Small Text", label: "Description", default: existing ? existing.description : "" },
			],
			primary_action_label: existing ? "Save Holiday" : "Add Holiday",
			primary_action(vals) {
				d.hide();
				if (idx !== null) {
					state.holidays[idx] = { ...state.holidays[idx], ...vals };
				} else {
					state.holidays.push(vals);
				}
				render();
			},
		});
		d.show();
	}

	async function render() {
		const body =
			mode === "excel"
				? renderExcelMode()
				: mode === "copy"
				? await renderCopyMode()
				: `${renderStepBar()}${renderManualStep()}`;

		$navMount.html(HM.renderNav("hm-create-calendar", bootstrap));
		$root.html(`
			<div class="hm-header">
				<div>
					<h1 class="hm-title">${state.name ? HM.esc(state.calendar_name) : "Create Holiday Calendar"}</h1>
					<p class="hm-subtitle">No employees receive holidays until you review and approve.</p>
				</div>
			</div>
			${renderModeTabs()}
			${body}
		`);

		// Mode switching
		$root.find(".hm-tab").on("click", function () {
			mode = $(this).data("mode");
			render();
		});

		// Step indicator clicks
		$root.find(".hm-step").on("click", function () {
			const target = Number($(this).data("step"));
			if (target < step) {
				step = target;
				render();
			}
		});

		// Chip toggles
		function bindChips(sel, key) {
			$root.find(`${sel} .hm-chip`).on("click", function () {
				const v = $(this).data("val");
				if (state[key].includes(v)) {
					state[key] = state[key].filter((x) => x !== v);
				} else {
					state[key].push(v);
				}
				if (key === "companies") {
					const bcMap = bootstrap.branch_company_map || {};
					state.branches = state.branches.filter((b) => !bcMap[b] || state.companies.includes(bcMap[b]));
					const dComp = Object.fromEntries((bootstrap.departments || []).map((d) => [d.name, d.company]));
					state.departments = state.departments.filter((dn) => !dComp[dn] || state.companies.includes(dComp[dn]));
				}
				if (key === "branches") {
					render();
					return;
				}
				$(this).toggleClass("selected");
			});
		}
		bindChips("#hm-company-chips", "companies");
		if (step === 2) {
			HM.bindMultiSelect($root, "hm-ms-branches", state.branches, () => {
				const bdMap = bootstrap.branch_departments_map || {};
				if (state.branches.length) {
					const allowed = new Set();
					let anyMapped = false;
					state.branches.forEach((b) => {
						const list = bdMap[b] || [];
						if (list.length) {
							anyMapped = true;
							list.forEach((d) => allowed.add(d));
						}
					});
					if (anyMapped) {
						state.departments = state.departments.filter((d) => allowed.has(d));
					}
				}
				render();
			});
			HM.bindMultiSelect($root, "hm-ms-depts", state.departments, () => render());
		}

		function syncStep1Fields() {
			if ($root.find("#hm-f-name").length) {
				state.calendar_name = $root.find("#hm-f-name").val();
				state.calendar_year = Number($root.find("#hm-f-year").val());
				state.description = $root.find("#hm-f-desc").val();
			}
		}

		$root.find("#hm-save-draft").on("click", async () => {
			syncStep1Fields();
			if (!state.calendar_name || !state.companies.length) {
				inlineError = !state.calendar_name
					? "Please enter a calendar name."
					: "Select at least one company to continue.";
				render();
				return;
			}
			inlineError = "";
			await saveDraftQuiet();
			frappe.show_alert({ message: "Saved as Draft.", indicator: "green" });
			render();
		});

		$root.find("#hm-next-2").on("click", () => {
			syncStep1Fields();
			if (!state.calendar_name || !state.companies.length) {
				inlineError = !state.calendar_name
					? "Please enter a calendar name."
					: "Select at least one company to continue.";
				render();
				return;
			}
			inlineError = "";
			step = 2;
			render();
		});
		$root.find("#hm-prev-1").on("click", () => { step = 1; render(); });
		$root.find("#hm-next-3").on("click", () => { step = 3; render(); });
		$root.find("#hm-prev-2").on("click", () => { step = 2; render(); });
		$root.find("#hm-prev-3").on("click", () => { step = 3; render(); });
		$root.find("#hm-prev-4").on("click", () => { step = 4; render(); });
		$root.find("#hm-next-5").on("click", () => { step = 5; render(); });

		async function mergeHolidaysFromList(holidayListName, showToast = true) {
			state.source_holiday_list = holidayListName;
			const loaded = await HM.api("get_holidays_from_holiday_list", {
				holiday_list: holidayListName,
				target_year: state.calendar_year,
				default_holiday_type: "Public Holiday",
				include_weekly_offs: 0,
				shift_to_target_year: 1,
			});
			const existingKeys = new Set(
				state.holidays.map((h) => `${h.holiday_date}|${(h.holiday_name || "").toLowerCase()}`)
			);
			let added = 0;
			loaded.forEach((row) => {
				const key = `${row.holiday_date}|${(row.holiday_name || "").toLowerCase()}`;
				if (!existingKeys.has(key)) {
					state.holidays.push(row);
					existingKeys.add(key);
					added++;
				}
			});
			if (showToast) {
				frappe.show_alert({
					message: added
						? `Loaded ${added} holiday(s) from ${holidayListName}.`
						: `Holiday List "${holidayListName}" has no new non-weekly holidays to add.`,
					indicator: added ? "green" : "blue",
				});
			}
			return added;
		}

		$root.find("#hm-add-hol-btn").on("click", () => openHolidayModal());
		$root.find("#hm-new-hl-btn").on("click", async () => {
			if (!state.calendar_name || !state.companies.length) {
				frappe.msgprint("Please complete Step 1 (Calendar Name and Company) before adding a Holiday List.");
				return;
			}
			await saveDraftQuiet();
			window.sessionStorage.setItem("hm_return_calendar", state.name);
			frappe.new_doc("Holiday List", {
				from_date: `${state.calendar_year}-01-01`,
				to_date: `${state.calendar_year}-12-31`,
			});
		});
		$root.find("#hm-load-hl-btn").on("click", async () => {
			const available = await HM.api("get_available_holiday_lists", {
				companies: JSON.stringify(state.companies),
				target_year: state.calendar_year,
			});
			if (!available.length) {
				frappe.msgprint("No standard Holiday Lists found yet. Click <strong>+ Add Holiday List</strong> to create one.");
				return;
			}
			const listNames = available.map((hl) => hl.name);
			const d = new frappe.ui.Dialog({
				title: "Load from Holiday List",
				fields: [
					{
						fieldname: "holiday_list",
						fieldtype: "Select",
						label: "Select Holiday List",
						options: listNames.join("\n"),
						default: listNames[0],
						reqd: 1,
					},
				],
				primary_action_label: "Load Holidays",
				async primary_action(vals) {
					d.hide();
					await mergeHolidaysFromList(vals.holiday_list, true);
					render();
				},
			});
			d.show();
		});
		$root.find(".hm-edit-row").on("click", function () {
			const i = Number($(this).data("idx"));
			openHolidayModal(state.holidays[i], i);
		});
		$root.find(".hm-remove-row").on("click", function () {
			const i = Number($(this).data("idx"));
			state.holidays.splice(i, 1);
			render();
		});

		$root.find("#hm-next-4, #hm-refresh-preview").on("click", async () => {
			if (!state.holidays.some((h) => h.status === "Active")) {
				frappe.msgprint("Please add at least one Active holiday first.");
				return;
			}
			await saveDraftQuiet();
			state.preview = await HM.api("generate_preview", { calendar_name: state.name });
			step = 4;
			render();
		});

		// Preview filters
		$root.find("#hm-pf-search").on("change", function () { previewFilters.search = $(this).val(); render(); });
		$root.find("#hm-pf-dept").on("change", function () { previewFilters.department = $(this).val(); render(); });
		$root.find("#hm-pf-branch").on("change", function () { previewFilters.branch = $(this).val(); render(); });
		$root.find("#hm-pf-status").on("change", function () { previewFilters.status = $(this).val(); render(); });

		// Manual include/remove override
		$root.find(".hm-ov-btn").on("click", function () {
			const emp = $(this).data("emp");
			const action = $(this).data("action");
			const d = new frappe.ui.Dialog({
				title: action === "add" ? `Include ${emp}?` : `Remove ${emp}?`,
				fields: [
					{ fieldname: "reason", fieldtype: "Small Text", label: "Reason (required for audit history)", reqd: 1 },
				],
				primary_action_label: action === "add" ? "Include Employee" : "Remove Employee",
				async primary_action(vals) {
					d.hide();
					await HM.api("modify_preview_employee", {
						preview_name: state.preview.name,
						employee: emp,
						action,
						reason: vals.reason,
					});
					state.preview = await HM.api("get_preview", { preview_name: state.preview.name });
					render();
				},
			});
			d.show();
		});

		$root.find("#hm-add-exc-emp").on("click", () => {
			const d = new frappe.ui.Dialog({
				title: "Add Exception Employee",
				fields: [
					{ fieldname: "employee", fieldtype: "Link", options: "Employee", label: "Employee", reqd: 1 },
					{ fieldname: "reason", fieldtype: "Small Text", label: "Reason (required)", reqd: 1 },
				],
				primary_action_label: "Add Employee",
				async primary_action(vals) {
					d.hide();
					await HM.api("modify_preview_employee", {
						preview_name: state.preview.name,
						employee: vals.employee,
						action: "add",
						reason: vals.reason,
					});
					state.preview = await HM.api("get_preview", { preview_name: state.preview.name });
					render();
				},
			});
			d.show();
		});

		// Step 5 Approve and Assign
		$root.find("#hm-approve-btn").on("click", async () => {
			const count = (state.preview && state.preview.total_included) || 0;
			const ok = await HM.confirm({
				title: "Approve and Assign Holidays?",
				message: `This will assign the selected holidays to ${count} employees in the selected branches.`,
				primaryLabel: "Approve and Assign",
				secondaryLabel: "Go Back",
			});
			if (!ok) return;
			const res = await HM.api("approve_and_assign", {
				calendar_name: state.name,
				preview_name: state.preview.name,
				notify_employees: 0,
				notify_hr: 0,
				send_in_app: 0,
				send_email: 0,
			});
			frappe.show_alert({
				message: `Assigned holidays to ${res.assigned_count} employees.`,
				indicator: "green",
			});
			window.location.href = `/app/hm-calendars?calendar=${encodeURIComponent(state.name)}`;
		});

		// Excel mode handlers
		$root.find("#hm-dl-template").on("click", () => HM.downloadUrl("download_import_template"));
		$root.find("#hm-validate-file").on("click", async () => {
			const input = $root.find("#hm-imp-file")[0];
			if (!input || !input.files || !input.files[0]) {
				frappe.msgprint("Please select an Excel (.xlsx) file to upload.");
				return;
			}
			const file = input.files[0];
			const b64 = await HM.fileToBase64(file);
			const targetYear = Number($root.find("#hm-imp-year").val());
			state.importResult = await HM.api("validate_excel_file", {
				file_name: file.name,
				content_base64: b64,
				target_year: targetYear,
			});
			render();
		});
		$root.find("#hm-dl-errors").on("click", () => {
			HM.downloadUrl("download_import_errors", { import_batch_id: state.importResult.import_batch_id });
		});
		$root.find("#hm-confirm-import").on("click", async () => {
			const calName = $root.find("#hm-imp-cal-name").val();
			if (!calName) {
				frappe.msgprint("Please enter a Calendar Name.");
				return;
			}
			const res = await HM.api("confirm_import", {
				import_batch_id: state.importResult.import_batch_id,
				calendar_name: calName,
				target_year: state.importResult.target_year,
				description: $root.find("#hm-imp-cal-desc").val() || "",
			});
			if (res.status === "queued") {
				frappe.msgprint(res.message);
				return;
			}
			frappe.show_alert({ message: "Valid rows imported into Draft calendar.", indicator: "green" });
			await loadExistingDraft(res.calendar);
			render();
		});

		// Copy mode handlers
		$root.find("#hm-copy-submit").on("click", async () => {
			const src = $root.find("#hm-copy-src").val();
			const targetYear = Number($root.find("#hm-copy-year").val());
			const newName = $root.find("#hm-copy-name").val();
			if (!src || !targetYear || !newName) {
				frappe.msgprint("Please choose a source calendar, target year, and new name.");
				return;
			}
			const res = await HM.api("copy_calendar", {
				source_calendar: src,
				target_year: targetYear,
				new_name: newName,
			});
			frappe.show_alert({ message: "Calendar copied as Draft with dates updated to target year.", indicator: "green" });
			await loadExistingDraft(res.name);
			render();
		});
	}

	let initInFlight = false;

	async function init() {
		if (initInFlight) return;
		initInFlight = true;
		try {
			bootstrap = await HM.loadBootstrap();
			const m = getQueryParam("mode");
			if (m === "copy") mode = m;
			const calParam = getQueryParam("calendar");
			const loadHlParam = getQueryParam("load_hl");
			if (calParam) {
				await loadExistingDraft(calParam);
			}
			if (loadHlParam && state.name) {
				// Clear load_hl from URL immediately so no repeat trigger can ever double-save
				window.history.replaceState(
					{},
					"",
					`/app/hm-create-calendar?calendar=${encodeURIComponent(state.name)}`
				);
				state.source_holiday_list = loadHlParam;
				const loaded = await HM.api("get_holidays_from_holiday_list", {
					holiday_list: loadHlParam,
					target_year: state.calendar_year,
					default_holiday_type: "Public Holiday",
					include_weekly_offs: 0,
					shift_to_target_year: 1,
				});
				const existingKeys = new Set(
					state.holidays.map((h) => `${h.holiday_date}|${(h.holiday_name || "").toLowerCase()}`)
				);
				let added = 0;
				loaded.forEach((row) => {
					const key = `${row.holiday_date}|${(row.holiday_name || "").toLowerCase()}`;
					if (!existingKeys.has(key)) {
						state.holidays.push(row);
						existingKeys.add(key);
						added++;
					}
				});
				await saveDraftQuiet();
				step = 3;
				mode = "manual";
				frappe.show_alert({
					message: added
						? `Holiday List "${loadHlParam}" saved and ${added} holiday(s) loaded into Step 3.`
						: `Holiday List "${loadHlParam}" saved and selected.`,
					indicator: "green",
				});
			}
			await render();
		} finally {
			initInFlight = false;
		}
	}

	wrapper._hmInit = init;
	wrapper._hmSkipShow = true;
	await init();
};

frappe.pages["hm-create-calendar"].on_page_show = function (wrapper) {
	if (wrapper._hmSkipShow) {
		wrapper._hmSkipShow = false;
		return;
	}
	if (wrapper._hmInit) wrapper._hmInit();
};
