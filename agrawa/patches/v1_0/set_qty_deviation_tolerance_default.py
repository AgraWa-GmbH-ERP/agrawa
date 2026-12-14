import frappe

DOCTYPE = "Stock Settings"
FIELD = "custom_qty_deviation_tolerance"
DEFAULT_TOLERANCE = 20


def execute():
	"""Show the default quantity deviation tolerance in Stock Settings (#198).

	Single DocTypes don't apply a Custom Field default to the stored value, so the field would stay
	empty. A value that a user has already set is kept.

	Fixtures (the Custom Field) are synced after post-model-sync patches, so the field may not
	exist yet: read and write tabSingles directly, as get_single_value checks the meta.
	"""
	singles = frappe.qb.DocType("Singles")
	stored = (
		frappe.qb.from_(singles)
		.select(singles.value)
		.where((singles.doctype == DOCTYPE) & (singles.field == FIELD))
		.run()
	)
	if not stored:
		frappe.db.set_single_value(DOCTYPE, FIELD, DEFAULT_TOLERANCE)
