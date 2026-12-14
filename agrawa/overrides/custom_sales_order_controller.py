import frappe
from erpnext.selling.doctype.sales_order.sales_order import SalesOrder
import erpnext.controllers.taxes_and_totals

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
        """Drop-ship and Update Items path: let service lines follow the goods (#197)."""
        super().update_delivery_status()
        update_service_lines(self)
