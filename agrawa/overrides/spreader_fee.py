"""The spreader fee line of a Sales Order follows the goods tonnage (#200).

Spreader fee qty = goods tonnage rounded down to whole tonnes; below 1 t it is not rounded.
"""

import math

import frappe
from frappe.utils import flt

from agrawa.overrides.service_items import get_service_item_codes

# Goods units counted towards the tonnage, and how many of them make one tonne.
# Lines in any other unit (pieces, litres, bags) are ignored.
UNITS_PER_TONNE = {"TO": 1, "Tonne": 1, "ʤ": 10, "Kg": 1000}

# Rounding before the floor, so 10.6 t + 15.7 t = 26.299999... still counts as 26.3 t.
TONNAGE_PRECISION = 6


def get_spreader_fee_item() -> str | None:
	return frappe.db.get_single_value("Agrawa Settings", "spreader_fee_item") or None


def get_goods_tonnage(sales_order, spreader_fee_item) -> float | None:
	"""Sum of the goods lines in tonnes, or None if no goods line is in a weight unit.

	Goods = lines not in the Service Item Group. The spreader fee item never counts as goods.
	"""
	service_items = get_service_item_codes({row.item_code for row in sales_order.items})
	weight_rows = [
		row
		for row in sales_order.items
		if row.item_code != spreader_fee_item
		and row.item_code not in service_items
		and row.uom in UNITS_PER_TONNE
	]
	if not weight_rows:
		return None

	return flt(sum(flt(row.qty) / UNITS_PER_TONNE[row.uom] for row in weight_rows), TONNAGE_PRECISION)


def get_spreader_fee_qty(tonnage, precision) -> float | None:
	"""Whole tonnes, rounded down; below 1 t the tonnage itself. None = leave the line unchanged."""
	if not tonnage or tonnage <= 0:
		return None

	if tonnage < 1:
		return flt(tonnage, precision)

	return math.floor(tonnage)
