// Purchase Receipt / Delivery Note: ask before submit when the total received / delivered
// quantity deviates from the order quantity by more than the tolerance in Stock Settings (#198).
// This file is loaded once for each of the two forms, so each handler is registered only once.

frappe.provide("agrawa.order_qty_deviation");

agrawa.order_qty_deviation.registered = agrawa.order_qty_deviation.registered || {};

agrawa.order_qty_deviation.confirm_deviations = function (frm) {
	if (frm.doc.is_return || frm.doc.custom_partial_delivery) {
		return;
	}

	return frappe
		.call({
			method: "agrawa.overrides.order_qty_deviation.get_qty_deviations",
			type: "GET",
			args: { doctype: frm.doctype, name: frm.docname },
		})
		.then((r) => {
			const { tolerance, lines } = r.message || {};
			if (!lines || !lines.length) {
				return;
			}

			const format_qty = (qty) =>
				format_number(qty, null, precision("qty", frm.doc.items[0]));
			const line_texts = lines.map((line) => {
				const item =
					line.item_name && line.item_name !== line.item_code
						? `${line.item_code} ${line.item_name}`
						: line.item_code;
				return __("{0}: ordered {1} {2}, delivered {3} {2}", [
					frappe.utils.escape_html(item),
					format_qty(line.ordered),
					frappe.utils.escape_html(line.uom),
					format_qty(line.total),
				]);
			});
			const message = __("Deviation above {0} %: {1}. Book anyway?", [
				format_number(tolerance),
				line_texts.join("; "),
			]);

			return new Promise((resolve) => {
				frappe.confirm(
					message,
					() => resolve(),
					() => {
						frappe.validated = false;
						resolve();
					}
				);
			});
		});
};

["Purchase Receipt", "Delivery Note"].forEach((doctype) => {
	if (agrawa.order_qty_deviation.registered[doctype]) {
		return;
	}

	agrawa.order_qty_deviation.registered[doctype] = true;
	frappe.ui.form.on(doctype, {
		before_submit(frm) {
			return agrawa.order_qty_deviation.confirm_deviations(frm);
		},
	});
});
