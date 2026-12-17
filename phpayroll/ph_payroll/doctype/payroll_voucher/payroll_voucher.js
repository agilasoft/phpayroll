frappe.ui.form.on('Payroll Voucher', {
    refresh: function(frm) {
        if (frm.doc.run_type === "13th Month") {
            frm.set_intro(
                __("13th-month pay uses saved historical basic earnings. Recompute does not rerun attendance or refresh pay rates."),
                "blue"
            );
        }
        if (frm.doc.run_type === "Bonus") {
            frm.set_intro(
                __("Bonus uses the same included earnings as 13th month. Bonus % is a percent of one month of that base. 100 matches 13th month. Recompute does not rerun attendance."),
                "blue"
            );
        }
        if (frm.doc.docstatus === 0) {
            frm.page.add_menu_item(__('Recompute Payroll'), function() {
                frappe.confirm(__('Are you sure you want to recompute this payroll voucher?'),
                    function() {
                        frappe.call({
                            method: 'phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.recompute_payroll_voucher',
                            args: {
                                voucher_name: frm.doc.name
                                },
                            callback: function(response) {
                                if (response.message) {
                                    frm.reload_doc();
                                    frappe.msgprint(__('Payroll voucher recomputed successfully.'));
                                }
                            }
                        });
                    }
                );
            });
        }
    }
});
