frappe.ui.form.on("Holiday Calendar Rule", {
	setup(frm) {
		frm.set_query("branch", () => ({
			query: "holiday_management.api.holiday_api.branch_link_query",
			filters: { company: frm.doc.company || "" },
		}));
		frm.set_query("department", () => ({
			query: "holiday_management.api.holiday_api.department_link_query",
			filters: {
				company: frm.doc.company || "",
				branch: frm.doc.branch || "",
			},
		}));
	},
	company(frm) {
		if (frm.doc.branch) {
			frappe.db.get_value("Branch", frm.doc.branch, "custom_company").then((r) => {
				if (r.message && r.message.custom_company && r.message.custom_company !== frm.doc.company) {
					frm.set_value("branch", "");
				}
			});
		}
		if (frm.doc.department) {
			frappe.db.get_value("Department", frm.doc.department, "company").then((r) => {
				if (r.message && r.message.company && r.message.company !== frm.doc.company) {
					frm.set_value("department", "");
				}
			});
		}
	},
	branch(frm) {
		frm.set_value("department", "");
	},
});
