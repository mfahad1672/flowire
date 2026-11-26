# Copyright (c) 2026, Flowire and contributors
# For license information, please see license.txt

"""Guarantee plumbing between Opportunity, Sales Order and Project.

The guarantee documents are the record; the Opportunity's ``custom_bid_security`` /
``custom_pg_*`` fields are mirrors of them. Everything that changes a guarantee goes
through this module so the mirror is never written by hand:

* ``upsert_pg_from_sales_order`` — a submitted order is the PO contract, so its Grand Total
  is what the agreed percentage applies to. Called from ``Sales Order.on_submit``.
* ``cancel_pg_from_sales_order`` — a cancelled order must not leave exposure behind.
* ``sync_opportunity_mirrors`` — recomputes the opportunity's EM/PG totals and statuses from
  the documents, so lists, filters and reports keep reading the fields they always did.

Matching an order to its opportunity prefers the explicit ``custom_opportunity`` link and
falls back to the customer PO number, which is how orders raised before the link existed can
still be attributed.
"""

import frappe
from frappe import _
from frappe.utils import flt

from flowire.flowire.doctype.guarantee.guarantee import (
	EM_TYPE,
	PG_MAX_PERCENT,
	PG_TYPE,
	STATUS_PENDING,
	STATUS_RELEASED,
	STATUS_SUBMITTED,
)

EM_RELEASED = "Released"
EM_PENDING = "Pending"
PG_NOT_REQUIRED = "Not Required"


def contract_sales_order(opportunity: str, company: str | None = None) -> str | None:
	"""The submitted Sales Order that is this opportunity's PO contract, if any."""
	filters: dict = {"custom_opportunity": opportunity, "docstatus": 1}
	if company:
		filters["company"] = company
	order = frappe.db.get_value("Sales Order", filters, "name")
	if order:
		return order

	# Fallback for orders raised before the link field existed: the customer's PO number.
	if not frappe.db.has_column("Opportunity", "custom_po_no"):
		return None
	po_no = frappe.db.get_value("Opportunity", opportunity, "custom_po_no")
	if not po_no:
		return None

	filters = {"po_no": po_no, "docstatus": 1}
	if company:
		filters["company"] = company
	return frappe.db.get_value("Sales Order", filters, "name", order_by="transaction_date desc")


def opportunity_for_sales_order(doc) -> str | None:
	"""The opportunity a sales order belongs to: the explicit link first, the PO number next."""
	linked = doc.get("custom_opportunity")
	if linked and frappe.db.exists("Opportunity", linked):
		return linked

	if not doc.get("po_no") or not frappe.db.has_column("Opportunity", "custom_po_no"):
		return None
	filters = {"custom_po_no": doc.po_no}
	if doc.get("company"):
		filters["company"] = doc.company
	return frappe.db.get_value("Opportunity", filters, "name") or frappe.db.get_value(
		"Opportunity", {"custom_po_no": doc.po_no}, "name"
	)


def pg_percent_for(opportunity: str) -> float:
	"""The guarantee share the sales person recorded on the opportunity."""
	if not frappe.db.has_column("Opportunity", "custom_pg_percentage"):
		return 0.0
	return flt(frappe.db.get_value("Opportunity", opportunity, "custom_pg_percentage"))


def upsert_pg_from_sales_order(doc, method=None) -> str | None:
	"""``Sales Order.on_submit`` — turn the order's value into the performance guarantee.

	The percentage is the sales decision; the order is the value. Neither is retyped here: a
	guarantee of 10% on a 4,200,000 order is 420,000, and the document says which order it
	came from. Without an agreed percentage there is nothing to guarantee and no document is
	created.
	"""
	if not frappe.db.exists("DocType", "Guarantee"):
		return None

	opportunity = opportunity_for_sales_order(doc)
	if not opportunity:
		return None

	percent = pg_percent_for(opportunity)
	if percent <= 0:
		return None
	if percent > PG_MAX_PERCENT:
		frappe.throw(
			_(
				"The performance guarantee on {0} is {1}%, above the {2}% limit. "
				"Correct the percentage before submitting this order."
			).format(opportunity, percent, PG_MAX_PERCENT),
			frappe.ValidationError,
		)

	amount = flt(doc.grand_total) * percent / 100.0
	existing = frappe.db.get_value(
		"Guarantee",
		{"sales_order": doc.name, "guarantee_type": PG_TYPE, "docstatus": ("<", 2)},
		"name",
	)

	if existing:
		guarantee = frappe.get_doc("Guarantee", existing)
		# A submitted guarantee is locked on purpose; only its draft keeps following the order.
		if guarantee.docstatus == 0:
			guarantee.percent_of_contract = percent
			guarantee.amount = amount
			guarantee.save(ignore_permissions=True)
		return existing

	guarantee = frappe.new_doc("Guarantee")
	guarantee.update(
		{
			"naming_series": "GUAR-.YYYY.-",
			"guarantee_type": PG_TYPE,
			"customer": doc.customer,
			"company": doc.company,
			"currency": doc.currency,
			"opportunity": opportunity,
			"sales_order": doc.name,
			"project": doc.get("project")
			or frappe.db.get_value("Project", {"custom_opportunity": opportunity}, "name"),
			"po_no": doc.get("po_no"),
			"percent_of_contract": percent,
			"amount": amount,
			"status": STATUS_PENDING,
		}
	)
	guarantee.insert(ignore_permissions=True)
	sync_opportunity_mirrors(opportunity)
	return guarantee.name


def cancel_pg_from_sales_order(doc, method=None) -> None:
	"""``Sales Order.on_cancel`` — a cancelled contract must not keep its exposure on the books."""
	if not frappe.db.exists("DocType", "Guarantee"):
		return

	rows = frappe.get_all(
		"Guarantee",
		filters={"sales_order": doc.name, "guarantee_type": PG_TYPE, "docstatus": ("<", 2)},
		fields=["name", "docstatus", "opportunity"],
		limit_page_length=0,
	)
	for row in rows:
		try:
			guarantee = frappe.get_doc("Guarantee", row.name)
			if guarantee.docstatus == 1:
				guarantee.cancel()
			else:
				guarantee.delete()
		except Exception:
			# Cancelling an order must not fail because a guarantee was already released or
			# locked; the mismatch is worth an error log, not a blocked transaction.
			frappe.log_error(
				title="Flowire: cancel guarantee for cancelled sales order",
				message=f"{doc.name} / {row.name}\n{frappe.get_traceback()}",
			)

	sync_opportunity_mirrors(opportunity_for_sales_order(doc))


def apply_confirmed_guarantees(opportunity: str, values: dict) -> None:
	"""Write the figures confirmed in the project dialog onto the guarantee documents.

	The dialog exists so a person checks the guarantee against the paper PO. Those confirmed
	numbers belong on the document — the opportunity's fields are only its mirror — so a
	draft guarantee follows the confirmation, and a submitted one stays locked (changing it
	needs an approved amendment, which is the point of submitting).

	Keys are the Opportunity field names the dialog already sends, which keeps the projects
	app unchanged.
	"""
	if not isinstance(values, dict) or not values:
		return
	if not frappe.db.exists("DocType", "Guarantee"):
		return

	existing = frappe.get_all(
		"Guarantee",
		filters={"opportunity": opportunity, "docstatus": 0},
		fields=["name", "guarantee_type"],
		limit_page_length=0,
	)

	for row in existing:
		guarantee = frappe.get_doc("Guarantee", row.name)
		if row.guarantee_type == PG_TYPE:
			_pg_fields(guarantee, values)
		else:
			_em_fields(guarantee, values)
		if guarantee.has_value_changed("amount") or guarantee.is_dirty():
			guarantee.flags.ignore_permissions = True
			guarantee.save()

	sync_opportunity_mirrors(opportunity)


def _pg_fields(guarantee, values: dict) -> None:
	mapping = {
		"custom_pg_amount": "amount",
		"custom_pg_percentage": "percent_of_contract",
		"custom_pg_bank": "bank",
		"custom_pg_submission_date": "submission_date",
		"custom_pg_validity": "valid_till",
		"custom_pg_release_date": "release_date",
		"custom_pg_po_no": "po_no",
		"custom_pg_remarks": "remarks",
	}
	_apply_mapping(guarantee, values, mapping)


def _em_fields(guarantee, values: dict) -> None:
	mapping = {
		"custom_bid_security": "amount",
		"custom_em_pg_bank": "bank",
		"custom_em_pg_submission_date": "submission_date",
		"custom_em_pg_valid_till": "valid_till",
	}
	_apply_mapping(guarantee, values, mapping)


def _apply_mapping(guarantee, values: dict, mapping: dict) -> None:
	for source, target in mapping.items():
		if source not in values:
			continue
		value = values[source]
		if value in ("", None):
			value = None
		guarantee.set(target, value)


def sync_opportunity_mirrors(opportunity: str | None) -> None:
	"""Recompute the opportunity's EM/PG fields from its guarantee documents.

	Written with ``db.set_value`` on purpose: this is derived data, and going through
	``doc.save()`` would re-run the opportunity's own validation for a change the user did
	not make.
	"""
	if not opportunity or not frappe.db.exists("Opportunity", opportunity):
		return

	rows = frappe.get_all(
		"Guarantee",
		filters={"opportunity": opportunity, "docstatus": ("<", 2)},
		fields=["guarantee_type", "amount", "status", "percent_of_contract"],
		limit_page_length=0,
	)
	em_rows = [row for row in rows if row.guarantee_type == EM_TYPE]
	pg_rows = [row for row in rows if row.guarantee_type == PG_TYPE]

	values = {
		# Amounts are written as 0 rather than None: the mirror columns are NOT NULL, and a
		# guarantee that does not exist is worth zero, not "unknown".
		"custom_bid_security": sum(flt(row.amount) for row in em_rows),
		"custom_status_pendingreleased": _em_status(em_rows),
		"custom_pg_amount": sum(flt(row.amount) for row in pg_rows),
		"custom_pg_percentage": max((flt(row.percent_of_contract) for row in pg_rows), default=0),
		"custom_pg_status": _pg_status(pg_rows),
	}
	# A site may not carry every mirror column, and a status the site has no room for is not
	# worth failing a save over.
	values = {
		field: value
		for field, value in values.items()
		if value is not None and frappe.db.has_column("Opportunity", field)
	}
	if values:
		frappe.db.set_value("Opportunity", opportunity, values, update_modified=False)


def _em_status(rows) -> str:
	"""``custom_status_pendingreleased`` only knows Pending and Released."""
	if not rows:
		return ""
	if all(row.status == STATUS_RELEASED for row in rows):
		return EM_RELEASED
	return EM_PENDING


def _pg_status(rows) -> str:
	"""``custom_pg_status`` reads Not Required → Pending → Submitted → Released."""
	if not rows:
		return PG_NOT_REQUIRED
	statuses = {row.status for row in rows}
	if STATUS_PENDING in statuses:
		return STATUS_PENDING
	if STATUS_SUBMITTED in statuses:
		return STATUS_SUBMITTED
	if statuses == {STATUS_RELEASED}:
		return STATUS_RELEASED
	return STATUS_PENDING
