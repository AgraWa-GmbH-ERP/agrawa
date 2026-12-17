"""Orders follow the quantity that was really received or delivered (#198).

A Purchase Receipt / Delivery Note sets each linked order line to the total received / delivered
quantity; cancelling one restores the original order quantity. The change goes through the
"Update Items" logic, so amounts, taxes, percentages and status are recalculated the standard way.
"""

import json

import frappe
from frappe import _
from frappe.utils import cint, flt, strip_html

from agrawa.overrides.accounts_controller import _update_child_qty_rate
from agrawa.overrides.service_items import get_service_item_codes
from agrawa.overrides.spreader_fee import get_goods_tonnage, get_spreader_fee_item, get_spreader_fee_qty

DEFAULT_TOLERANCE = 20
SAVEPOINT = "agrawa_order_qty"
DROP_SHIP_SAVEPOINT = "agrawa_drop_ship_delivery"

# Per source document: the order it updates, the links on its rows, the row qty it adds to the
# order line, and the order line field that holds the total over all source documents.
SOURCES = {
	"Purchase Receipt": frappe._dict(
		order_doctype="Purchase Order",
		order_field="purchase_order",
		line_field="purchase_order_item",
		qty_field="received_qty",
		total_field="received_qty",
	),
	"Delivery Note": frappe._dict(
		order_doctype="Sales Order",
		order_field="against_sales_order",
		line_field="so_detail",
		qty_field="qty",
		total_field="delivered_qty",
	),
}

DATE_FIELDS = {"Purchase Order": "schedule_date", "Sales Order": "delivery_date"}

# Purchase Order statuses in which the drop-ship "Delivered" dialog is refused (#199).
NOT_DELIVERABLE_STATUSES = ("Delivered", "Closed", "On Hold")


def get_tolerance() -> float:
	"""Quantity deviation tolerance (%) from Stock Settings, 20 if not set."""
	value = frappe.db.get_single_value("Stock Settings", "custom_qty_deviation_tolerance")
	return DEFAULT_TOLERANCE if value is None else flt(value)


def get_linked_lines(doc) -> dict:
	"""Goods rows of a source document that are linked to an order line.

	Returns {order name: {order line name: qty of this document}}. Service lines (#197) are
	left out: their delivered qty follows the goods.
	"""
	source = SOURCES[doc.doctype]
	service_items = get_service_item_codes({row.item_code for row in doc.items})

	lines = {}
	for row in doc.items:
		order_name, line_name = row.get(source.order_field), row.get(source.line_field)
		if not order_name or not line_name or row.item_code in service_items:
			continue

		order_lines = lines.setdefault(order_name, {})
		order_lines[line_name] = order_lines.get(line_name, 0) + flt(row.get(source.qty_field))

	return lines


@frappe.whitelist(methods=["GET"])
def get_qty_deviations(doctype: str, name: str) -> dict:
	"""Lines of a draft Purchase Receipt / Delivery Note that deviate from the ordered qty by more
	than the tolerance, for the confirmation before submit.

	The total is what the order line would hold after submit: received / delivered so far plus
	this document. It is compared with the original order qty. Exactly the tolerance is accepted.
	"""
	if doctype not in SOURCES:
		frappe.throw(_("Quantity deviation check is not available for {0}").format(_(doctype)))

	doc = frappe.get_doc(doctype, name)
	doc.check_permission("read")
	tolerance = get_tolerance()
	result = {"tolerance": tolerance, "lines": []}
	if doc.docstatus != 0 or doc.is_return or doc.get("custom_partial_delivery"):
		return result

	source = SOURCES[doctype]
	fields = ["idx", "item_code", "item_name", "uom", "qty", "custom_original_qty", source.total_field]
	for lines in get_linked_lines(doc).values():
		for line_name, doc_qty in lines.items():
			line = frappe.db.get_value(f"{source.order_doctype} Item", line_name, fields, as_dict=True)
			ordered = flt(line.custom_original_qty) or flt(line.qty)
			total = flt(line.get(source.total_field)) + doc_qty
			if not ordered:
				continue

			deviation = flt((total - ordered) / ordered * 100, 6)
			if abs(deviation) > tolerance:
				result["lines"].append(
					{
						"idx": line.idx,
						"item_code": line.item_code,
						"item_name": line.item_name,
						"uom": line.uom,
						"ordered": ordered,
						"total": total,
						"deviation": deviation,
					}
				)

	return result


def adjust_orders_on_submit(doc, method=None):
	"""Purchase Receipt / Delivery Note submitted: order lines follow the total received / delivered qty.

	Runs after ERPNext's on_submit, so the order line total already includes this document.
	Returns and documents marked "Partial delivery" leave the order as it is.
	A Sales Order with a changed goods line then gets its spreader fee updated (#200).
	"""
	if doc.is_return or doc.get("custom_partial_delivery"):
		return

	source = SOURCES[doc.doctype]
	line_doctype = f"{source.order_doctype} Item"
	for order_name, lines in get_linked_lines(doc).items():
		changed = False
		for line_name in lines:
			line = frappe.get_doc(line_doctype, line_name)
			precision = line.precision("qty")
			total = flt(line.get(source.total_field), precision)
			if total <= 0 or total == flt(line.qty, precision):
				continue

			if set_order_line_qty(source.order_doctype, order_name, line_name, total, doc):
				changed = True

		if changed and source.order_doctype == "Sales Order":
			update_spreader_fee(order_name, doc)


def restore_orders_on_cancel(doc, method=None):
	"""Purchase Receipt / Delivery Note cancelled: adjusted order lines get their original qty back.

	Any non-return document linked to an adjusted line restores it, also one marked
	"Partial delivery" (#198, log #3). A later submit adjusts the line again.
	The spreader fee lines of a linked Sales Order are restored too (#200).
	"""
	if doc.is_return:
		return

	source = SOURCES[doc.doctype]
	line_doctype = f"{source.order_doctype} Item"
	for order_name, lines in get_linked_lines(doc).items():
		for line_name in lines:
			line = frappe.get_doc(line_doctype, line_name)
			original_qty = flt(line.custom_original_qty)
			if not original_qty:
				continue

			if original_qty == flt(line.qty, line.precision("qty")):
				line.db_set("custom_original_qty", 0, update_modified=False)
				continue

			set_order_line_qty(source.order_doctype, order_name, line_name, original_qty, doc, restore=True)

		if source.order_doctype == "Sales Order":
			restore_spreader_fee(order_name, doc)


def set_order_line_qty(
	order_doctype,
	order_name,
	line_name,
	new_qty,
	source_doc,
	restore=False,
	raise_on_refusal=False,
	allow_below_billed=False,
) -> bool:
	"""Set one order line to new_qty the way "Update Items" does.

	Adjust (restore=False): the line's qty before the first change is kept in custom_original_qty.
	Restore (restore=True): custom_original_qty is cleared afterwards.
	A drop-ship Purchase Order line gets received_qty = new_qty first, as ERPNext sets it on save;
	otherwise "Update Items" refuses a qty below the old one (#199).
	If ERPNext refuses the change, nothing is changed. With raise_on_refusal the error is raised to
	the caller; otherwise the user gets a message, an Error Log is written and the caller's
	submit / cancel goes on. allow_below_billed lets the amount fall below the billed amount (#199).
	Returns True if the line was changed.
	"""
	line_doctype = f"{order_doctype} Item"
	line = frappe.db.get_value(
		line_doctype,
		line_name,
		["idx", "item_code", "qty", "uom", "custom_original_qty", "delivered_by_supplier"],
		as_dict=True,
	)
	message_count = len(frappe.local.message_log)
	frappe.db.savepoint(SAVEPOINT)

	try:
		if not restore and not line.custom_original_qty:
			frappe.db.set_value(
				line_doctype, line_name, "custom_original_qty", line.qty, update_modified=False
			)

		if order_doctype == "Purchase Order" and line.delivered_by_supplier:
			frappe.db.set_value(line_doctype, line_name, "received_qty", new_qty, update_modified=False)

		order = frappe.get_doc(order_doctype, order_name)
		trans_items = build_trans_items(order, line_name, new_qty)
		_update_child_qty_rate(
			order_doctype,
			json.dumps(trans_items),
			order_name,
			ignore_permissions=True,
			allow_below_billed=allow_below_billed,
		)

		if restore:
			frappe.db.set_value(line_doctype, line_name, "custom_original_qty", 0, update_modified=False)
	except frappe.ValidationError as error:
		frappe.db.rollback(save_point=SAVEPOINT)
		del frappe.local.message_log[message_count:]
		if raise_on_refusal:
			raise

		report_refusal(order_doctype, order_name, line, error)
		return False

	add_order_comment(order_doctype, order_name, line, new_qty, source_doc, restore)
	return True


def update_spreader_fee(order_name, source_doc):
	"""Spreader fee lines of a Sales Order follow its goods tonnage, after a goods line changed (#200).

	Goes through set_order_line_qty, so the original qty is kept and a comment is added. A refusal is
	reported, never raised: the goods change stays (#200 log #9).
	"""
	spreader_fee_item = get_spreader_fee_item()
	if not spreader_fee_item:
		return

	order = frappe.get_doc("Sales Order", order_name)
	fee_rows = [row for row in order.items if row.item_code == spreader_fee_item]
	if not fee_rows:
		return

	precision = fee_rows[0].precision("qty")
	new_qty = get_spreader_fee_qty(get_goods_tonnage(order, spreader_fee_item), precision)
	if new_qty is None:
		return

	for row in fee_rows:
		if flt(row.qty, precision) != new_qty:
			set_fee_line_qty(order_name, row, new_qty, source_doc)


def restore_spreader_fee(order_name, source_doc):
	"""Spreader fee lines get back their qty from before the first automatic change (#200, log #4)."""
	spreader_fee_item = get_spreader_fee_item()
	if not spreader_fee_item:
		return

	order = frappe.get_doc("Sales Order", order_name)
	for row in order.items:
		original_qty = flt(row.custom_original_qty)
		if row.item_code != spreader_fee_item or not original_qty:
			continue

		if original_qty == flt(row.qty, row.precision("qty")):
			row.db_set("custom_original_qty", 0, update_modified=False)
			continue

		set_fee_line_qty(order_name, row, original_qty, source_doc, restore=True)


def set_fee_line_qty(order_name, row, qty, source_doc, restore=False):
	"""set_order_line_qty for a spreader fee line.

	Service lines count as delivered once the goods are (#197), and "Update Items" refuses a qty
	below the delivered qty. Their delivered qty is derived, so it is cleared here and set again by
	the status update of "Update Items"; on a refusal the old value is put back.
	"""
	delivered_qty = row.delivered_qty
	row.db_set("delivered_qty", 0, update_modified=False)
	if not set_order_line_qty("Sales Order", order_name, row.name, qty, source_doc, restore=restore):
		row.db_set("delivered_qty", delivered_qty, update_modified=False)


def build_trans_items(order, line_name, new_qty) -> list[dict]:
	"""Input for "Update Items": every line of the order unchanged, except the qty of line_name.

	All lines must be passed: "Update Items" deletes the lines that are missing.
	"""
	date_field = DATE_FIELDS[order.doctype]
	return [
		{
			"docname": row.name,
			"idx": row.idx,
			"item_code": row.item_code,
			"qty": new_qty if row.name == line_name else row.qty,
			"rate": row.rate,
			"uom": row.uom,
			"conversion_factor": row.conversion_factor,
			date_field: str(row.get(date_field)) if row.get(date_field) else None,
		}
		for row in order.items
	]


def report_refusal(order_doctype, order_name, line, error):
	reason = strip_html(str(error))
	frappe.log_error(
		title="Order qty adjustment failed",
		message=f"{order_doctype} {order_name} line {line.idx}: {reason}\n\n{frappe.get_traceback()}",
		reference_doctype=order_doctype,
		reference_name=order_name,
	)
	frappe.msgprint(
		_("Order {0} line {1} could not be adjusted: {2}").format(order_name, line.idx, reason),
		indicator="orange",
	)


def add_order_comment(order_doctype, order_name, line, new_qty, source_doc, restore):
	old_qty, new_qty = format_qty(line.qty), format_qty(new_qty)
	if restore:
		text = _("Line {0} ({1}): qty restored from {2} to {3} {4} because {5} {6} was cancelled")
	else:
		text = _("Line {0} ({1}): qty changed from {2} to {3} {4} by {5} {6}")

	content = text.format(
		line.idx, line.item_code, old_qty, new_qty, line.uom, _(source_doc.doctype), source_doc.name
	)
	add_info_comment(order_doctype, order_name, content)


def add_info_comment(doctype, name, content):
	frappe.get_doc(
		{
			"doctype": "Comment",
			"comment_type": "Info",
			"reference_doctype": doctype,
			"reference_name": name,
			"content": content,
		}
	).insert(ignore_permissions=True)


def format_qty(qty) -> str:
	return frappe.format_value(qty, {"fieldtype": "Float"})


@frappe.whitelist(methods=["GET"])
def get_drop_ship_delivery(name: str) -> dict:
	"""Drop-ship lines of a Purchase Order for the "Delivered" dialog (#199).

	Per line: ordered qty, original qty (before any #198 / #199 change, for the tolerance), qty
	recorded by partial deliveries so far, and the prefill (the rest, not below 0).
	"""
	po = get_deliverable_purchase_order(name)
	lines = []
	for row in get_drop_ship_lines(po):
		delivered_qty = flt(row.custom_delivered_qty)
		lines.append(
			{
				"po_item": row.name,
				"idx": row.idx,
				"item_code": row.item_code,
				"item_name": row.item_name,
				"uom": row.uom,
				"qty": flt(row.qty),
				"original_qty": flt(row.custom_original_qty) or flt(row.qty),
				"delivered_qty": delivered_qty,
				"prefill": max(flt(row.qty, row.precision("qty")) - delivered_qty, 0),
			}
		)

	return {"tolerance": get_tolerance(), "lines": lines}


@frappe.whitelist(methods=["GET"])
def preview_drop_ship_delivery(name: str, lines: str, partial: int = 0) -> dict:
	"""What the "Delivered" dialog must confirm before mark_drop_ship_delivered (#199). Writes nothing.

	deviations: lines whose total delivered qty deviates from the original qty by more than the
	tolerance (exactly the tolerance is accepted), in the format of get_qty_deviations.
	invoiced: Sales Order lines whose new amount falls below the invoiced amount ("less", credit note
	needed), or fully invoiced lines that grow ("more", additional invoice needed).
	nothing_more: lines with 0 entered, booked with the qty recorded so far (log #24).
	A partial delivery changes no quantities and needs no confirmation (A1).
	"""
	po = get_deliverable_purchase_order(name)
	partial = cint(partial)
	delivery = parse_delivery_lines(po, lines, partial)
	tolerance = get_tolerance()
	result = {"tolerance": tolerance, "deviations": [], "invoiced": [], "nothing_more": []}
	if partial:
		return result

	for row, qty in delivery:
		total = get_total_delivered(row, qty)
		if not qty:
			result["nothing_more"].append(
				{
					"idx": row.idx,
					"item_code": row.item_code,
					"item_name": row.item_name,
					"uom": row.uom,
					"total": total,
				}
			)

		ordered = flt(row.custom_original_qty) or flt(row.qty)
		deviation = flt((total - ordered) / ordered * 100, 6) if ordered else 0
		if abs(deviation) > tolerance:
			result["deviations"].append(
				{
					"idx": row.idx,
					"item_code": row.item_code,
					"item_name": row.item_name,
					"uom": row.uom,
					"ordered": ordered,
					"total": total,
					"deviation": deviation,
				}
			)

		so_line = get_sales_order_line(row)
		if not so_line or not flt(so_line.billed_amt):
			continue

		target_qty = get_so_target_qty(so_line, row.name, total)
		if target_qty == flt(so_line.qty, so_line.qty_precision):
			continue

		if is_below_billed(so_line, target_qty):
			direction = "less"
		elif target_qty > so_line.qty and is_fully_invoiced(so_line):
			direction = "more"
		else:
			continue

		result["invoiced"].append(
			{
				"sales_order": so_line.parent,
				"so_idx": so_line.idx,
				"item_code": so_line.item_code,
				"uom": so_line.uom,
				"so_qty": flt(so_line.qty),
				"billed_qty": get_billed_qty(so_line),
				"new_so_qty": target_qty,
				"direction": direction,
			}
		)

	return result


@frappe.whitelist(methods=["POST"])
def mark_drop_ship_delivered(name: str, lines: str, partial: int = 0):
	"""Book the actual delivered qty of the drop-ship lines from the "Delivered" dialog (#199).

	lines: JSON [{"po_item": Purchase Order Item name, "qty": delivered qty}].
	Partial delivery: the qty is added to the recorded qty; quantities and status stay.
	Final delivery: orders follow the total delivered qty, then the Purchase Order is Delivered.
	The confirmations (tolerance, invoiced Sales Order lines) are asked by the dialog before.
	"""
	po = get_deliverable_purchase_order(name, for_update=True)
	partial = cint(partial)
	delivery = parse_delivery_lines(po, lines, partial)
	if partial:
		record_partial_delivery(po, delivery)
	else:
		record_final_delivery(po, delivery)


def record_partial_delivery(po, delivery):
	"""Add the delivered qty to each line's recorded qty, then update the Sales Orders' delivery status.

	Purchase Order and Sales Order quantities and the Purchase Order status do not change.
	"""
	for row, qty in delivery:
		if not qty:
			continue

		total = flt(row.custom_delivered_qty) + qty
		row.db_set("custom_delivered_qty", total, update_modified=False)
		add_info_comment(
			po.doctype,
			po.name,
			_("Partial delivery recorded: line {0} ({1}) {2} {3}, total delivered {4} {3}").format(
				row.idx, row.item_code, format_qty(qty), row.uom, format_qty(total)
			),
		)

	po.update_delivered_qty_in_sales_order()
	po.notify_update()


def record_final_delivery(po, delivery):
	"""Final delivery: each drop-ship line gets its total delivered qty, then the Purchase Order is
	marked Delivered.

	All or nothing: if "Update Items" refuses a change, everything is rolled back and the error is
	raised, so the dialog stays open. A Sales Order line may fall below its invoiced amount, which the
	user confirmed in the dialog (R11, log #23); a comment says a credit note is needed.
	Then the changed Sales Orders get their spreader fee updated; a refusal there is only reported (#200).
	"""
	frappe.db.savepoint(DROP_SHIP_SAVEPOINT)
	try:
		changed_orders = set()
		for row, qty in delivery:
			if sales_order := book_final_line(po, row, qty):
				changed_orders.add(sales_order)

		po.reload()
		po.update_status("Delivered")
		po.update_delivered_qty_in_sales_order()
		for sales_order in sorted(changed_orders):
			update_spreader_fee(sales_order, po)
	except Exception:
		frappe.db.rollback(save_point=DROP_SHIP_SAVEPOINT)
		raise


def book_final_line(po, row, qty) -> str | None:
	"""Purchase Order line qty = total delivered; its Sales Order line = sum of its drop-ship lines.

	Returns the Sales Order if its line was changed.
	"""
	total = get_total_delivered(row, qty)
	if total != flt(row.qty, row.precision("qty")):
		change_order_line("Purchase Order", po.name, row.name, row.idx, total, po)

	frappe.db.set_value("Purchase Order Item", row.name, "custom_delivered_qty", total, update_modified=False)

	so_line = get_sales_order_line(row)
	if not so_line:
		return None

	target_qty = get_so_target_qty(so_line, row.name, total)
	if target_qty == flt(so_line.qty, so_line.qty_precision):
		return None

	below_billed = is_below_billed(so_line, target_qty)
	change_order_line(
		"Sales Order",
		so_line.parent,
		so_line.name,
		so_line.idx,
		target_qty,
		po,
		allow_below_billed=below_billed,
	)
	if below_billed:
		add_info_comment(
			"Sales Order",
			so_line.parent,
			_(
				"Line {0} ({1}): qty lowered to {2} {3}, below the invoiced qty {4} {3}; a credit note is needed"
			).format(
				so_line.idx,
				so_line.item_code,
				format_qty(target_qty),
				so_line.uom,
				format_qty(get_billed_qty(so_line)),
			),
		)

	return so_line.parent


def get_total_delivered(row, qty) -> float:
	"""Qty recorded by partial deliveries plus the qty entered now."""
	return flt(flt(row.custom_delivered_qty) + qty, row.precision("qty"))


def change_order_line(order_doctype, order_name, line_name, idx, new_qty, po, allow_below_billed=False):
	"""set_order_line_qty for the dialog: a refusal is raised with the order and line it concerns."""
	try:
		set_order_line_qty(
			order_doctype,
			order_name,
			line_name,
			new_qty,
			po,
			raise_on_refusal=True,
			allow_below_billed=allow_below_billed,
		)
	except frappe.ValidationError as error:
		frappe.throw(
			_("{0} {1}, line {2}: the quantity could not be changed: {3}").format(
				_(order_doctype), order_name, idx, strip_html(str(error))
			),
			title=_("Quantity not changed"),
		)


def get_sales_order_line(row):
	"""The submitted Sales Order line of a drop-ship Purchase Order line, or None."""
	if not row.sales_order_item:
		return None

	so_line = frappe.db.get_value(
		"Sales Order Item",
		row.sales_order_item,
		[
			"name",
			"parent",
			"idx",
			"item_code",
			"qty",
			"uom",
			"conversion_factor",
			"rate",
			"amount",
			"billed_amt",
			"docstatus",
		],
		as_dict=True,
	)
	if not so_line or so_line.docstatus != 1:
		return None

	so_line.qty_precision = frappe.get_precision("Sales Order Item", "qty")
	return so_line


def get_so_target_qty(so_line, po_item_name, new_po_qty) -> float:
	"""Sales Order line qty = sum of the qty of its drop-ship Purchase Order lines, converted through
	stock qty into the Sales Order unit (#199, log #15). new_po_qty replaces the qty of po_item_name.
	"""
	po_lines = frappe.db.sql(
		"""
		select poi.name, poi.qty, poi.conversion_factor
		from `tabPurchase Order Item` poi
		join `tabPurchase Order` po on po.name = poi.parent
		where poi.sales_order_item = %(so_line)s
			and poi.item_code = %(item_code)s
			and poi.delivered_by_supplier = 1
			and po.docstatus = 1
		""",
		{"so_line": so_line.name, "item_code": so_line.item_code},
		as_dict=True,
	)
	stock_qty = sum(
		flt(new_po_qty if line.name == po_item_name else line.qty) * flt(line.conversion_factor)
		for line in po_lines
	)
	return flt(stock_qty / flt(so_line.conversion_factor or 1), so_line.qty_precision)


def is_below_billed(so_line, new_qty) -> bool:
	"""The Sales Order line amount for new_qty would be below the amount already invoiced."""
	precision = frappe.get_precision("Sales Order Item", "amount")
	return flt(so_line.billed_amt, precision) > flt(flt(so_line.rate) * new_qty, precision)


def get_billed_qty(so_line) -> float:
	"""Invoiced qty of a Sales Order line, from its billed amount and rate."""
	if not flt(so_line.rate):
		return 0
	return flt(flt(so_line.billed_amt) / flt(so_line.rate), so_line.qty_precision)


def is_fully_invoiced(so_line) -> bool:
	precision = frappe.get_precision("Sales Order Item", "amount")
	billed_amt = flt(so_line.billed_amt, precision)
	return billed_amt > 0 and billed_amt >= flt(so_line.amount, precision)


def get_deliverable_purchase_order(name: str, for_update=False):
	"""The Purchase Order, if the user may mark it delivered and it has drop-ship lines.

	for_update locks the Purchase Order row until the end of the request.
	"""
	frappe.has_permission("Purchase Order", "submit", name, throw=True)
	po = frappe.get_doc("Purchase Order", name, for_update=for_update)
	if po.docstatus != 1 or po.status in NOT_DELIVERABLE_STATUSES:
		frappe.throw(
			_("Purchase Order {0} cannot be marked as delivered in status {1}").format(po.name, _(po.status))
		)

	if not get_drop_ship_lines(po):
		frappe.throw(_("Purchase Order {0} has no drop-ship lines").format(po.name))

	check_conversion_factors(po)
	return po


def check_conversion_factors(po):
	"""Each drop-ship line and its Sales Order line need a conversion factor, so that quantities can
	be converted between the Purchase Order and the Sales Order unit (#199)."""
	for row in get_drop_ship_lines(po):
		so_line = get_sales_order_line(row)
		if flt(row.conversion_factor) <= 0 or (so_line and flt(so_line.conversion_factor) <= 0):
			frappe.throw(
				_(
					"Row {0} ({1}): no conversion factor between {2} and the unit of the Sales Order line. Set the conversion factor first."
				).format(row.idx, row.item_code, row.uom),
				title=_("Conversion factor missing"),
			)


def get_drop_ship_lines(po) -> list:
	return [row for row in po.items if row.delivered_by_supplier]


def parse_delivery_lines(po, lines, partial) -> list[tuple]:
	"""Check the dialog input and return [(Purchase Order Item row, delivered qty)].

	Final delivery: every drop-ship line once, each qty >= 0; a line with 0 needs a qty recorded by
	earlier partial deliveries (the rest never came, or the Purchase Order was re-opened).
	Partial delivery: any drop-ship lines, each qty >= 0, at least one qty > 0; the recorded total
	must stay below the line qty, otherwise it is a final delivery.
	"""
	rows = {row.name: row for row in get_drop_ship_lines(po)}
	result = []
	for position, line in enumerate(frappe.parse_json(lines) or [], start=1):
		row = rows.get(line.get("po_item"))
		if not row or any(row is seen for seen, _qty in result):
			frappe.throw(_("Row {0} is not a drop-ship line of this Purchase Order").format(position))

		qty = flt(line.get("qty"), row.precision("qty"))
		if qty < 0:
			frappe.throw(_("Row {0}: the delivered quantity cannot be negative").format(row.idx))

		total = get_total_delivered(row, qty)
		if not partial and total == 0:
			frappe.throw(_("Row {0}: the delivered quantity must be greater than 0").format(row.idx))

		if partial and qty and total >= flt(row.qty, row.precision("qty")):
			frappe.throw(
				_(
					'Row {0}: with this partial delivery {1} {2} of {3} {2} are delivered. Untick "Partial delivery" to book the final delivery.'
				).format(row.idx, format_qty(total), row.uom, format_qty(row.qty)),
				title=_("Not a partial delivery"),
			)

		result.append((row, qty))

	if partial and not any(qty for _row, qty in result):
		frappe.throw(_("Enter a delivered quantity for at least one row"))

	if not partial and len(result) != len(rows):
		frappe.throw(_("Enter the delivered quantity for every drop-ship row"))

	return result


def get_drop_ship_delivered_qty(sales_order) -> dict:
	"""Delivered qty per drop-ship line of a Sales Order, from its submitted Purchase Order lines (#199).

	A Purchase Order line counts with the qty recorded in the "Delivered" dialog
	(custom_delivered_qty), also after Re-open. Without a recorded qty, it counts with its qty if the
	Purchase Order is Delivered, as in ERPNext. The qty is converted into the Sales Order unit
	(Purchase Order factor / Sales Order factor). If a factor is missing, the qty is taken as it is:
	this runs for every Sales Order update and must not fail; the dialog refuses such lines.
	Returns {Sales Order Item name: delivered qty}.
	"""
	line_names = [row.name for row in sales_order.items if row.delivered_by_supplier]
	if not line_names:
		return {}

	rows = frappe.db.sql(
		"""
		select poi.sales_order_item, sum(
			case
				when poi.custom_delivered_qty > 0 then poi.custom_delivered_qty
				when po.status = 'Delivered' then poi.qty
				else 0
			end
			* case
				when poi.conversion_factor > 0 and soi.conversion_factor > 0
				then poi.conversion_factor / soi.conversion_factor
				else 1
			end
		)
		from `tabPurchase Order Item` poi
		join `tabPurchase Order` po on po.name = poi.parent
		join `tabSales Order Item` soi on soi.name = poi.sales_order_item
		where poi.sales_order_item in %(line_names)s
			and poi.item_code = soi.item_code
			and po.docstatus = 1
		group by poi.sales_order_item
		""",
		{"line_names": line_names},
	)
	precision = frappe.get_precision("Sales Order Item", "delivered_qty")
	return {line_name: flt(qty, precision) for line_name, qty in rows}
