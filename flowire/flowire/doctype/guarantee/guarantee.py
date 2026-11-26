# Copyright (c) 2026, Flowire and contributors
# For license information, please see license.txt

"""Earnest money and performance guarantees, as documents.

The same money used to live as flat custom fields on Opportunity: no docstatus, no
attachment, no way to hold two instruments for one contract, and nothing that recorded who
approved a value. This doctype is the document the opportunity, the sales order and the
project all point at.

Two rules make it safe to hold money:

* **Submit is the approval.** A draft is the sales person's working copy; submitting it
  locks `amount` (Frappe blocks edits on submitted documents) and requires the submission
  date and validity. Changing a submitted value therefore has to go through cancel and
  amend, which keeps the original — and the reason — on the record.
* **The percentage is policy, not a preference.** A performance guarantee above a fifth of
  the contract is refused here, not just in the form.

The Opportunity's EM/PG fields stay as read-only mirrors, written by
``flowire.crm.guarantees.sync_opportunity_mirrors`` so the existing lists, filters and
reports keep reading the same fields they always did.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, today

PG_TYPE = "Performance Guarantee"
EM_TYPE = "Earnest Money"

STATUS_PENDING = "Pending"
STATUS_SUBMITTED = "Submitted"
STATUS_RELEASED = "Released"
STATUS_EXPIRED = "Expired"

# Policy ceiling for the guarantee share of a contract. Kept next to the doctype so the
# server rule and the form's rule cannot drift apart.
PG_MAX_PERCENT = 20


class Guarantee(Document):
	def validate(self):
		self.pull_from_party()
		self.validate_percent()
		self.validate_amount()
		# Migrated records arrive with the status they were recorded with; only a fresh
		# document derives its own, and a submission always overrides it.
		if self.is_new() or not self.status:
			self.set_status()

	def before_submit(self):
		# A guarantee without the two dates is not an instrument yet: one records when the
		# money was lodged, the other when the counterparty may call it.
		missing = [field for field in ("submission_date", "valid_till") if not self.get(field)]
		if missing:
			frappe.throw(
				_("Set the submission date and the validity before submitting: {0}.").format(
					", ".join(frappe.unscrub(field) for field in missing)
				),
				frappe.ValidationError,
			)
		self.status = STATUS_SUBMITTED

	def on_submit(self):
		self.sync_mirrors()

	def on_update_after_submit(self):
		# `release_date` is the one dated field that moves after submission; the status follows
		# it rather than being typed.
		self.set_status()
		self.sync_mirrors()

	def before_cancel(self):
		self.status = STATUS_PENDING

	def on_cancel(self):
		self.sync_mirrors()

	def on_trash(self):
		if self.docstatus == 2:
			self.sync_mirrors()

	def pull_from_party(self):
		"""Fill the party fields from the opportunity so they can never disagree with it.

		The guarantee belongs to a customer through the opportunity; retyping the customer
		would let a document sit under one customer while its opportunity belongs to another.
		"""
		if not self.opportunity:
			return

		party = frappe.db.get_value(
			"Opportunity", self.opportunity, ["party_name", "opportunity_from", "company", "currency"], as_dict=True
		)
		if not party:
			return

		if party.opportunity_from == "Customer" and party.party_name:
			self.customer = party.party_name
		if party.company:
			self.company = party.company
		if party.currency:
			self.currency = party.currency

		if not self.sales_order:
			self.sales_order = frappe.db.get_value(
				"Sales Order", {"custom_opportunity": self.opportunity, "docstatus": 1}, "name"
			)
		if not self.project:
			self.project = frappe.db.get_value("Project", {"custom_opportunity": self.opportunity}, "name")

	def validate_percent(self):
		percent = flt(self.percent_of_contract)
		if percent < 0:
			frappe.throw(_("The guarantee percentage cannot be negative."), frappe.ValidationError)
		if percent > PG_MAX_PERCENT:
			frappe.throw(
				_("A guarantee cannot exceed {0}% of the order value; this one is {1}%.").format(
					PG_MAX_PERCENT, percent
				),
				frappe.ValidationError,
			)

	def validate_amount(self):
		if flt(self.amount) <= 0:
			frappe.throw(_("An amount is required: a guarantee holds money."), frappe.ValidationError)

	def set_status(self):
		if self.docstatus == 0:
			self.status = STATUS_PENDING
			return
		if self.docstatus == 1:
			self.status = STATUS_RELEASED if self.release_date else STATUS_SUBMITTED
			return
		# Cancelled: keep whatever it was, the docstatus already says it is void.
		self.status = self.status or STATUS_PENDING

	def sync_mirrors(self):
		from flowire.crm.guarantees import sync_opportunity_mirrors

		sync_opportunity_mirrors(self.opportunity)


@frappe.whitelist()
def mark_released(name: str, release_date: str | None = None) -> str:
	"""Record that the money came back, without asking the user to edit a submitted doc.

	Only a submitted guarantee can be released, and the caller still needs the permission
	that submitting it required.
	"""
	doc = frappe.get_doc("Guarantee", name)
	if doc.docstatus != 1:
		frappe.throw(_("Only a submitted guarantee can be released."), frappe.ValidationError)
	if not frappe.has_permission("Guarantee", "submit", doc):
		frappe.throw(_("You are not allowed to release a guarantee."), frappe.PermissionError)

	doc.release_date = release_date or today()
	doc.save(ignore_permissions=True)
	return doc.status


@frappe.whitelist()
def mark_released(name: str, release_date: str | None = None) -> str:
	"""Record that the money came back, without asking the user to edit a submitted doc.

	Only a submitted guarantee can be released, and the caller still needs write access to
	the document's submit-level permission.
	"""
	doc = frappe.get_doc("Guarantee", name)
	if doc.docstatus != 1:
		frappe.throw(_("Only a submitted guarantee can be released."), frappe.ValidationError)
	if not frappe.has_permission("Guarantee", "submit", doc):
		frappe.throw(_("You are not allowed to release a guarantee."), frappe.PermissionError)

	doc.release_date = release_date or frappe.utils.today()
	doc.save(ignore_permissions=True)
	return doc.status
