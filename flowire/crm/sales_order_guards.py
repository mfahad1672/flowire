"""Sales Order guards from the CRM Stage Rules workbook (rules 5-6).

Two checks on an order that names an Opportunity:

* the opportunity must be **Won** — the order is the contract, and a contract cannot come
  from a deal that was not awarded;
* the orders raised against one opportunity may not exceed its PO value, either as a
  single order or as several added together.

The link itself is left optional: ERPNext creates Sales Orders that never came from the
CRM (service renewals, direct orders), and forcing a link on those would break them. The
guard applies whenever an opportunity *is* named.
"""

import frappe
from frappe.utils import flt

WON = "Won"
TOLERANCE = 0.005

# ERPNext's Sales Order carries no opportunity link of its own; this app adds
# `custom_opportunity` for orders raised straight off a won deal. Kept as a tuple so a site
# that also has a stock `opportunity` column still resolves without a code change.
LINK_FIELDS = ("custom_opportunity", "opportunity")


def _link_field() -> str | None:
	for fieldname in LINK_FIELDS:
		if frappe.db.has_column("Sales Order", fieldname):
			return fieldname
	return None


def validate_sales_order_guards(doc, method=None):
	fieldname = _link_field()
	if not fieldname:
		return
	opportunity = doc.get(fieldname)
	if not opportunity or not frappe.db.exists("Opportunity", opportunity):
		return

	_check_won(doc, opportunity, fieldname)
	_check_value(doc, opportunity, fieldname)


def _check_won(doc, opportunity: str, fieldname: str):
	"""Only on a new link: a legacy order may point at a deal that has since moved."""
	if not frappe.db.has_column("Opportunity", "custom_opportunity_status"):
		return
	if not doc.is_new():
		saved = frappe.db.get_value("Sales Order", doc.name, fieldname)
		if saved == opportunity:
			return

	status = frappe.db.get_value("Opportunity", opportunity, "custom_opportunity_status")
	if status != WON:
		frappe.throw(
			f"A Sales Order needs a Won opportunity. '{opportunity}' is "
			f"{status or 'not Won'}.",
			frappe.ValidationError,
		)


def _check_value(doc, opportunity: str, fieldname: str):
	"""One active order per opportunity, or several whose total stays within the PO."""
	if not frappe.db.has_column("Opportunity", "custom_po_value"):
		return
	po_value = flt(frappe.db.get_value("Opportunity", opportunity, "custom_po_value"))
	if po_value <= 0:
		return

	others = frappe.get_all(
		"Sales Order",
		filters={
			fieldname: opportunity,
			"docstatus": ["<", 2],
			"name": ["!=", doc.name],
		},
		fields=["name", "grand_total"],
		limit_page_length=0,
	)
	if not others:
		return

	total = flt(doc.get("grand_total")) + sum(flt(row.grand_total) for row in others)
	if total > po_value + TOLERANCE:
		frappe.throw(
			f"Sales Orders for {opportunity} total {total:,.2f}, above its PO value of "
			f"{po_value:,.2f}. Cancel an order or raise the PO value first.",
			frappe.ValidationError,
		)
