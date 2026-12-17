import frappe
from erpnext.selling.doctype.sales_order.sales_order import SalesOrder
import erpnext.controllers.taxes_and_totals
from frappe.utils import flt

from agrawa.overrides.order_qty_deviation import get_drop_ship_delivered_qty
from agrawa.overrides.service_items import update_service_lines


class CustomSalesOrder(SalesOrder):
    """
    Custom Sales Order controller to exclude specific items/item groups
    from additional discount based on Agrawa Settings.
    """

    def calculate_taxes_and_totals(self):
        """
        Override to use custom taxes_and_totals calculation class
        that respects exclusion settings from Agrawa Settings.
        """
        # Import the custom calculation class
        from agrawa.overrides.taxes_and_totals import AgrawaTaxesAndTotals
        
        # Store the original class
        original_class = erpnext.controllers.taxes_and_totals.calculate_taxes_and_totals
        
        try:
            # Temporarily replace with custom class (monkey-patching)
            erpnext.controllers.taxes_and_totals.calculate_taxes_and_totals = AgrawaTaxesAndTotals
            
            # Call parent method - it will now use our custom class
            super().calculate_taxes_and_totals()
            
        finally:
            # Always restore the original class
            erpnext.controllers.taxes_and_totals.calculate_taxes_and_totals = original_class

    def update_delivery_status(self):
        """Drop-ship and Update Items path.

        Replaces ERPNext's method: drop-ship lines get the delivered qty recorded on their
        Purchase Order lines (#199). Then service lines follow the goods (#197).
        """
        drop_ship_delivered = get_drop_ship_delivered_qty(self)
        total_qty, delivered_qty = 0.0, 0.0

        for item in self.items:
            if item.delivered_by_supplier:
                item.db_set(
                    "delivered_qty", drop_ship_delivered.get(item.name, 0), update_modified=False
                )

            delivered_qty += min(item.delivered_qty, item.qty)
            total_qty += item.qty

        if total_qty:
            self.db_set("per_delivered", flt(delivered_qty / total_qty) * 100, update_modified=False)

        update_service_lines(self)
