"""The Sales Order → Opportunity back-link.

ERPNext's own opportunity-to-order mapper carries the commercial terms, but it cannot carry
a link to the record the order came from: Sales Order has no `opportunity` field. Without
one, the only way back is the customer PO number — free text that a user may mistype, or
leave blank, which would leave the project with no opportunity and no bidder on the
executive dashboard.

The field is editable, like `Project.custom_opportunity`, so a wrong link can be corrected
rather than being frozen at creation.

Idempotent like the rest of ``flowire.setup``: adopts an existing field instead of
duplicating it, and touches nothing it did not create.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_field

MODULE = "Flowire"
DT = "Sales Order"

SALES_ORDER_FIELDS = (
	{
		"fieldname": "custom_opportunity",
		"label": "Opportunity",
		"fieldtype": "Link",
		"options": "Opportunity",
		"insert_after": "customer",
		"description": "Set when the order is raised from an opportunity; carries the bid and bidder.",
	},
)


def sync() -> int:
	"""Create/adopt the back-link field. Returns how many were created."""
	if not frappe.db.exists("DocType", DT):
		return 0

	created = 0
	for spec in SALES_ORDER_FIELDS:
		created += _ensure(spec)

	if created:
		frappe.db.commit()
		frappe.clear_cache(doctype=DT)
		frappe.logger().info(f"[flowire] sales_order_fields.sync created {created} field(s)")
	return created


def _ensure(spec: dict) -> int:
	fieldname = spec["fieldname"]
	existing = frappe.db.get_value("Custom Field", {"dt": DT, "fieldname": fieldname}, "name")
	if existing:
		if not frappe.db.get_value("Custom Field", existing, "module"):
			frappe.db.set_value("Custom Field", existing, "module", MODULE, update_modified=False)
		return 0

	create_custom_field(
		DT,
		{
			"fieldname": fieldname,
			"label": spec["label"],
			"fieldtype": spec["fieldtype"],
			"options": spec.get("options"),
			"insert_after": spec["insert_after"],
			"description": spec.get("description"),
			"module": MODULE,
			"permlevel": 0,
			"read_only": 0,
		},
		is_system_generated=False,
	)
	return 1
