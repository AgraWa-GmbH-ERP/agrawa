app_name = "agrawa"
app_title = "Agrawa"
app_publisher = "Phamos GmbH"
app_description = "Agrawa Customization"
app_email = "support@phamos.eu"
app_license = "mit"

required_apps = ["print_designer"]

doctype_list_js = {
    "Purchase Invoice": "public/js/purchase_invoice_list.js",
}

app_include_js = "agrawa.bundle.js"

doctype_js = {
    "Customer": "public/js/custom_customer.js",
    "Material Request": "public/js/custom_material_request.js",
    "Sales Order": [
        "public/js/sales_order.js",
        "public/js/bio_faktii_common.js"
    ],
    "Purchase Invoice": "public/js/custom_purchase_invoice.js",
    "Purchase Order": "public/js/custom_purchase_order.js",
    "Quotation": [
        "public/js/quotation.js",
        "public/js/bio_faktii_common.js",
    ],
    "Sales Invoice": [
        "public/js/sales_invoice.js",
        "public/js/bio_faktii_common.js"
    ],
    # "Sales Order": "public/js/sales_order.js",
    "Print Format": "public/js/custom_print_format.js",
    "Purchase Receipt": "public/js/order_qty_deviation.js",
    "Delivery Note": "public/js/order_qty_deviation.js"

}

doc_events = {
    "Sales Invoice": {
        "on_submit": [
            "agrawa.overrides.custom_sales_invoice.update_purchase_invoice_status_on_billing",
            "agrawa.overrides.custom_sales_invoice.auto_add_sales_invoice_to_collective_order",
            "agrawa.overrides.service_items.update_service_lines_after_delivery"
        ],
        "on_cancel": [
            "agrawa.overrides.custom_sales_invoice.unset_sales_invoice_on_sales_order_item_allocation",
            "agrawa.overrides.service_items.update_service_lines_after_delivery"
        ],
        "on_trash": "agrawa.overrides.custom_sales_invoice.unset_sales_invoice_on_sales_order_item_allocation"
    },
    "Sales Order": {
        "before_save": "agrawa.overrides.custom_sales_order.set_dropshipping_data",
        "on_submit": "agrawa.overrides.service_items.update_service_lines_on_submit"
    },
    "Delivery Note": {
        # The order qty follows the delivery first (#198), then the service lines follow the goods (#197).
        "on_submit": [
            "agrawa.overrides.order_qty_deviation.adjust_orders_on_submit",
            "agrawa.overrides.service_items.update_service_lines_after_delivery"
        ],
        "on_cancel": [
            "agrawa.overrides.order_qty_deviation.restore_orders_on_cancel",
            "agrawa.overrides.service_items.update_service_lines_after_delivery"
        ]
    },
    "Purchase Receipt": {
        "on_submit": "agrawa.overrides.order_qty_deviation.adjust_orders_on_submit",
        "on_cancel": "agrawa.overrides.order_qty_deviation.restore_orders_on_cancel"
    }
}

override_doctype_class = {
    "Purchase Order": "agrawa.overrides.purchase_order_autoname.CustomPurchaseOrder",
    "Sales Invoice": "agrawa.overrides.custom_sales_invoice_controller.CustomSalesInvoice",
    "Quotation": "agrawa.overrides.custom_quotation_controller.CustomQuotation",
    "Sales Order": "agrawa.overrides.custom_sales_order_controller.CustomSalesOrder",


}

override_whitelisted_methods = {
    "erpnext.selling.doctype.sales_order.sales_order.make_purchase_order": "agrawa.overrides.sales_order_to_purchase_order.make_purchase_order",
    "erpnext.controllers.accounts_controller.update_child_qty_rate": "agrawa.overrides.accounts_controller.update_child_qty_rate",
    "erpnext.buying.doctype.purchase_order.purchase_order.make_purchase_invoice": "agrawa.overrides.purchase_order_autoname.make_purchase_invoice"
}

fixtures = [

    {"dt": "Custom Field", "filters": [
        [
            "module", "=", "Agrawa"
        ]
    ]},
    {"dt": "Property Setter", "filters": [
        [
            "module", "=", "Agrawa"
        ]
    ]},
    {
        "dt": "Letter Head",
        "filters": [
            [
                "name", "in", [
                    "AgraWa Letterhead",
                ]
            ]
        ]
    },
]

override_doctype_dashboards = {
    "Purchase Invoice": "agrawa.overrides.custom_dashboard.purchase_invoice_dashboard",
    "Sales Order": "agrawa.overrides.custom_dashboard.sales_order_dashboard",
    "Purchase Order": "agrawa.overrides.custom_dashboard.purchase_order_dashboard",
    "Sales Invoice": "agrawa.overrides.custom_dashboard.sales_invoice_dashboard"
}

jinja = {
    "methods": ["agrawa.utils.get_merged_so_items_from_po"]
}

after_migrate = ["agrawa.setup_chromium.setup_print_designer_chromium"]