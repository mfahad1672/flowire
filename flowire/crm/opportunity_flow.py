"""Opportunity stage gate and project creation from a received PO.

Two rules:

* **The awarded stage needs a saved deal.** ``sales_stage`` may not be set to the
  contract-awarded stage while the opportunity is being created, so a deal cannot be
  born won. Which stage that is comes from the CRM Status master (the stage whose
  default status has type ``Awarded``), so renaming it never breaks this file.
* **A linked opportunity is pinned.** While a project exists for the opportunity, its
  stage stays on the awarded stage — otherwise the project would outlive the reason it
  exists.

The status is no longer checked here: under the CRM Status model the stage *decides*
the status, so the awarded stage sets ``Won`` on the same save (`pipeline_rules`).
Sites that have not run `setup.pipeline.sync` keep the old "must already be Won"
precondition.

The project itself is created deliberately: whoever holds Project create permission picks
the opportunity from the "ready for project creation" list and confirms the guarantee
details there. Nothing else creates a project as a side effect.
"""

import frappe
from frappe.utils import flt

from flowire.crm.guarantees import apply_confirmed_guarantees, contract_sales_order
from flowire.crm.pipeline_rules import (
	awarded_stage,
	is_awarded_stage,
	pipeline_is_configured,
)

# Kept only for the pre-migration fallback inside `pipeline_rules.awarded_stage()`.
PO_RECEIVED_STAGE = "PO Received"
WON_STATUS = "Won"

# Values the create dialog may write back onto the opportunity. Both guarantee blocks,
# because they sit on the same tab and are read together.
GUARANTEE_FIELDS = (
	# Performance guarantee
	"custom_pg_status",
	"custom_pg_percentage",
	"custom_pg_amount",
	"custom_pg_bank",
	"custom_pg_bidder_name",
	"custom_pg_submission_date",
	"custom_pg_validity",
	"custom_pg_release_date",
	"custom_pg_po_no",
	"custom_pg_remarks",
	# Bid security / EMD
	"custom_bid_security",
	"custom_em_pg_status",
	"custom_em_pg_amount",
	"custom_em_pg_bank",
	"custom_em_pg_submission_date",
	"custom_em_pg_valid_till",
)

READY_FIELDS = (
	"name",
	"party_name",
	"customer_name",
	"custom_project_name",
	"opportunity_amount",
	"currency",
	"company",
	"opportunity_from",
	"custom_po_no",
	"custom_submission_date",
	"expected_closing",
	"custom_opportunity_status",
	"sales_stage",
	*GUARANTEE_FIELDS,
)


def _linked_project(opportunity: str) -> str | None:
	return frappe.db.get_value("Project", {"custom_opportunity": opportunity}, "name")


def validate_opportunity_stage(doc, method=None):
	"""``Opportunity.validate`` — the Won gate, and the lock once a project exists.

	Under the CRM Status model the status follows the stage, so "Won" is no longer a
	separate thing a person can claim: choosing the awarded stage *is* the declaration,
	and `pipeline_rules` sets the status to Won in the same save. Two guarantees remain,
	and both still hold:

	* a brand-new opportunity cannot be created straight at the awarded stage, and
	* once a project exists, the stage stays there.
	"""
	stage = doc.get("sales_stage")
	awarded = awarded_stage()

	if not doc.is_new():
		saved_stage = frappe.db.get_value("Opportunity", doc.name, "sales_stage")
		if saved_stage == awarded and not is_awarded_stage(stage) and _linked_project(doc.name):
			frappe.throw(
				"A project already exists for this opportunity; its stage must stay "
				f"{awarded}.",
				frappe.ValidationError,
			)

	if not is_awarded_stage(stage):
		return

	if doc.is_new():
		frappe.throw(
			f"{awarded} cannot be set while creating an opportunity. "
			"Save it first, then move it forward.",
			frappe.ValidationError,
		)

	# Pre-migration sites have no stage→status rule, so the old Won precondition is the
	# only thing stopping a deal jumping straight to the awarded stage.
	if not pipeline_is_configured():
		saved_status = frappe.db.get_value("Opportunity", doc.name, "custom_opportunity_status")
		if saved_status != WON_STATUS and doc.get("custom_opportunity_status") != WON_STATUS:
			frappe.throw(
				f"{awarded} can only be set when the opportunity is {WON_STATUS}. "
				f"Set the status to {WON_STATUS} and save first.",
				frappe.ValidationError,
			)


@frappe.whitelist()
def get_ready_for_project(company: str | None = None) -> dict:
	"""Opportunities at PO Received with no project yet — the PM's work queue.

	A Won deal at PO Received belongs here whether or not its order exists yet: that is how
	the person who raises the order finds the deal. Raising the project still needs a
	submitted Sales Order — the order *is* the PO contract, and the project's value and its
	guarantee are read from it — so `contract_sales_order` comes back empty until then and the
	caller offers "create the order" instead of "create the project".
	"""
	if not frappe.has_permission("Project", "create"):
		frappe.throw("You do not have permission to create projects.", frappe.PermissionError)

	filters = {"sales_stage": awarded_stage()}
	if company:
		filters["company"] = company

	rows = []
	for opportunity in frappe.get_list(
		"Opportunity",
		filters=filters,
		fields=READY_FIELDS,
		order_by="modified desc",
		limit_page_length=0,
	):
		if not opportunity.get("name") or _linked_project(opportunity["name"]):
			continue
		order = contract_sales_order(opportunity["name"], company)
		# The order is the contract: hand the caller its name and value so the UI never has to
		# guess which order the project will be built from.
		opportunity["contract_sales_order"] = order
		opportunity["contract_value"] = (
			flt(frappe.db.get_value("Sales Order", order, "grand_total")) if order else 0
		)
		rows.append(opportunity)

	return {
		"company": company,
		"currency": frappe.db.get_value("Company", company, "default_currency") if company else None,
		"rows": rows,
	}


@frappe.whitelist()
def create_project_from_po(opportunity: str, guarantees=None, project_inputs=None) -> dict:
	"""Create the project for a PO-received opportunity, saving the guarantee details.

	The guarantee values come from the dialog, so the PM confirms them against the PO
	rather than inheriting whatever the bid happened to carry. They are written back onto
	the opportunity first and only then is the project created, inside the same
	transaction: a rejected project leaves no half-saved guarantee.

	`project_inputs` carries the figures the PM or accountant typed in the dialog — the
	value, the two expected dates and a note. They replace the opportunity's estimate,
	which is only ever a guess until the PO arrives.
	"""
	if not frappe.db.exists("Opportunity", opportunity):
		frappe.throw(f"Opportunity {opportunity} does not exist.", frappe.DoesNotExistError)
	if not frappe.has_permission("Opportunity", "read", opportunity):
		frappe.throw("You do not have permission to view this opportunity.", frappe.PermissionError)
	if not frappe.has_permission("Project", "create"):
		frappe.throw("You do not have permission to create projects.", frappe.PermissionError)

	doc = frappe.get_doc("Opportunity", opportunity)
	if not is_awarded_stage(doc.get("sales_stage")):
		frappe.throw(
			f"A project can be created once the opportunity stage is {awarded_stage()}.",
			frappe.ValidationError,
		)

	# The PO contract is the order. Without one there is no contract value to carry into the
	# project and no guarantee to track, so the project is refused rather than opened empty.
	if not contract_sales_order(opportunity, doc.get("company")):
		frappe.throw(
			"Submit the Sales Order for this opportunity first: the PO contract is what the "
			"project's value and its guarantee are read from.",
			frappe.ValidationError,
		)

	existing = _linked_project(opportunity)
	if existing:
		return {"project": existing, "created": False}

	values = frappe.parse_json(guarantees) if isinstance(guarantees, str) else (guarantees or {})
	_apply_guarantees(doc, values)

	from flowire.flowire.project_costing import (
		get_or_create_project_from_opportunity,
		refresh_project_fields,
	)

	result = get_or_create_project_from_opportunity(opportunity, project_inputs)
	project = result["project"]

	_link_sales_order(project, opportunity)

	# The order is attached with db.set_value, which runs no doc events, so the stored cost
	# fields would sit at zero until something else touched the project. Fill them here,
	# while the contract is known — this is what records custom_contract_value.
	refresh_project_fields(project)

	# The dialog's confirmed figures belong on the documents; the opportunity's fields are
	# their mirror. Runs after the link so the guarantee can record its project too.
	apply_confirmed_guarantees(opportunity, values)

	frappe.db.commit()
	return {"project": project, "created": result.get("created", True)}


def _apply_guarantees(doc, values: dict) -> None:
	"""Write the confirmed guarantee numbers back onto the opportunity."""
	if not isinstance(values, dict) or not values:
		return

	changed = False
	for fieldname in GUARANTEE_FIELDS:
		if fieldname not in values:
			continue
		value = values[fieldname]
		if value in ("", None):
			value = None
		# `custom_em_pg_status` only allows Pending/Released; "no EMD" is an empty value.
		if fieldname == "custom_em_pg_status" and value == "Not Required":
			value = None
		if doc.get(fieldname) != value:
			doc.set(fieldname, value)
			changed = True

	if changed:
		doc.flags.ignore_validate_update_after_submit = True
		doc.save(ignore_permissions=True)


def _link_sales_order(project: str, opportunity: str) -> None:
	"""Point the opportunity's submitted order at the new project, both ways.

	The project's contract value is read from its sales order, so an order raised before
	the project existed has to be attached — otherwise the project opens with no contract
	value and expected profit reads as a full loss.

	Only an order that is genuinely this deal's may be attached: one that already belongs
	to another project is left alone, and an empty PO number never matches (it would find
	any submitted order without a PO and claim an unrelated contract).
	"""
	order = frappe.db.get_value(
		"Sales Order",
		{"custom_opportunity": opportunity, "docstatus": 1},
		"name",
	)
	if not order:
		po_no = frappe.db.get_value("Opportunity", opportunity, "custom_po_no")
		if po_no:
			order = frappe.db.get_value(
				"Sales Order",
				{"po_no": po_no, "docstatus": 1},
				"name",
				order_by="transaction_date desc",
			)
	if not order:
		return

	order_project = frappe.db.get_value("Sales Order", order, "project")
	if order_project and order_project != project:
		return

	if not frappe.db.get_value("Project", project, "sales_order"):
		frappe.db.set_value("Project", project, "sales_order", order, update_modified=False)

	if not order_project:
		frappe.db.set_value("Sales Order", order, "project", project, update_modified=False)
		frappe.db.sql(
			"""
			UPDATE `tabSales Order Item`
			SET project = %s
			WHERE parent = %s AND COALESCE(project, '') = ''
			""",
			(project, order),
		)
