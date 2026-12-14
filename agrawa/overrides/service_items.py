import frappe


def get_service_item_group():
	"""Return the item group of service items from Agrawa Settings, or None if not set."""
	return frappe.db.get_single_value("Agrawa Settings", "service_item_group") or None
