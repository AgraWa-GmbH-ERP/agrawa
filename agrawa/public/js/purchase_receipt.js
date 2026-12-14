frappe.ui.form.on("Purchase Receipt", {
	before_submit(frm) {
		return agrawa.stock_utils.confirm_qty_deviations(frm);
	},
});
