import frappe
from frappe.utils import flt


@frappe.whitelist(methods=["GET"])
def get_service_item_group() -> str | None:
	"""Return the item group of service items from Agrawa Settings, or None if not set.

	Whitelisted because sales users cannot read Agrawa Settings (System Manager only).
	"""
	return frappe.db.get_single_value("Agrawa Settings", "service_item_group") or None


def get_service_item_codes(item_codes):
	"""Return the subset of item_codes whose item group is the Service Item Group."""
	group = get_service_item_group()
	if not group or not item_codes:
		return set()

	return set(
		frappe.get_all("Item", filters={"name": ["in", list(item_codes)], "item_group": group}, pluck="name")
	)


def update_service_lines(sales_order):
	"""Deliver service lines together with the goods of a submitted Sales Order.

	All goods lines fully delivered (or no goods lines): service lines get delivered_qty = qty.
	Otherwise service lines get delivered_qty = 0, also when a Delivery Note delivered them.
	Then per_delivered and delivery_status are recalculated. The caller sets the status.
	Returns True when the Sales Order has service lines and was recalculated.
	"""
	if sales_order.docstatus != 1:
		return False

	service_items = get_service_item_codes({row.item_code for row in sales_order.items})
	if not service_items:
		return False

	goods_rows = [row for row in sales_order.items if row.item_code not in service_items]
	goods_delivered = all(is_fully_delivered(row) for row in goods_rows)

	for row in sales_order.items:
		if row.item_code in service_items:
			delivered_qty = row.qty if goods_delivered else 0
			if flt(row.delivered_qty) != flt(delivered_qty):
				row.db_set("delivered_qty", delivered_qty, update_modified=False)

	set_delivery_percent(sales_order)
	return True


def is_fully_delivered(row):
	precision = row.precision("qty")
	return flt(row.delivered_qty, precision) >= flt(row.qty, precision)


def set_delivery_percent(sales_order):
	"""Recalculate per_delivered and delivery_status the way ERPNext's status updater does."""
	total_qty = sum(abs(flt(row.qty)) for row in sales_order.items)
	delivered_qty = sum(min(abs(flt(row.delivered_qty)), abs(flt(row.qty))) for row in sales_order.items)
	per_delivered = flt(delivered_qty / total_qty * 100, 6) if total_qty else 0

	if per_delivered < 0.001:
		delivery_status = "Not Delivered"
	elif per_delivered >= 99.999999:
		delivery_status = "Fully Delivered"
	else:
		delivery_status = "Partly Delivered"

	sales_order.db_set(
		{"per_delivered": per_delivered, "delivery_status": delivery_status}, update_modified=False
	)


def update_service_lines_after_delivery(doc, method=None):
	"""Delivery Note, or Sales Invoice with Update Stock, submitted or cancelled (#197)."""
	if doc.doctype == "Sales Invoice":
		if not doc.update_stock:
			return
		sales_orders = {row.sales_order for row in doc.items if row.sales_order}
	else:
		sales_orders = {row.against_sales_order for row in doc.items if row.against_sales_order}

	for name in sales_orders:
		sales_order = frappe.get_doc("Sales Order", name)
		if update_service_lines(sales_order):
			sales_order.set_status(update=True)
			sales_order.notify_update()


def update_service_lines_on_submit(doc, method=None):
	"""Sales Order submitted: an order with only service lines is delivered at once (#197)."""
	if update_service_lines(doc):
		doc.set_status(update=True)
