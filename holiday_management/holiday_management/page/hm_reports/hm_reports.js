frappe.pages["hm-reports"].on_page_load = async function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: "Reports",
		single_column: true,
	});
	page.main.addClass("hm-shell");
	const $navMount = $(`<div></div>`).appendTo(page.main);
	const $root = $(`<div class="hm-container"></div>`).appendTo(page.main);

	let bootstrap = null;
	let filters = {
		company: "",
		branch: "",
		from_date: `${new Date().getFullYear()}-01-01`,
		to_date: `${new Date().getFullYear()}-12-31`,
		page: 1,
		page_size: 50,
	};

	function openEmployeeDrilldown(row) {
		let drillPage = 1;
		let search = "";
		const d = new frappe.ui.Dialog({
			title: `${row.holiday_name} (${HM.formatDate(row.holiday_date)}) — Employees`,
			size: "large",
			fields: [{ fieldtype: "HTML", fieldname: "body" }],
		});

		async function loadDrill() {
			const res = await HM.api("get_holiday_employee_drilldown", {
				calendar: row.calendar,
				holiday_row_uid: row.holiday_row_uid,
				company: row.company || "",
				branch: row.branch || "",
				search,
				page: drillPage,
				page_size: 25,
			});

			const rowsHtml = res.rows.length
				? res.rows
						.map(
							(e) => `
					<tr>
						<td>${HM.esc(e.employee)}</td>
						<td><strong>${HM.esc(e.employee_name)}</strong></td>
						<td>${HM.esc(e.department || "—")}</td>
						<td>${HM.esc(e.branch || "—")}</td>
						<td>${HM.badge(e.employee_status || "Active")}</td>
					</tr>`
						)
						.join("")
				: `<tr><td colspan="5" class="hm-empty">No matching employees found.</td></tr>`;

			d.fields_dict.body.$wrapper.html(`
				<div style="display:flex;gap:10px;margin-bottom:12px;">
					<input class="form-control" id="hm-drill-search" placeholder="Search employee ID or name..." value="${HM.esc(search)}">
					<button class="btn btn-default btn-sm" id="hm-drill-search-btn">Search</button>
				</div>
				<div class="hm-table-wrap">
					<table class="hm-table">
						<thead><tr><th>Employee ID</th><th>Employee Name</th><th>Department</th><th>Branch</th><th>Status</th></tr></thead>
						<tbody>${rowsHtml}</tbody>
					</table>
				</div>
				<div class="hm-pager">
					<span>Total: ${res.total} employees (Page ${res.page})</span>
					<div class="hm-actions">
						<button class="hm-btn hm-btn-sm" id="hm-drill-prev" ${drillPage <= 1 ? "disabled" : ""}>Previous</button>
						<button class="hm-btn hm-btn-sm" id="hm-drill-next" ${drillPage * 25 >= res.total ? "disabled" : ""}>Next</button>
					</div>
				</div>
			`);
			d.fields_dict.body.$wrapper.find("#hm-drill-search-btn").on("click", () => {
				search = d.fields_dict.body.$wrapper.find("#hm-drill-search").val();
				drillPage = 1;
				loadDrill();
			});
			d.fields_dict.body.$wrapper.find("#hm-drill-prev").on("click", () => { drillPage--; loadDrill(); });
			d.fields_dict.body.$wrapper.find("#hm-drill-next").on("click", () => { drillPage++; loadDrill(); });
		}

		d.show();
		loadDrill();
	}

	async function render() {
		const perms = bootstrap.permissions || {};
		if (!perms.view_reports) {
			$navMount.html(HM.renderNav("hm-reports", bootstrap));
			$root.html(`<div class="hm-alert hm-alert-warning">You do not have permission to view reports.</div>`);
			return;
		}
		const data = await HM.api("get_hr_overview_report", filters);

		const rowsHtml = data.rows.length
			? data.rows
					.map(
						(r, idx) => `
				<tr>
					<td><strong>${HM.esc(r.holiday_name)}</strong></td>
					<td>${HM.esc(HM.formatDate(r.holiday_date))}</td>
					<td>${HM.esc(r.holiday_type || "—")}</td>
					<td>${HM.esc(r.duration || "Full-day")}</td>
					<td>${HM.esc(r.company || "—")}</td>
					<td>${HM.esc(r.branch || "All Branches")}</td>
					<td>
						<a class="hm-link hm-drill-btn" data-idx="${idx}">${HM.esc(r.employee_count)} employee${r.employee_count === 1 ? "" : "s"}</a>
					</td>
				</tr>`
					)
					.join("")
			: `<tr><td colspan="7"><div class="hm-empty"><div class="hm-empty-title">No assigned holidays in this date range</div>Adjust your filters or approve a holiday calendar first.</div></td></tr>`;

		$navMount.html(HM.renderNav("hm-reports", bootstrap));
		$root.html(`
			<div class="hm-header">
				<div>
					<h1 class="hm-title">HR Overview</h1>
					<p class="hm-subtitle">Each holiday is shown separately with the exact number of employees assigned. Click a count to see the employee list.</p>
				</div>
				<div class="hm-actions">
					${perms.export_excel ? `<button id="hm-export-excel" class="hm-btn hm-btn-primary">Export to Excel</button>` : ""}
				</div>
			</div>

			<div class="hm-card">
				<div class="hm-form-grid" style="margin-bottom:20px;grid-template-columns:1fr 1fr 1fr 1fr auto;align-items:end;">
					<div class="hm-field">
						<label>Company</label>
						<select id="hm-rep-company">
							<option value="">All Companies</option>
							${(bootstrap.companies || []).map((c) => `<option value="${HM.esc(c)}" ${filters.company === c ? "selected" : ""}>${HM.esc(c)}</option>`).join("")}
						</select>
					</div>
					<div class="hm-field">
						<label>Branch</label>
						<select id="hm-rep-branch">
							<option value="">All Branches</option>
							${(bootstrap.branches || [])
								.filter((b) => !filters.company || !(bootstrap.branch_company_map || {})[b] || (bootstrap.branch_company_map || {})[b] === filters.company)
								.map((b) => `<option value="${HM.esc(b)}" ${filters.branch === b ? "selected" : ""}>${HM.esc(b)}</option>`)
								.join("")}
						</select>
					</div>
					<div class="hm-field">
						<label>From Date</label>
						<input id="hm-rep-from" type="date" value="${HM.esc(filters.from_date)}">
					</div>
					<div class="hm-field">
						<label>To Date</label>
						<input id="hm-rep-to" type="date" value="${HM.esc(filters.to_date)}">
					</div>
					<button id="hm-rep-apply" class="hm-btn hm-btn-primary" style="height:44px;padding:0 22px;">Apply Filters</button>
				</div>

				<div class="hm-table-wrap">
					<table class="hm-table">
						<thead>
							<tr><th>Holiday Name</th><th>Date</th><th>Holiday Type</th><th>Duration</th><th>Company</th><th>Branch</th><th>Employee Count</th></tr>
						</thead>
						<tbody>${rowsHtml}</tbody>
					</table>
				</div>

				<div class="hm-pager">
					<span>Showing ${data.rows.length} of ${data.total} holiday entries (Page ${data.page})</span>
					<div class="hm-actions">
						<button class="hm-btn hm-btn-sm" id="hm-rep-prev" ${filters.page <= 1 ? "disabled" : ""}>Previous</button>
						<button class="hm-btn hm-btn-sm" id="hm-rep-next" ${filters.page * filters.page_size >= data.total ? "disabled" : ""}>Next</button>
					</div>
				</div>
			</div>
		`);

		$root.find("#hm-rep-company").on("change", function () {
			filters.company = $(this).val();
			filters.branch = "";
			render();
		});
		$root.find("#hm-rep-apply").on("click", () => {
			filters.company = $root.find("#hm-rep-company").val();
			filters.branch = $root.find("#hm-rep-branch").val();
			filters.from_date = $root.find("#hm-rep-from").val();
			filters.to_date = $root.find("#hm-rep-to").val();
			filters.page = 1;
			render();
		});
		$root.find("#hm-rep-prev").on("click", () => { filters.page--; render(); });
		$root.find("#hm-rep-next").on("click", () => { filters.page++; render(); });
		$root.find(".hm-drill-btn").on("click", function () {
			openEmployeeDrilldown(data.rows[Number($(this).data("idx"))]);
		});
		$root.find("#hm-export-excel").on("click", () => {
			HM.downloadUrl("export_hr_overview_excel", {
				company: filters.company,
				branch: filters.branch,
				from_date: filters.from_date,
				to_date: filters.to_date,
			});
		});
	}

	async function init() {
		bootstrap = await HM.loadBootstrap();
		await render();
	}

	wrapper._hmInit = init;
	await init();
};

frappe.pages["hm-reports"].on_page_show = function (wrapper) {
	if (wrapper._hmInit) wrapper._hmInit();
};
