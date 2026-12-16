function open_thirteenth_month_dialog(listview, allow_generate) {
	open_benefit_dialog(listview, allow_generate, "13th");
}

function open_benefit_dialog(listview, allow_generate, kind) {
	const bonus = kind === "bonus";
	const year = frappe.datetime.get_today().slice(0, 4);
	const fields = [
		{
			fieldname: "entitlement_year",
			fieldtype: "Int",
			label: __("Entitlement Year"),
			default: year,
			reqd: 1,
		},
		{
			fieldname: "date_from",
			fieldtype: "Date",
			label: __("Accrual From"),
			default: year + "-01-01",
			reqd: 1,
		},
		{
			fieldname: "date_to",
			fieldtype: "Date",
			label: __("Accrual To"),
			default: year + "-12-31",
			reqd: 1,
		},
	];
	if (bonus) {
		fields.push({
			fieldname: "bonus_percent",
			fieldtype: "Float",
			label: __("Bonus %"),
			reqd: 1,
			description: __(
				"Percent of one month of included earnings, using the same base as 13th month. 100 pays the same amount as 13th month. 50 pays half."
			),
		});
	}
	fields.push(
		{
			fieldname: "all_branches",
			fieldtype: "Check",
			label: __("All branches of this employer"),
		},
		{
			fieldname: "company",
			fieldtype: "Link",
			label: __("Company"),
			options: "Company",
			depends_on: "eval:doc.all_branches",
			mandatory_depends_on: "eval:doc.all_branches",
		},
		{
			fieldname: "branch",
			fieldtype: "Link",
			label: __("Reporting Branch"),
			options: "Branch",
			depends_on: "eval:!doc.all_branches",
			mandatory_depends_on: "eval:!doc.all_branches",
		}
	);
	const dialog = new frappe.ui.Dialog({
		title: bonus ? __("Bonus") : __("13th Month"),
		fields: fields,
		primary_action_label: __("Preview"),
		primary_action: function (values) {
			const args = {
				date_from: values.date_from,
				date_to: values.date_to,
				branch: values.all_branches ? null : values.branch,
				company: values.all_branches ? values.company : null,
				entitlement_year: values.entitlement_year,
			};
			if (bonus) {
				args.bonus_percent = values.bonus_percent;
			}
			frappe.call({
				method: bonus
					? "phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.preview_bonus"
					: "phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.preview_13th_month",
				args: args,
				callback: function (response) {
					if (response.message) {
						show_benefit_preview(listview, response.message, values, allow_generate, kind);
					}
				},
			});
		},
	});
	dialog.show();
}

function show_thirteenth_month_preview(listview, preview, values, allow_generate) {
	show_benefit_preview(listview, preview, values, allow_generate, "13th");
}

function show_benefit_preview(listview, preview, values, allow_generate, kind) {
	const bonus = kind === "bonus";
	const result = new frappe.ui.Dialog({
		title: bonus ? __("Bonus preview (not saved)") : __("13th Month preview (not saved)"),
		size: "extra-large",
		fields: [{ fieldtype: "HTML", fieldname: "body" }],
	});
	result.fields_dict.body.$wrapper.html(render_benefit_preview(preview, kind));
	if (allow_generate) {
		result.set_primary_action(__("Generate draft vouchers"), function () {
			const confirm_message = bonus
				? __("Create or update draft bonus vouchers from this preview? Submitted payroll will not be changed.")
				: __("Create or update draft 13th-month vouchers from this preview? Submitted payroll will not be changed.");
			frappe.confirm(confirm_message, function () {
				const args = {
					date_from: values.date_from,
					date_to: values.date_to,
					branch: values.all_branches ? null : values.branch,
					company: values.all_branches ? values.company : null,
					entitlement_year: values.entitlement_year,
					confirmed: 1,
				};
				if (bonus) {
					args.bonus_percent = values.bonus_percent;
				}
				frappe.call({
					method: bonus
						? "phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.run_bonus"
						: "phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.run_13th_month",
					args: args,
					callback: function (response) {
						if (response.message) {
							const created = (response.message.created || []).length;
							const updated = (response.message.updated || []).length;
							const cleared = (response.message.zeroed || []).length;
							frappe.msgprint(
								__("Draft vouchers created: {0}. Updated: {1}. Cleared: {2}.", [created, updated, cleared])
							);
						}
						result.hide();
						listview.refresh();
					},
				});
			});
		});
	}
	result.show();
}

function render_thirteenth_month_preview(preview) {
	return render_benefit_preview(preview, "13th");
}

function render_benefit_preview(preview, kind) {
	const bonus = kind === "bonus";
	const escape = frappe.utils.escape_html;
	const money = function (value) {
		return frappe.format(value || 0, { fieldtype: "Currency" });
	};
	let html = '<p class="text-muted">' + __("Confirmed submitted earnings are separate from pending draft earnings. Nothing is saved by this preview.") + "</p>";
	if (bonus) {
		html += "<p>" + __("Bonus %: {0}. This is a percent of one month of the included earnings. 100 matches 13th month.", [preview.bonus_percent]) + "</p>";
	}
	html += "<table class='table table-bordered table-sm'><thead><tr>";
	[
		"Employee ID",
		"Employee",
		"Status",
		"Branch",
		"Submitted basic",
		"Draft basic",
		"Gross entitlement",
		bonus ? "Prior bonus" : "Prior 13th month",
		"Outstanding",
		"Withholding",
		"Estimated net",
		"Warnings",
	].forEach(function (label) {
		html += "<th>" + __(label) + "</th>";
	});
	html += "</tr></thead><tbody>";
	(preview.employees || []).forEach(function (row) {
		const warningText = (row.warnings || [])
			.map(function (warning) {
				return warning.code;
			})
			.join(", ");
		html += "<tr><td>" + escape(row.employee || "") + "</td><td>" + escape(row.employee_name || "") + "</td><td>" +
			escape(row.status || "") + "</td><td>" + escape(row.reporting_branch || __("Unassigned")) + "</td><td>" +
			money(row.submitted_basic) + "</td><td>" + money(row.draft_basic) + "</td><td>" +
			money(row.gross_entitlement) + "</td><td>" + money(row.prior_13th_month) + "</td><td>" +
			money(row.outstanding_gross) + "</td><td>" + money(row.withholding) + "</td><td>" +
			money(row.estimated_net) + "</td><td>" + escape(warningText) + "</td></tr>";
	});
	html += "</tbody></table>";
	html += "<h5>" + __("Branch totals") + "</h5><ul>";
	Object.keys(preview.branch_totals || {}).forEach(function (branch) {
		const total = preview.branch_totals[branch];
		html += "<li>" + escape(branch) + ": " + __("outstanding") + " " + money(total.outstanding_gross) +
			", " + __("estimated net") + " " + money(total.estimated_net) + "</li>";
	});
	html += "</ul><h5>" + __("Company totals") + "</h5><ul>";
	Object.keys(preview.company_totals || {}).forEach(function (company) {
		const total = preview.company_totals[company];
		html += "<li>" + escape(company) + ": " + __("submitted basic") + " " + money(total.submitted_basic) +
			", " + __("outstanding") + " " + money(total.outstanding_gross) + "</li>";
	});
	html += "</ul>";
	if ((preview.unassigned_excluded || []).length) {
		html += "<p class='text-warning'>" + __("Employees with earnings and no reporting branch were left out of this branch group:") +
			" " + escape(preview.unassigned_excluded.join(", ")) + "</p>";
	}
	return html;
}

frappe.listview_settings["Payroll Voucher"] = {
	onload: function (listview) {
		frappe.call({
			method: "phpayroll.ph_payroll.engine.get_engine_for_company",
			callback: function (r) {
				const uses_hrms = r.message && r.message.uses_hrms;

				if (!uses_hrms) {
					listview.page.add_menu_item(__("Preview Payroll"), function () {
						frappe.prompt(
							[
								{ fieldname: "date_from", fieldtype: "Date", label: __("Date From"), reqd: 1 },
								{ fieldname: "date_to", fieldtype: "Date", label: __("Date To"), reqd: 1 },
								{
									fieldname: "branch",
									fieldtype: "Link",
									label: __("Branch"),
									options: "Branch",
									reqd: 1,
								},
							],
							function (values) {
								frappe.call({
									method: "phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.preview_payroll",
									args: values,
									callback: function (res) {
										if (res.message && res.message.length) {
											const d = new frappe.ui.Dialog({
												title: __("Payroll preview (not saved)"),
												fields: [
													{
														fieldtype: "HTML",
														fieldname: "tbl",
														options:
															'<div class="small text-muted">' +
															__("Net pay is shown per employee; vouchers are not created or updated.") +
															"</div>",
													},
												],
											});
											let html =
												'<table class="table table-bordered"><thead><tr><th>Employee</th><th>Net Pay</th><th>Basic</th><th>OT</th><th>Tax</th></tr></thead><tbody>';
											res.message.forEach(function (row) {
												html +=
													"<tr><td>" +
													frappe.utils.escape_html(row.employee_name || row.employee) +
													"</td><td>" +
													row.net_pay +
													"</td><td>" +
													row.total_basic_pay +
													"</td><td>" +
													row.total_overtime_pay +
													"</td><td>" +
													row.tax +
													"</td></tr>";
											});
											html += "</tbody></table>";
											d.fields_dict.tbl.$wrapper.html(html);
											d.show();
										} else {
											frappe.msgprint(__("No preview rows (no active employees for branch?)."));
										}
									},
								});
							},
							__("Preview — Date Range and Branch"),
							__("Preview")
						);
					});

					listview.page.add_menu_item(__("Run Payroll"), function () {
						frappe.prompt(
							[
								{ fieldname: "date_from", fieldtype: "Date", label: __("Date From"), reqd: 1 },
								{ fieldname: "date_to", fieldtype: "Date", label: __("Date To"), reqd: 1 },
								{
									fieldname: "branch",
									fieldtype: "Link",
									label: __("Branch"),
									options: "Branch",
									reqd: 1,
								},
							],
							function (values) {
								frappe.call({
									method: "phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.run_payroll",
									args: values,
									callback: function (response) {
										if (response.message) {
											frappe.msgprint(response.message);
										}
										listview.refresh();
									},
								});
							},
							__("Enter Date Range and Branch"),
							__("Run")
						);
					});

					listview.page.add_menu_item(__("Preview 13th Month"), function () {
						open_thirteenth_month_dialog(listview, false);
					});

					listview.page.add_menu_item(__("Run 13th Month"), function () {
						open_thirteenth_month_dialog(listview, true);
					});

					listview.page.add_menu_item(__("Preview Bonus"), function () {
						open_benefit_dialog(listview, false, "bonus");
					});

					listview.page.add_menu_item(__("Run Bonus"), function () {
						open_benefit_dialog(listview, true, "bonus");
					});
				}

				listview.page.add_menu_item(__("Create Salary Slips"), function () {
					if (!uses_hrms) {
						frappe.msgprint(
							__(
								"Payroll computation is still on PH Payroll Voucher. Switch PH Payroll Settings to Frappe HR Salary Slip to create Salary Slips."
							)
						);
						return;
					}
					frappe.prompt(
						[
							{ fieldname: "date_from", fieldtype: "Date", label: __("Date From"), reqd: 1 },
							{ fieldname: "date_to", fieldtype: "Date", label: __("Date To"), reqd: 1 },
							{
								fieldname: "branch",
								fieldtype: "Link",
								label: __("Branch"),
								options: "Branch",
								reqd: 1,
							},
						],
						function (values) {
							frappe.call({
								method: "phpayroll.ph_payroll.payroll_run.prepare_salary_slips",
								args: values,
								callback: function (res) {
									if (res.message) {
										frappe.msgprint(__("Created / updated {0} salary slips", [res.message.count]));
									}
								},
							});
						},
						__("Salary Slips by Branch"),
						__("Create")
					);
				});
			},
		});
	},
};
