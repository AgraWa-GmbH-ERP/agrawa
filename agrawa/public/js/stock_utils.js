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

		return agrawa.stock_utils.ask(message);
	},

	// Purchase Order Status > Delivered with drop-ship lines (#199): ask for the actual delivered qty
	// per drop-ship line, then book it (partial delivery, or final: orders follow, PO Delivered).
	open_drop_ship_delivery(frm) {
		return frappe
			.call({
				method: "agrawa.overrides.order_qty_deviation.get_drop_ship_delivery",
				type: "GET",
				args: { name: frm.doc.name },
			})
			.then((r) => {
				const { lines } = r.message || {};
				if (lines && lines.length) {
					agrawa.stock_utils.make_drop_ship_dialog(frm, lines).show();
				}
			});
	},

	make_drop_ship_dialog(frm, lines) {
		const dialog = new frappe.ui.Dialog({
			title: __("Actual delivered quantity"),
			size: "large",
			fields: [
				{
					fieldname: "lines",
					fieldtype: "Table",
					label: __("Drop-ship lines"),
					cannot_add_rows: true,
					cannot_delete_rows: true,
					in_place_edit: true,
					data: lines.map((line) => ({
						po_item: line.po_item,
						item: agrawa.stock_utils.item_label(line),
						uom: line.uom,
						qty: line.qty,
						delivered_qty: line.delivered_qty,
						actual_qty: line.prefill,
					})),
					fields: [
						{ fieldname: "po_item", fieldtype: "Data", hidden: 1 },
						{
							fieldname: "item",
							fieldtype: "Data",
							label: __("Item"),
							read_only: 1,
							in_list_view: 1,
							columns: 4,
						},
						{
							fieldname: "qty",
							fieldtype: "Float",
							label: __("Ordered Qty"),
							read_only: 1,
							in_list_view: 1,
							columns: 2,
						},
						{
							fieldname: "delivered_qty",
							fieldtype: "Float",
							label: __("Already Delivered"),
							read_only: 1,
							in_list_view: 1,
							columns: 1,
						},
						{
							fieldname: "actual_qty",
							fieldtype: "Float",
							label: __("Actual Delivered Qty"),
							in_list_view: 1,
							columns: 2,
						},
						{
							fieldname: "uom",
							fieldtype: "Data",
							label: __("UOM"),
							read_only: 1,
							in_list_view: 1,
							columns: 1,
						},
					],
				},
				{
					fieldname: "partial",
					fieldtype: "Check",
					label: __("Partial delivery – rest follows"),
				},
			],
			primary_action_label: __("Confirm"),
			primary_action: (values) =>
				agrawa.stock_utils.book_drop_ship_delivery(frm, dialog, values),
		});
		return dialog;
	},

	// Rows of the dialog as the server expects them: [{po_item, qty}].
	drop_ship_rows(values) {
		return (values.lines || []).map((row) => ({
			po_item: row.po_item,
			qty: flt(row.actual_qty),
		}));
	},

	// Confirm: server preview, then the confirmations in turn (tolerance, nothing more delivered,
	// invoiced Sales Order lines), then booking. "No" on any of them keeps the dialog open and
	// changes nothing. Errors from the server also keep the dialog open.
	async book_drop_ship_delivery(frm, dialog, values) {
		const utils = agrawa.stock_utils;
		const rows = utils.drop_ship_rows(values);
		if (rows.some((row) => row.qty < 0)) {
			frappe.msgprint(__("The delivered quantity cannot be negative."));
			return;
		}

		const args = {
			name: frm.doc.name,
			lines: JSON.stringify(rows),
			partial: values.partial ? 1 : 0,
		};
		dialog.disable_primary_action();
		try {
			const preview = (
				await frappe.call({
					method: "agrawa.overrides.order_qty_deviation.preview_drop_ship_delivery",
					type: "GET",
					args,
				})
			).message;
			const confirmed =
				(await utils.confirm_deviation_lines(
					frm,
					preview.tolerance,
					preview.deviations
				)) &&
				(await utils.confirm_nothing_more(frm, preview.nothing_more)) &&
				(await utils.confirm_invoiced_lines(frm, preview.invoiced));
			if (!confirmed) {
				dialog.enable_primary_action();
				return;
			}

			await frappe.call({
				method: "agrawa.overrides.order_qty_deviation.mark_drop_ship_delivered",
				args,
				freeze: true,
				freeze_message: __("Booking the delivered quantity..."),
			});
		} catch (e) {
			dialog.enable_primary_action();
			return;
		}

		dialog.hide();
		frappe.show_alert({ message: __("Delivered quantity booked"), indicator: "green" });
		frm.reload_doc();
	},

	// Final delivery with 0 entered for lines that had partial deliveries (log #24).
	confirm_nothing_more(frm, lines) {
		if (!lines || !lines.length) {
			return Promise.resolve(true);
		}

		const qty_precision = precision("qty", frm.doc.items[0]);
		const message = __(
			"Nothing more was delivered for: {0}. Book the quantity delivered so far as final and mark the order as delivered?",
			[
				lines
					.map((line) =>
						__("{0}: {1} {2}", [
							agrawa.stock_utils.item_label(line),
							format_number(line.total, null, qty_precision),
							frappe.utils.escape_html(line.uom),
						])
					)
					.join("; "),
			]
		);
		return agrawa.stock_utils.ask(message);
	},

	// Invoiced Sales Order lines whose qty changes (R11, log #23): one question per line.
	async confirm_invoiced_lines(frm, lines) {
		const qty_precision = precision("qty", frm.doc.items[0]);
		const fmt = (qty) => format_number(qty, null, qty_precision);
		for (const line of lines || []) {
			const args = [
				frappe.utils.escape_html(line.sales_order),
				line.so_idx,
				frappe.utils.escape_html(line.item_code),
				fmt(line.billed_qty),
				frappe.utils.escape_html(line.uom),
				fmt(line.new_so_qty),
				fmt(Math.abs(line.new_so_qty - line.billed_qty)),
			];
			const message =
				line.direction === "less"
					? __(
							"Sales Order {0}, line {1} ({2}) is invoiced for {3} {4}. It becomes {5} {4}; a credit note for {6} {4} is needed. Continue?",
							args
					  )
					: __(
							"Sales Order {0}, line {1} ({2}) is fully invoiced ({3} {4}). It becomes {5} {4}; the additional {6} {4} need an additional invoice. Continue?",
							args
					  );
			if (!(await agrawa.stock_utils.ask(message))) {
				return false;
			}
		}
		return true;
	},

	// frappe.confirm as a Promise: true for Yes, false for No or closing the dialog.
	ask(message) {
		return new Promise((resolve) => {
			frappe.confirm(
				message,
				() => resolve(true),
				() => resolve(false)
			);
		});
	},

	// Escaped: the grid shows Data values as HTML.
	item_label(line) {
		const label =
			line.item_name && line.item_name !== line.item_code
				? `${line.item_code}: ${line.item_name}`
				: line.item_code;
		return frappe.utils.escape_html(label);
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
