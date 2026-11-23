"""Guarantee fields the executive dashboard needs and ERPNext does not have.

The EM and PG tabs on Opportunity were created directly in Desk on the reference site, so
they exist as Custom Fields but carry no issuing bank and no percentage of contract value.
Both are needed for the bank-guarantee register the executive dashboard shows:

    Bank              which bank issued the instrument — the first thing a director asks
    % of Contract     the guarantee as a share of the contract it secures

They are measured **for the performance guarantee only**. An earnest-money deposit has no
issuing instrument and no percentage, so no EM counterpart is created: a blank column is
honest, a fabricated one is not.

Idempotent like the rest of ``flowire.setup``: runs from ``after_install`` and
``after_migrate``, adopts an existing field instead of duplicating it, and never touches a
column it did not create.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_field

MODULE = "Flowire"
DT = "Opportunity"

GUARANTEE_FIELDS = (
	{
		"fieldname": "custom_pg_bank",
		"label": "Issuing Bank",
		"fieldtype": "Data",
		# After the PG amount, so the register reads in the order the form does.
		"insert_after": "custom_pg_amount",
		"description": "Bank that issued the performance guarantee.",
	},
	{
		"fieldname": "custom_pg_percentage",
		"label": "% of Contract",
		"fieldtype": "Percent",
		"insert_after": "custom_pg_bank",
		"description": "Guarantee amount as a percentage of contract value.",
	},
)


def sync() -> int:
	"""Create/adopt the guarantee fields. Returns how many were created."""
	if not frappe.db.exists("DocType", DT):
		return 0

	created = 0
	for spec in GUARANTEE_FIELDS:
		created += _ensure(spec)

	if created:
		frappe.db.commit()
		frappe.clear_cache(doctype=DT)
		frappe.logger().info(f"[flowire] guarantee_fields.sync created {created} field(s)")
	return created


def _ensure(spec: dict) -> int:
	fieldname = spec["fieldname"]
	existing = frappe.db.get_value("Custom Field", {"dt": DT, "fieldname": fieldname}, "name")
	if existing:
		# Adopt, never duplicate: a field created in Desk must stay exactly as it is.
		if not frappe.db.get_value("Custom Field", existing, "module"):
			frappe.db.set_value("Custom Field", existing, "module", MODULE, update_modified=False)
		return 0

	create_custom_field(
		DT,
		{
			"fieldname": fieldname,
			"label": spec["label"],
			"fieldtype": spec["fieldtype"],
			"insert_after": spec["insert_after"],
			"description": spec.get("description"),
			"module": MODULE,
			"permlevel": 0,
			"read_only": 0,
		},
		is_system_generated=False,
	)
	return 1
