"""Stop requiring Final Quotation on the Contract / PO Awarded gate.

The CRM stopped quoting through ERPNext, so the opportunity's
``custom_final_quotation`` is neither asked for in the CRM form nor part of
``GATE_REQUIREMENTS`` any more. ``_ensure_gate_fields`` only ever creates fields,
so a site that already has the row would keep ``reqd = 1`` and reject the save at
the gate with or without the UI control.

Deliberately ``reqd = 0`` + ``hidden = 1``, never a delete: ``Custom Field``
deletion drops the column and with it any value already recorded on existing
opportunities. Unticking "hidden" in Desk is the rollback path, and the stored
values stay queryable for reporting either way.

Runs in ``[post_model_sync]`` so the field definition exists whether it came from
``_ensure_gate_fields`` in this same migrate or from an earlier one.
"""

import frappe


def execute():
	if not frappe.db.exists("DocType", "Custom Field"):
		return

	name = frappe.db.get_value(
		"Custom Field", {"dt": "Opportunity", "fieldname": "custom_final_quotation"}
	)
	if not name:
		# A site that never ran the gate-field setup has nothing to demote.
		return

	current = (
		frappe.db.get_value("Custom Field", name, ["reqd", "hidden"], as_dict=True) or {}
	)
	if not current.get("reqd") and current.get("hidden"):
		return

	# set_value, not a doc save: CustomField.validate rejects nothing here, but a
	# full save would also re-run insert_after resolution against a neighbouring
	# field this release is changing.
	frappe.db.set_value(
		"Custom Field",
		name,
		{"reqd": 0, "hidden": 1},
		update_modified=False,
	)
	frappe.clear_cache(doctype="Opportunity")
	frappe.logger().info("[flowire] demoted Opportunity.custom_final_quotation (reqd=0, hidden=1)")
