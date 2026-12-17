frappe.provide("agrawa.stock_utils");

agrawa.stock_utils = {
	// Before submit of a Purchase Receipt / Delivery Note: ask when the total received / delivered
	// quantity deviates from the order quantity by more than the tolerance in Stock Settings (#198).
	// Returns a Promise; "No" or closing the dialog stops the submit.
	confirm_qty_deviations(frm) {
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
				return agrawa.stock_utils
					.confirm_deviation_lines(frm, tolerance, lines)
					.then((confirmed) => {
						if (!confirmed) {
							frappe.validated = false;
						}
					});
			});
	},

	// Ask "Book anyway?" for lines outside the tolerance (#198, #199). Resolves true when there is
	// nothing to ask or the user says Yes; false for No or closing the dialog.
	confirm_deviation_lines(frm, tolerance, lines) {
		if (!lines || !lines.length) {
			return Promise.resolve(true);
		}

		const tolerance_decimals = Number.isInteger(tolerance) ? 0 : 2;
		const message = __("Deviation above {0} %: {1}. Book anyway?", [
			format_number(tolerance, null, tolerance_decimals),
			lines.map((line) => agrawa.stock_utils.deviation_text(frm, line)).join("; "),
		]);

		return new Promise((resolve) => {
			frappe.confirm(
				message,
				() => resolve(true),
				() => resolve(false)
			);
		});
	},

	deviation_text(frm, line) {
		const item =
			line.item_name && line.item_name !== line.item_code
				? `${line.item_code} ${line.item_name}`
				: line.item_code;
		const qty_precision = precision("qty", frm.doc.items[0]);

		return __("{0}: ordered {1} {2}, delivered {3} {2}", [
			frappe.utils.escape_html(item),
			format_number(line.ordered, null, qty_precision),
			frappe.utils.escape_html(line.uom),
			format_number(line.total, null, qty_precision),
		]);
	},
};
