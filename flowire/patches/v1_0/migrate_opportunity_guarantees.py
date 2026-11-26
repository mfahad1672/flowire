# Copyright (c) 2026, Flowire and contributors
# For license information, please see license.txt

"""Turn the opportunity's flat EM/PG fields into guarantee documents.

Before the ``Guarantee`` doctype existed, both guarantees lived as columns on Opportunity —
the current ``custom_bid_security`` / ``custom_pg_*`` set and, on older records, the single
``custom_em_pg_*`` block discriminated by ``custom_em_pg_type``. This patch creates one
document per guarantee and then lets ``sync_opportunity_mirrors`` rewrite the opportunity
fields from the documents, so the mirrors and the record agree from the first day.

Notes on what is deliberately *not* done:

* Nothing is submitted. Historical rows stay drafts with the status they were recorded with,
  because submitting would mean inventing a submission date and an approval nobody gave.
* The opportunity fields are not cleared. They become read-only mirrors written by
  ``flowire.crm.guarantees``; keeping them readable means no report or filter breaks
  mid-migration.
* An opportunity whose party is not a Customer (a Lead or Prospect opportunity with a
  guarantee amount) cannot own a customer guarantee and is logged instead of guessed.
"""

import frappe
from frappe.utils import flt

from flowire.crm.guarantees import sync_opportunity_mirrors
from flowire.flowire.doctype.guarantee.guarantee import EM_TYPE, PG_TYPE


def execute():
	if not frappe.db.exists("DocType", "Guarantee"):
		return
	if not frappe.db.has_column("Opportunity", "custom_pg_amount"):
		return

	fields = [
		"name",
		"party_name",
		"opportunity_from",
		"company",
		"currency",
		"custom_po_no",
		# current EM
		"custom_bid_security",
		"custom_status_pendingreleased",
		"custom_em_submission_date",
		"custom_valid_till",
		"custom_release_date",
		"custom_submitted_by_entity",
		"custom_submitted_by__person",
		"custom_account_manager",
		"custom_bidder_name",
		# current PG
		"custom_pg_amount",
		"custom_pg_percentage",
		"custom_pg_status",
		"custom_pg_submission_date",
		"custom_pg_validity",
		"custom_pg_release_date",
		"custom_pg_bank",
		"custom_pg_po_no",
		"custom_pg_remarks",
		"custom_pg_submitted_by_entity_",
		"custom_pg_submitted_by__person",
		"custom_pg_account_manager_",
		"custom_pg_bidder_name",
		# legacy single-guarantee block
		"custom_em_pg_type",
		"custom_em_pg_amount",
		"custom_em_pg_status",
		"custom_em_pg_bank",
		"custom_em_pg_submission_date",
		"custom_em_pg_valid_till",
		"custom_em_pg_submitted_by_entity",
		"custom_em_pg_submitted_by_person",
		"custom_em_pg_account_manager",
	]

	existing_fields = [field for field in fields if frappe.db.has_column("Opportunity", field)]
	opportunities = frappe.get_all(
		"Opportunity", fields=existing_fields, limit_page_length=0, order_by="name asc"
	)

	for opportunity in opportunities:
		if not _has_guarantee_data(opportunity):
			continue
		if opportunity.get("opportunity_from") not in (None, "", "Customer") or not opportunity.get("party_name"):
			# Without a customer there is nothing the guarantee can belong to; report it instead
			# of creating a document with a guessed party.
			frappe.log_error(
				title="Flowire: guarantee migration skipped — no customer",
				message=f"{opportunity.name} (from {opportunity.get('opportunity_from')})",
			)
			continue

		_migrate_current_pg(opportunity)
		_migrate_current_em(opportunity)
		_migrate_legacy(opportunity)
		sync_opportunity_mirrors(opportunity.name)

	frappe.db.commit()


def _has_guarantee_data(opportunity) -> bool:
	return any(
		flt(opportunity.get(field))
		for field in ("custom_pg_amount", "custom_bid_security", "custom_em_pg_amount")
	)


def _already_migrated(opportunity: str, guarantee_type: str) -> bool:
	return bool(
		frappe.db.exists(
			"Guarantee",
			{"opportunity": opportunity, "guarantee_type": guarantee_type, "docstatus": ("<", 2)},
		)
	)


def _migrate_current_pg(opportunity) -> None:
	amount = flt(opportunity.get("custom_pg_amount"))
	status = opportunity.get("custom_pg_status")
	if amount <= 0 or status in (None, "", "Not Required"):
		return
	if _already_migrated(opportunity.name, PG_TYPE):
		return

	_create(
		opportunity,
		PG_TYPE,
		{
			"amount": amount,
			"percent_of_contract": flt(opportunity.get("custom_pg_percentage")),
			"status": status,
			"bank": opportunity.get("custom_pg_bank"),
			"po_no": opportunity.get("custom_pg_po_no") or opportunity.get("custom_po_no"),
			"submission_date": opportunity.get("custom_pg_submission_date"),
			"valid_till": opportunity.get("custom_pg_validity"),
			"release_date": opportunity.get("custom_pg_release_date"),
			"submitted_by_entity": opportunity.get("custom_pg_submitted_by_entity_"),
			"submitted_by_person": opportunity.get("custom_pg_submitted_by__person"),
			"account_manager": opportunity.get("custom_pg_account_manager_"),
			"remarks": opportunity.get("custom_pg_remarks"),
		},
	)


def _migrate_current_em(opportunity) -> None:
	amount = flt(opportunity.get("custom_bid_security"))
	status = opportunity.get("custom_status_pendingreleased")
	if amount <= 0 or not status:
		return
	if _already_migrated(opportunity.name, EM_TYPE):
		return

	_create(
		opportunity,
		EM_TYPE,
		{
			"amount": amount,
			"status": status,
			"po_no": opportunity.get("custom_po_no"),
			"submission_date": opportunity.get("custom_em_submission_date"),
			"valid_till": opportunity.get("custom_valid_till"),
			"release_date": opportunity.get("custom_release_date"),
			"submitted_by_entity": opportunity.get("custom_submitted_by_entity"),
			"submitted_by_person": opportunity.get("custom_submitted_by__person"),
			"account_manager": opportunity.get("custom_account_manager"),
		},
	)


def _migrate_legacy(opportunity) -> None:
	amount = flt(opportunity.get("custom_em_pg_amount"))
	if amount <= 0:
		return

	# `custom_em_pg_type` says which of the two the old single block held.
	guarantee_type = PG_TYPE if opportunity.get("custom_em_pg_type") == "Performance Guarantee" else EM_TYPE
	if _already_migrated(opportunity.name, guarantee_type):
		return

	_create(
		opportunity,
		guarantee_type,
		{
			"amount": amount,
			"status": opportunity.get("custom_em_pg_status"),
			"bank": opportunity.get("custom_em_pg_bank"),
			"po_no": opportunity.get("custom_po_no"),
			"submission_date": opportunity.get("custom_em_pg_submission_date"),
			"valid_till": opportunity.get("custom_em_pg_valid_till"),
			"submitted_by_entity": opportunity.get("custom_em_pg_submitted_by_entity"),
			"submitted_by_person": opportunity.get("custom_em_pg_submitted_by_person"),
			"account_manager": opportunity.get("custom_em_pg_account_manager"),
		},
		legacy=True,
	)


def _create(opportunity, guarantee_type: str, values: dict, legacy: bool = False) -> None:
	"""Insert the document as a draft carrying the status it was recorded with.

	Validation is skipped on purpose: historical rows may hold percentages above today's
	limit and dates nobody would accept on a new instrument. Those are reported by the
	report, not rejected here — refusing them would lose the only record of the money.
	"""
	guarantee = frappe.new_doc("Guarantee")
	guarantee.update(
		{
			"naming_series": "GUAR-.YYYY.-",
			"guarantee_type": guarantee_type,
			"customer": opportunity.get("party_name"),
			"company": opportunity.get("company"),
			"currency": opportunity.get("currency"),
			"opportunity": opportunity.name,
			"amount": values.get("amount"),
			"percent_of_contract": values.get("percent_of_contract") or 0,
			"bank": _clean(values.get("bank")),
			"po_no": _clean(values.get("po_no")),
			"submission_date": _clean(values.get("submission_date")),
			"valid_till": _clean(values.get("valid_till")),
			"submitted_by_entity": _clean(values.get("submitted_by_entity")),
			"submitted_by_person": _clean(values.get("submitted_by_person")),
			"account_manager": _clean(values.get("account_manager")),
			"remarks": _clean(values.get("remarks"))
			or ("Migrated from the opportunity's legacy guarantee fields." if legacy else None),
		}
	)
	guarantee.flags.ignore_validate = True
	guarantee.insert(ignore_permissions=True)

	# The docstatus stays draft (nothing was approved here), but the status the team last
	# recorded is preserved so reports read the same figures they read yesterday.
	status = _status(values.get("status"))
	if status:
		frappe.db.set_value(
			"Guarantee",
			guarantee.name,
			{"status": status, "release_date": _clean(values.get("release_date"))},
			update_modified=False,
		)


def _status(value) -> str | None:
	return value if value in ("Pending", "Submitted", "Released", "Expired") else None


def _clean(value):
	return value or None
