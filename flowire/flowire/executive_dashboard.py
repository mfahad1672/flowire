"""Executive dashboard: one filtered read of the whole project portfolio.

Every figure is derived from submitted source documents at request time — nothing is stored,
so a filtered view can never drift from the documents behind it. The response is a single
dict for a single round trip: the dashboard renders eight sections, and issuing eight
requests would let them disagree mid-load.

Everything is computed **per project row** and then summed. That is the one rule that keeps
the KPI band, the strips, the active-vs-completed matrix and the projects table reconciling:
change a filter and every block moves together, because they all read the same rows.

Two profit bases are reported side by side because management uses both:

    gross profit     contract value (sales order, else customer PO) − total cost
    profit invoiced  invoiced gross − total cost

They answer different questions — "did we price this well?" and "what have we actually
booked?" — and collapsing them hides the gap that matters most early in a project, when
cost is real and nothing has been invoiced yet.

Read-only: nothing here writes to a standard doctype.
"""

import frappe
from frappe.utils import flt, getdate, today

from flowire.flowire.project_costing import (
	PROJECT_COSTING_ROLES,
	_bulk_contract_value,
	_bulk_expense_cost,
	_bulk_hours,
	_bulk_labor_cost,
	_bulk_progress,
	_bulk_purchase_cost,
	_executive_employee_utilization,
	_get_period,
	_grouped_totals,
	_require_hrms,
	_require_roles,
	_window_clause,
)

HORIZON_DAYS = 30

# A document with no header project falls back to the first line that names one, so money
# is never orphaned by a data-entry shortcut. Matches the rule the reports already use.
_LINE_PROJECT = """
	COALESCE(
		NULLIF({header}, ''),
		(
			SELECT item.project
			FROM `tab{child}` item
			WHERE item.parent = {alias}.name AND COALESCE(item.project, '') != ''
			LIMIT 1
		)
	)
"""


def _line_project(alias: str, header: str, child: str) -> str:
	return _LINE_PROJECT.format(header=f"{alias}.{header}", alias=alias, child=child)


# ─── Per-project document aggregates ─────────────────────────────────────────


def _withheld_expression(doctype: str, alias: str) -> str:
	"""The amount taken off the invoice that cash never covers, in company currency.

	The two sides keep it in different places, and only one of them has a column for it:

	* Purchase: ERPNext deducts the withholding from ``grand_total`` and stores the total in
	  ``taxes_and_charges_deducted``.
	* Sales: the customer's withholding is *inside* ``grand_total`` (``add_deduct_tax =
	  "Add"``), so it lives on the tax rows flagged ``is_tax_withholding_account`` and there is
	  no column to read. ``Sales Invoice`` has no ``taxes_and_charges_deducted`` at all, which
	  is why asking for one fails outright.
	"""
	if frappe.db.has_column(doctype, "taxes_and_charges_deducted"):
		return f"COALESCE({alias}.taxes_and_charges_deducted, 0)"

	prefix = "Sales" if doctype.startswith("Sales") else "Purchase"
	return f"""(
				SELECT COALESCE(SUM(tax.tax_amount_after_discount_amount), 0)
				FROM `tab{prefix} Taxes and Charges` tax
				WHERE tax.parent = {alias}.name
					AND tax.parenttype = %(doctype)s
					AND COALESCE(tax.is_tax_withholding_account, 0) = 1
			)"""


def _invoice_totals(doctype: str, child: str, date_field: str, start_date, end_date) -> dict:
	"""Invoice-level gross, credit notes, deductions and outstanding, by project."""
	values: dict = {"doctype": doctype}
	alias = "inv"
	window = _window_clause(f"{alias}.{date_field}", start_date, end_date, values)
	rows = frappe.db.sql(
		f"""
		SELECT
			{_line_project(alias, "project", child)} AS project,
			SUM(CASE WHEN {alias}.is_return = 1 THEN 0 ELSE {alias}.grand_total END) AS gross,
			SUM(CASE WHEN {alias}.is_return = 1 THEN ABS({alias}.grand_total) ELSE 0 END) AS credit_notes,
			SUM(
				CASE WHEN {alias}.is_return = 1 THEN 0
				ELSE {_withheld_expression(doctype, alias)} END
			) AS deductions,
			SUM(
				CASE WHEN {alias}.is_return = 1 THEN 0
				ELSE {alias}.outstanding_amount END
			) AS outstanding
		FROM `tab{doctype}` {alias}
		WHERE {alias}.docstatus = 1{window}
		GROUP BY 1
		""",
		values,
		as_dict=True,
	)
	return {
		row.project: {
			"gross": flt(row.gross),
			"credit_notes": flt(row.credit_notes),
			"deductions": flt(row.deductions),
			"outstanding": flt(row.outstanding),
		}
		for row in rows
		if row.project
	}


def _allocated_payments(payment_type: str, reference_doctype: str, start_date, end_date) -> dict:
	"""Cash that actually moved against a project's invoices, by allocation."""
	values: dict = {"payment_type": payment_type, "reference_doctype": reference_doctype}
	window = _window_clause("pe.posting_date", start_date, end_date, values)
	child = f"{reference_doctype} Item"
	return _grouped_totals(
		f"""
		SELECT
			COALESCE(
				NULLIF(inv.project, ''),
				NULLIF(pe.project, ''),
				(
					SELECT item.project
					FROM `tab{child}` item
					WHERE item.parent = inv.name AND COALESCE(item.project, '') != ''
					LIMIT 1
				)
			) AS project,
			SUM(ref.allocated_amount) AS total
		FROM `tabPayment Entry Reference` ref
		INNER JOIN `tabPayment Entry` pe ON pe.name = ref.parent
		LEFT JOIN `tab{reference_doctype}` inv
			ON inv.name = ref.reference_name AND ref.reference_doctype = %(reference_doctype)s
		WHERE pe.docstatus = 1 AND pe.payment_type = %(payment_type)s{window}
		GROUP BY 1
		""",
		values,
	)


def _purchase_orders_unbilled(start_date, end_date) -> dict:
	"""Ordered but not yet billed — money still committed to suppliers."""
	values: dict = {}
	window = _window_clause("po.transaction_date", start_date, end_date, values)
	return _grouped_totals(
		f"""
		SELECT
			COALESCE(NULLIF(poi.project, ''), po.project) AS project,
			SUM(
				GREATEST(COALESCE(poi.base_net_amount, 0) - COALESCE(poi.billed_amt, 0), 0)
			) AS total
		FROM `tabPurchase Order Item` poi
		INNER JOIN `tabPurchase Order` po ON po.name = poi.parent
		WHERE po.docstatus = 1
			AND COALESCE(po.status, '') NOT IN ('Completed', 'Closed'){window}
		GROUP BY 1
		""",
		values,
	)


def _expenses_unpaid(start_date, end_date) -> dict:
	"""Approved employee expenses not yet reimbursed, by project.

	The claim carries one outstanding total, so it is attributed whole — header project
	first and, when the header is blank, the first line that names one. Reading the header
	alone silently dropped every claim entered with the project only on its lines: those
	claims are counted in "Employee expenses" but were missing from "Expenses unpaid", so
	the cost strip did not add up.
	"""
	values: dict = {}
	window = _window_clause("ec.posting_date", start_date, end_date, values)
	return _grouped_totals(
		f"""
		SELECT
			COALESCE(
				NULLIF(ec.project, ''),
				(
					SELECT item.project
					FROM `tabExpense Claim Detail` item
					WHERE item.parent = ec.name AND COALESCE(item.project, '') != ''
					LIMIT 1
				)
			) AS project,
			SUM(
				GREATEST(
					COALESCE(ec.total_sanctioned_amount, 0)
					- COALESCE(ec.total_amount_reimbursed, 0),
					0
				)
			) AS total
		FROM `tabExpense Claim` ec
		WHERE ec.docstatus = 1
			AND ec.approval_status = 'Approved'
			AND COALESCE(ec.is_paid, 0) = 0{window}
		GROUP BY 1
		""",
		values,
	)


def _overdue_invoices(as_of: str) -> list[dict]:
	"""Customer invoices past their due date — the collections worklist."""
	return frappe.db.sql(
		"""
		SELECT
			si.name, si.customer, si.customer_name, si.due_date,
			si.outstanding_amount, si.currency
		FROM `tabSales Invoice` si
		WHERE si.docstatus = 1
			AND si.outstanding_amount > 0
			AND si.due_date IS NOT NULL
			AND si.due_date < %(as_of)s
		ORDER BY si.due_date ASC
		LIMIT 10
		""",
		{"as_of": as_of},
		as_dict=True,
	)


# ─── Bank guarantees and earnest money ───────────────────────────────────────

GUARANTEE_FIELDS = (
	"name",
	"party_name",
	"customer_name",
	"company",
	"currency",
	"custom_project_name",
	"custom_bidder_name",
	"custom_account_manager",
	# Earnest money
	"custom_bid_security",
	"custom_status_pendingreleased",
	"custom_em_submission_date",
	"custom_valid_till",
	"custom_release_date",
	# Performance guarantee
	"custom_pg_amount",
	"custom_pg_status",
	"custom_pg_submission_date",
	"custom_pg_validity",
	"custom_pg_release_date",
	"custom_pg_bank",
	"custom_pg_percentage",
	"custom_pg_bidder_name",
	"custom_pg_account_manager_",
	# Legacy single-guarantee field set
	"custom_em_pg_type",
	"custom_em_pg_amount",
	"custom_em_pg_status",
	"custom_em_pg_valid_till",
	"custom_em_pg_submission_date",
	"custom_em_pg_bank",
)

RELEASED_STATUSES = ("released", "returned", "refunded")


def _text(value) -> str | None:
	return value.strip() if isinstance(value, str) and value.strip() else None


def _date(value) -> str | None:
	raw = _text(value)
	if not raw:
		return None
	trimmed = raw[:10]
	return trimmed if len(trimmed) == 10 else None


def _is_released(status: str | None, release_date: str | None) -> bool:
	# Status is the intent, a release date is the evidence; either alone is enough,
	# because in practice one gets filled and the other forgotten.
	if release_date:
		return True
	return bool(status) and status.lower() in RELEASED_STATUSES


def _amount(value) -> float:
	amount = flt(value)
	return amount if amount > 0 else 0


def _bucket(expiry: str | None, as_of: str) -> tuple[str, int | None]:
	if not expiry:
		return "undated", None
	days = (getdate(expiry) - getdate(as_of)).days
	if days < 0:
		return "expired", days
	if days <= HORIZON_DAYS:
		return "expiring", days
	return "active", days


def _guarantee_item(row: dict, kind: str, as_of: str) -> dict | None:
	"""One guarantee, current fields first and the legacy set as the fallback.

	Bank and percentage are measured for the guarantee only — an earnest-money deposit has
	no issuing instrument and no percentage of contract value, so those columns stay null.
	"""
	if kind == "PG":
		amount = _amount(row.get("custom_pg_amount"))
		status = _text(row.get("custom_pg_status"))
		release = _date(row.get("custom_pg_release_date"))
		expiry = _date(row.get("custom_pg_validity"))
		issue = _date(row.get("custom_pg_submission_date"))
		bank = _text(row.get("custom_pg_bank"))
		percentage = flt(row.get("custom_pg_percentage")) or None
		bidder = _text(row.get("custom_pg_bidder_name")) or _text(row.get("custom_bidder_name"))
		manager = _text(row.get("custom_pg_account_manager_")) or _text(
			row.get("custom_account_manager")
		)
	else:
		amount = _amount(row.get("custom_bid_security"))
		status = _text(row.get("custom_status_pendingreleased"))
		release = _date(row.get("custom_release_date"))
		expiry = _date(row.get("custom_valid_till"))
		issue = _date(row.get("custom_em_submission_date"))
		bank = None
		percentage = None
		bidder = _text(row.get("custom_bidder_name"))
		manager = _text(row.get("custom_account_manager"))

	source = "current"
	if amount <= 0:
		legacy = _amount(row.get("custom_em_pg_amount"))
		declared = (_text(row.get("custom_em_pg_type")) or "").lower()
		legacy_kind = "PG" if declared == "performance guarantee" else "EM"
		if legacy <= 0 or legacy_kind != kind:
			return None
		amount = legacy
		status = _text(row.get("custom_em_pg_status"))
		release = None
		expiry = _date(row.get("custom_em_pg_valid_till"))
		issue = _date(row.get("custom_em_pg_submission_date"))
		bank = _text(row.get("custom_em_pg_bank"))
		percentage = None
		source = "legacy"

	bucket, days = _bucket(expiry, as_of)

	return {
		"opportunity": row.get("name"),
		"type": kind,
		"source": source,
		"beneficiary": row.get("party_name") or row.get("customer_name") or row.get("name"),
		"customer": row.get("customer_name") or row.get("party_name"),
		"project": _text(row.get("custom_project_name")),
		# Filled by _link_project_ids: the free-text name above is not a join key.
		"project_id": None,
		"bidder": bidder,
		"account_manager": manager,
		"bank": bank,
		"percentage": percentage,
		"amount": amount,
		"currency": row.get("currency") or "PKR",
		"issue_date": issue,
		"expiry_date": expiry,
		"status": status,
		"days_to_expiry": days,
		"bucket": bucket,
		# Released guarantees are no longer held, so they stay out of the register but are
		# still counted in the "already received back" summary row.
		"released": _is_released(status, release),
	}


def _guarantees(company: str, as_of: str) -> tuple[list[dict], list[dict]]:
	"""Every guarantee in play at ``as_of``, split into (held, already released)."""
	available = [field for field in GUARANTEE_FIELDS if frappe.db.has_column("Opportunity", field)]
	if "custom_pg_amount" not in available and "custom_bid_security" not in available:
		return [], []

	filters: dict = {}
	if frappe.db.has_column("Opportunity", "company"):
		filters["company"] = company

	held: list[dict] = []
	released: list[dict] = []
	for row in frappe.get_all("Opportunity", filters=filters, fields=available, limit_page_length=0):
		for kind in ("PG", "EM"):
			current = _amount(row.get("custom_pg_amount" if kind == "PG" else "custom_bid_security"))
			legacy = _amount(row.get("custom_em_pg_amount"))
			if current <= 0 and legacy <= 0:
				continue
			item = _guarantee_item(row, kind, as_of)
			if not item:
				continue
			if item.pop("released"):
				# A released guarantee can never be expiring or expired, and carrying its
				# own bucket keeps every filter and summary row from having to guess.
				item["bucket"] = "released"
				released.append(item)
			else:
				held.append(item)

	held.sort(
		key=lambda item: (
			item["days_to_expiry"] is None,
			item["days_to_expiry"] if item["days_to_expiry"] is not None else 0,
			-item["amount"],
		)
	)
	return held, released


def _totals(items: list[dict]) -> dict:
	return {"count": len(items), "amount": sum(item["amount"] for item in items)}


def _guarantee_block(held: list[dict], released: list[dict]) -> dict:
	pg = [item for item in held if item["type"] == "PG"]
	em = [item for item in held if item["type"] == "EM"]

	return {
		"pg_total": _totals(pg),
		"pg_active": _totals([item for item in pg if item.get("bucket") == "active"]),
		"pg_expiring": _totals([item for item in pg if item.get("bucket") == "expiring"]),
		"pg_expired": _totals([item for item in pg if item.get("bucket") == "expired"]),
		"pg_undated": _totals([item for item in pg if item.get("bucket") == "undated"]),
		"em_total": _totals(em),
		"em_released": _totals([item for item in released if item["type"] == "EM"]),
		"horizon_days": HORIZON_DAYS,
		"legacy_count": len([item for item in held if item["source"] == "legacy"]),
	}


def _guarantee_summary(held: list[dict], released: list[dict]) -> list[dict]:
	"""The register footer: how much of each guarantee type is out, expiring and expired."""
	pg = [item for item in held if item["type"] == "PG"]
	em = [item for item in held if item["type"] == "EM"]
	em_released = [item for item in released if item["type"] == "EM"]

	def row(label: str, items: list[dict]) -> dict:
		return {
			"item": label,
			"count": len(items),
			"amount": sum(item["amount"] for item in items),
			"expiring": sum(item["amount"] for item in items if item.get("bucket") == "expiring"),
			"expired": sum(item["amount"] for item in items if item.get("bucket") == "expired"),
		}

	return [
		row("Bank guarantees (all)", pg),
		row("Earnest money (all)", em),
		row("EM held, not yet received back", em),
		row("EM received back", em_released),
	]


# ─── Project rows: one row carries every measure ─────────────────────────────


def _project_rows(company: str, start_date, end_date, as_of: str) -> list[dict]:
	currency = frappe.db.get_value("Company", company, "default_currency")
	fields = [
		"name",
		"project_name",
		"customer",
		"status",
		"sales_order",
		"expected_start_date",
		"expected_end_date",
		"estimated_costing",
	]
	if frappe.db.has_column("Project", "custom_opportunity"):
		fields.append("custom_opportunity")
	if frappe.db.has_column("Project", "custom_management_cost"):
		fields.append("custom_management_cost")

	projects = frappe.get_list(
		"Project",
		filters={"company": company},
		fields=fields,
		order_by="name asc",
		limit_page_length=0,
	)
	if not projects:
		return []

	contract = _bulk_contract_value(start_date, end_date)
	labor = _bulk_labor_cost(start_date, end_date)
	purchase = _bulk_purchase_cost(start_date, end_date)
	expense = _bulk_expense_cost(start_date, end_date)
	hours = _bulk_hours(start_date, end_date)
	progress = _bulk_progress()
	sales = _invoice_totals("Sales Invoice", "Sales Invoice Item", "posting_date", start_date, end_date)
	purchases = _invoice_totals(
		"Purchase Invoice", "Purchase Invoice Item", "posting_date", start_date, end_date
	)
	received = _allocated_payments("Receive", "Sales Invoice", start_date, end_date)
	paid = _allocated_payments("Pay", "Purchase Invoice", start_date, end_date)
	unbilled = _purchase_orders_unbilled(start_date, end_date)
	expense_unpaid = _expenses_unpaid(start_date, end_date)

	rows = []
	for raw in projects:
		project = frappe._dict(raw)
		labor_cost = flt((labor.get(project.name) or {}).get("labor_cost"))
		purchase_cost = purchase.get(project.name, 0)
		expense_cost = expense.get(project.name, 0)
		management_cost = flt(project.get("custom_management_cost"))
		total_cost = labor_cost + purchase_cost + expense_cost + management_cost

		sales_row = sales.get(project.name) or {}
		purchase_row = purchases.get(project.name) or {}
		invoiced = flt(sales_row.get("gross")) - flt(sales_row.get("credit_notes"))
		# The contract is the submitted sales order, else the value the project was created
		# with. A purchase order is never a contract: it is this project's purchase cost.
		sale = contract.get(project.name) or flt(project.get("estimated_costing"))
		progress_row = progress.get(project.name) or {}
		total_tasks = flt(progress_row.get("total"))

		rows.append(
			{
				"project": project.name,
				"project_name": project.project_name,
				"customer": project.customer,
				"opportunity": project.get("custom_opportunity") or None,
				"bidder": None,
				"status": project.status,
				"currency": currency,
				"start_date": project.expected_start_date,
				"end_date": project.expected_end_date,
				"progress_percentage": (
					flt(progress_row.get("completed")) / total_tasks * 100 if total_tasks else 0
				),
				# Contract basis
				"sale": flt(sale),
				"cost": total_cost,
				"gross_profit": flt(sale) - total_cost,
				"gross_profit_percentage": (
					(flt(sale) - total_cost) / flt(sale) * 100 if flt(sale) else None
				),
				# Invoiced basis
				"invoiced": invoiced,
				"credit_notes": flt(sales_row.get("credit_notes")),
				"deductions": flt(sales_row.get("deductions")),
				"received": received.get(project.name, 0),
				"remaining": flt(sales_row.get("outstanding")),
				# Cost detail
				"hr_cost": labor_cost,
				"vendor_bills": purchase_cost,
				"employee_expenses": expense_cost,
				"management_cost": management_cost,
				"invoice_to_be_received": unbilled.get(project.name, 0),
				"invoice_paid": paid.get(project.name, 0),
				"invoice_unpaid": flt(purchase_row.get("outstanding")),
				"expenses_unpaid": expense_unpaid.get(project.name, 0),
				"hours": flt(hours.get(project.name)),
				# Guarantees, attached below
				"bg_count": 0,
				"bg_amount": 0.0,
				"earliest_bg_expiry": None,
				"is_overdue": bool(
					project.expected_end_date
					and project.status not in ("Completed", "Cancelled")
					and str(project.expected_end_date) < as_of
				),
			}
		)
	return rows


def _attach_guarantees(rows: list[dict], held: list[dict]) -> None:
	"""Put each performance guarantee on the project it names; add each project's bidder."""
	by_project: dict[str, list[dict]] = {}
	for item in held:
		if item["type"] == "PG" and item["project"]:
			by_project.setdefault(item["project"], []).append(item)

	opportunities = {row["opportunity"] for row in rows if row["opportunity"]}
	bidders: dict[str, str | None] = {}
	if opportunities and frappe.db.has_column("Opportunity", "custom_bidder_name"):
		bidders = {
			row.name: row.custom_bidder_name
			for row in frappe.get_all(
				"Opportunity",
				filters={"name": ("in", list(opportunities))},
				fields=["name", "custom_bidder_name"],
				limit_page_length=0,
			)
		}

	for row in rows:
		row["bidder"] = bidders.get(row["opportunity"]) or None
		items = by_project.get(row["project"], [])
		row["bg_count"] = len(items)
		row["bg_amount"] = sum(item["amount"] for item in items)
		expiries = [item["expiry_date"] for item in items if item["expiry_date"]]
		row["earliest_bg_expiry"] = min(expiries) if expiries else None


# ─── Filters ─────────────────────────────────────────────────────────────────


def _as_list(value) -> list[str]:
	if isinstance(value, (list, tuple)):
		return [item for item in value if item]
	return [value] if value else []


def _apply_filters(rows: list[dict], filters: dict) -> list[dict]:
	status = (filters.get("project_status") or "").lower()
	selected = _as_list(filters.get("projects"))
	customer = filters.get("customer")
	bidder = filters.get("bidder")

	result = []
	for row in rows:
		if status == "active" and row["status"] in ("Completed", "Cancelled"):
			continue
		if status == "completed" and row["status"] != "Completed":
			continue
		if selected and row["project"] not in selected:
			continue
		if customer and row["customer"] != customer:
			continue
		if bidder and row["bidder"] != bidder:
			continue
		result.append(row)
	return result


def _link_project_ids(items: list[dict], rows: list[dict]) -> None:
	"""Give each guarantee the Project it belongs to, joined on the opportunity link.

	The project name stored on an opportunity is whatever the user typed; it is not a join
	key and two opportunities can share a name. The Project row keeps the canonical link in
	``custom_opportunity``, so that is what the dashboard joins on.
	"""
	by_opportunity = {row["opportunity"]: row["project"] for row in rows if row.get("opportunity")}
	for item in items:
		item["project_id"] = by_opportunity.get(item.get("opportunity"))


def _guarantee_scope(rows: list[dict], filters: dict) -> set[str] | None:
	"""The opportunities the filtered project rows point at, or ``None`` when not narrowed.

	A guarantee is recorded on its opportunity, and its free-text project name is not a
	reliable join, so only a project-scoped dashboard claims a guarantee belongs to the
	projects on screen. Customer, bidder, manager and date filters are answered from the
	guarantee's own fields instead, so a guarantee on an opportunity that has no project
	yet still answers a customer filter.
	"""
	selected = _as_list(filters.get("projects"))
	status = (filters.get("project_status") or "").lower()
	if not selected and status not in ("active", "completed"):
		return None
	return {row["opportunity"] for row in rows if row.get("opportunity")}


def _apply_guarantee_filters(
	items: list[dict],
	filters: dict,
	opportunities: set[str] | None = None,
) -> list[dict]:
	"""Narrow guarantees to the same scope as the project rows on the page."""
	kind = (filters.get("guarantee_type") or "").upper()
	state = (filters.get("guarantee_status") or "").lower()
	manager = filters.get("account_manager")
	customer = filters.get("customer")
	bidder = filters.get("bidder")
	start_date = filters.get("start_date")
	end_date = filters.get("end_date")

	result = []
	for item in items:
		if kind in ("PG", "EM") and item["type"] != kind:
			continue
		if state and item.get("bucket") != state:
			continue
		if manager and item.get("account_manager") != manager:
			continue
		if customer and item.get("customer") != customer:
			continue
		if bidder and item.get("bidder") != bidder:
			continue
		if opportunities is not None and item.get("opportunity") not in opportunities:
			continue
		issue = item.get("issue_date")
		if start_date and (not issue or issue < start_date):
			continue
		if end_date and (not issue or issue > end_date):
			continue
		result.append(item)
	return result


def _unique(values) -> list:
	return sorted({value for value in values if value})


def _filter_options(rows: list[dict], held: list[dict]) -> dict:
	return {
		"customers": _unique(row["customer"] for row in rows),
		"projects": [
			{"value": row["project"], "label": row["project_name"] or row["project"]}
			for row in sorted(rows, key=lambda row: row["project_name"] or row["project"])
		],
		"bidders": _unique(row["bidder"] for row in rows) or _unique(item["bidder"] for item in held),
		"account_managers": _unique(item["account_manager"] for item in held),
	}


# ─── Derived blocks ──────────────────────────────────────────────────────────


def _sum(rows: list[dict], key: str) -> float:
	return sum(flt(row.get(key)) for row in rows)


def _percent(part: float, whole: float) -> float | None:
	return part / whole * 100 if whole else None


def _build_measures(active: list[dict], completed: list[dict]) -> list[dict]:
	"""One row per measure, active and completed side by side — same rows as the KPIs."""

	def measure(label: str, key: str, fmt: str, active_value, completed_value) -> dict:
		return {
			"measure": label,
			"key": key,
			"format": fmt,
			"active": active_value,
			"completed": completed_value,
		}

	sale_active = _sum(active, "sale")
	sale_completed = _sum(completed, "sale")
	invoiced_active = _sum(active, "invoiced")
	invoiced_completed = _sum(completed, "invoiced")

	return [
		measure("Number of projects", "projects", "count", len(active), len(completed)),
		measure("Total sales", "sale", "money", sale_active, sale_completed),
		measure("Total cost", "cost", "money", _sum(active, "cost"), _sum(completed, "cost")),
		measure(
			"Gross profit",
			"gross_profit",
			"money",
			_sum(active, "gross_profit"),
			_sum(completed, "gross_profit"),
		),
		measure(
			"Gross profit %",
			"gross_profit_percentage",
			"percent",
			_percent(_sum(active, "gross_profit"), sale_active),
			_percent(_sum(completed, "gross_profit"), sale_completed),
		),
		measure(
			"Invoiced (% of sales)",
			"invoiced_percentage",
			"percent",
			_percent(invoiced_active, sale_active),
			_percent(invoiced_completed, sale_completed),
		),
		measure(
			"Payment received (% of sales)",
			"received_percentage",
			"percent",
			_percent(_sum(active, "received"), sale_active),
			_percent(_sum(completed, "received"), sale_completed),
		),
		measure(
			"Remaining to collect",
			"remaining",
			"money",
			_sum(active, "remaining"),
			_sum(completed, "remaining"),
		),
		measure(
			"Sales not yet invoiced",
			"to_be_invoiced",
			"money",
			sale_active - invoiced_active,
			sale_completed - invoiced_completed,
		),
		measure(
			"Paid to vendors",
			"invoice_paid",
			"money",
			_sum(active, "invoice_paid"),
			_sum(completed, "invoice_paid"),
		),
		measure(
			"Unpaid to vendors",
			"invoice_unpaid",
			"money",
			_sum(active, "invoice_unpaid"),
			_sum(completed, "invoice_unpaid"),
		),
		measure(
			"Unpaid employee expenses",
			"expenses_unpaid",
			"money",
			_sum(active, "expenses_unpaid"),
			_sum(completed, "expenses_unpaid"),
		),
		measure("Hours used", "hours", "hours", _sum(active, "hours"), _sum(completed, "hours")),
	]


def _needs_attention(
	guarantees: dict, held: list[dict], overdue: list[dict], rows: list[dict]
) -> list[dict]:
	items: list[dict] = []

	expired = guarantees["pg_expired"]
	if expired["count"]:
		items.append(
			{
				"kind": "guarantee_expired",
				"label": f"{expired['count']} bank guarantee(s) are past their expiry date",
				"detail": "Replace or release them — a lapsed guarantee on a live contract is a breach.",
				"amount": expired["amount"],
			}
		)

	expiring = guarantees["pg_expiring"]
	if expiring["count"]:
		items.append(
			{
				"kind": "guarantee_expiring",
				"label": f"{expiring['count']} bank guarantee(s) expire within {HORIZON_DAYS} days",
				"detail": "Start the extension now; banks need lead time.",
				"amount": expiring["amount"],
			}
		)

	em_due = [
		item for item in held if item["type"] == "EM" and item["bucket"] in ("expiring", "expired")
	]
	if em_due:
		plural = "y" if len(em_due) == 1 else "ies"
		items.append(
			{
				"kind": "earnest_money",
				"label": f"Earnest money of {len(em_due)} opportunit{plural} is ready to collect back",
				"detail": "The bid cycle is over — claim the deposit back.",
				"amount": sum(item["amount"] for item in em_due),
			}
		)

	if overdue:
		items.append(
			{
				"kind": "overdue_invoices",
				"label": f"{len(overdue)} customer invoice(s) are past their due date",
				"detail": "Oldest first — Receivables has the full ageing.",
				"amount": sum(flt(invoice.get("outstanding_amount")) for invoice in overdue),
			}
		)

	losses = [row for row in rows if row["sale"] and row["gross_profit"] < 0]
	if losses:
		items.append(
			{
				"kind": "loss_making",
				"label": f"{len(losses)} project(s) are running at a loss",
				"detail": "Cost has passed contract value — review scope and variation orders.",
				"amount": sum(row["gross_profit"] for row in losses),
			}
		)

	return items


def _resolve_company(company: str | None) -> str:
	if company:
		if not frappe.db.exists("Company", company):
			frappe.throw(f"Company {company} does not exist.", frappe.DoesNotExistError)
		if not frappe.has_permission("Company", "read", company):
			frappe.throw("You do not have permission to view this company.", frappe.PermissionError)
		return company

	default = frappe.defaults.get_user_default("Company") or frappe.get_all(
		"Company", pluck="name", limit=1
	)
	if not default:
		frappe.throw("No company is available.", frappe.DoesNotExistError)
	return default[0] if isinstance(default, list) else default


@frappe.whitelist()
def get_executive_dashboard(
	company: str | None = None,
	start_date=None,
	end_date=None,
	as_of=None,
	project_status=None,
	customer=None,
	projects=None,
	bidder=None,
	guarantee_type=None,
	guarantee_status=None,
	account_manager=None,
) -> dict:
	"""Every executive section, computed from submitted documents for one filter set.

	Filters narrow the project rows first; every block is then a sum over those same rows.
	That is what makes a filtered dashboard add up.
	"""
	_require_roles(PROJECT_COSTING_ROLES)
	_require_hrms()

	company = _resolve_company(company)
	as_of = str(getdate(as_of) if as_of else today())
	currency = frappe.db.get_value("Company", company, "default_currency")

	filters = {
		"project_status": project_status,
		"customer": customer,
		"projects": _as_list(projects),
		"bidder": bidder,
		"guarantee_type": guarantee_type,
		"guarantee_status": guarantee_status,
		"account_manager": account_manager,
		"start_date": str(getdate(start_date)) if start_date else None,
		"end_date": str(getdate(end_date)) if end_date else None,
	}

	all_rows = _project_rows(company, start_date, end_date, as_of)
	held_all, released_all = _guarantees(company, as_of)
	_attach_guarantees(all_rows, held_all)
	_link_project_ids(held_all, all_rows)
	_link_project_ids(released_all, all_rows)

	rows = _apply_filters(all_rows, filters)
	opportunities = _guarantee_scope(rows, filters)
	held = _apply_guarantee_filters(held_all, filters, opportunities)
	released = _apply_guarantee_filters(released_all, filters, opportunities)

	guarantees = _guarantee_block(held, released)
	overdue = _overdue_invoices(as_of)

	active = [row for row in rows if row["status"] not in ("Completed", "Cancelled")]
	completed = [row for row in rows if row["status"] == "Completed"]

	sale = _sum(rows, "sale")
	cost_total = _sum(rows, "cost")
	invoiced = _sum(rows, "invoiced")
	credit_notes = _sum(rows, "credit_notes")
	deductions = _sum(rows, "deductions")
	received = _sum(rows, "received")

	sales = {
		# Invoice-level gross, before credit notes. The panel prints this as a waterfall
		# (gross − credit notes − deductions − cash = outstanding), so it has to be the
		# same basis as those lines. `invoiced` is already net of credit notes; contract
		# value is a different basis and does not subtract down to the outstanding balance.
		"gross_sales": invoiced + credit_notes,
		"invoiced": invoiced,
		"credit_notes": credit_notes,
		"deductions": deductions,
		"cash_received": received,
		"outstanding": _sum(rows, "remaining"),
		# Contract value still to be billed — the sales funnel, not the invoice ledger.
		"to_be_invoiced": sale - invoiced,
	}
	vendor_bills = _sum(rows, "vendor_bills")
	hr_cost = _sum(rows, "hr_cost")
	employee_expenses = _sum(rows, "employee_expenses")
	management_cost = _sum(rows, "management_cost")
	invoice_to_be_received = _sum(rows, "invoice_to_be_received")
	invoice_paid = _sum(rows, "invoice_paid")
	invoice_unpaid = _sum(rows, "invoice_unpaid")
	expenses_unpaid = _sum(rows, "expenses_unpaid")
	# Purchases are counted from their orders, so nothing here is "committed but not booked".
	committed_cost = round(cost_total, 2)

	cost = {
		"vendor_bills": vendor_bills,
		"hr_cost": hr_cost,
		"employee_expenses": employee_expenses,
		"management_cost": management_cost,
		"invoice_to_be_received": invoice_to_be_received,
		"invoice_paid": invoice_paid,
		"invoice_unpaid": invoice_unpaid,
		"expenses_unpaid": expenses_unpaid,
		# Reimbursed part of the approved claims: booked expense minus what is still owed.
		"expenses_paid": round(employee_expenses - expenses_unpaid, 2),
		"hours_used": _sum(rows, "hours"),
		# Booked cost — what documents have already charged. This is what gross profit uses.
		"total": cost_total,
		# Committed: booked plus purchase orders not yet billed, i.e. what the work will
		# actually cost. Kept separate from `total` on purpose — spending a commitment is not
		# the same event as posting it, and the two must never be silently swapped.
		"vendor_committed": round(vendor_bills, 2),
		"committed": committed_cost,
	}

	return {
		"company": company,
		"currency": currency,
		"as_of": as_of,
		"period": {"start": start_date or None, "end": end_date or None},
		"filters": filters,
		"projects": {
			"total": len(rows),
			"active": len(active),
			"completed": len(completed),
			"overdue": len([row for row in rows if row["is_overdue"]]),
		},
		"totals": {
			"total_sales": sale,
			"total_cost": cost_total,
			"gross_profit": sale - cost_total,
			"gross_margin_percentage": _percent(sale - cost_total, sale),
			# Expected: contract value less everything committed, billed or not. The booked
			# figure above flatters a project that has ordered more than it has been billed
			# for, so the two are reported side by side rather than one replacing the other.
			"committed_cost": committed_cost,
			"expected_profit": round(sale - committed_cost, 2),
			"expected_margin_percentage": _percent(sale - committed_cost, sale),
			"invoiced": invoiced,
			"profit_invoiced": invoiced - cost_total,
			"profit_margin_percentage": _percent(invoiced - cost_total, invoiced),
			"cash_received": received,
			"outstanding": _sum(rows, "remaining"),
			"hours_used": _sum(rows, "hours"),
		},
		"sales": sales,
		"cost": cost,
		"guarantees": guarantees,
		"guarantee_register": held,
		"guarantee_summary": _guarantee_summary(held, released),
		# The register, the block and the summary are all narrowed by the same filters, so a
		# client may print them as the selected scope instead of re-filtering defensively.
		"guarantees_scoped": True,
		"active_vs_completed": _build_measures(active, completed),
		"needs_attention": _needs_attention(guarantees, held, overdue, rows),
		"project_rows": rows,
		"filter_options": _filter_options(all_rows, held_all),
		"employee_utilization": _executive_employee_utilization(
			company, *_get_period(start_date, end_date)
		),
	}
