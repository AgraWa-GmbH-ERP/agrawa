# Copyright (c) 2026, Phamos GmbH and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class AgrawaSettings(Document):
	def validate(self):
		self.validate_service_item_group()

	def validate_service_item_group(self):
		if self.service_item_group and frappe.db.get_value("Item Group", self.service_item_group, "is_group"):
			frappe.throw(
				_("Service Item Group must be an item group without subgroups."),
				title=_("Invalid Service Item Group"),
			)
