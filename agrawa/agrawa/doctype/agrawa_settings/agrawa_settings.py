# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class AgrawaSettings(Document):
	def validate(self):
		self.validate_service_item_group()
		self.validate_spreader_fee_item()

	def validate_service_item_group(self):
		if self.service_item_group and frappe.db.get_value("Item Group", self.service_item_group, "is_group"):
			frappe.throw(
				_("Service Item Group must be an item group without subgroups."),
				title=_("Invalid Service Item Group"),
			)

	def validate_spreader_fee_item(self):
		"""The spreader fee is a service; as goods it would count towards its own tonnage (#200)."""
		if not self.spreader_fee_item:
			return

		item_group = frappe.db.get_value("Item", self.spreader_fee_item, "item_group")
		if not self.service_item_group or item_group != self.service_item_group:
			frappe.throw(
				_("Spreader Fee Item must be in the Service Item Group."),
				title=_("Invalid Spreader Fee Item"),
			)
