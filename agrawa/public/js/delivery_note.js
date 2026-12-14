frappe.ui.form.on("Delivery Note", {
	before_submit(frm) {
		return agrawa.stock_utils.confirm_qty_deviations(frm);
	},
});
