"""The pipeline model: Book4's stages and statuses, and the link between them.

Three things live here, all idempotent so ``after_install`` and ``after_migrate`` can
re-run them on every site:

    CRM Status      8 rows. ``status_type`` is the only classification reports read.
    Sales Stage     Book4's 22 stages, ordered, categorised, each carrying the statuses
                    it allows and the one it sets by default.
    The link        ``Opportunity.custom_opportunity_status`` and ``Lead.custom_lead_status``
                    become Link fields to CRM Status instead of hand-typed Select lists,
                    so one vocabulary covers both doctypes.

Why a Link and not a Select: a Select cannot say what a status *means*. That meaning —
Open, Transition, Temporarily Inactive, Terminal, Awarded, Completed — is what stops a
record being counted as both Open and Won at the same time.

The stage is the source of truth and the status follows it. ``Retender`` is the single
stage that allows more than one status, which is why the link is an allowed-pair table
and not a single foreign key.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_field

MODULE = "Flowire"
STATUS_DOCTYPE = "CRM Status"
STAGE_DOCTYPE = "Sales Stage"
CHILD_DOCTYPE = "CRM Stage Status"

# Book4, sheet "Status": name, status type, applicability, order, tone.
STATUSES = (
	("Lead Identified", "Open", "Lead", 1, "default"),
	("Converted", "Transition", "Lead", 2, "success"),
	("In Progress", "Open", "Opportunity", 3, "default"),
	("On Hold", "Temporarily Inactive", "Both", 4, "warning"),
	("Disqualified", "Terminal", "Both", 5, "danger"),
	("Won", "Awarded", "Opportunity", 6, "success"),
	("Lost", "Terminal", "Opportunity", 7, "danger"),
	("Closed", "Completed", "Opportunity", 8, "success"),
)

# Book4, sheet "Stage": order, stage, category, default status, probability,
# any *additional* statuses the stage also allows.
STAGES = (
	(1, "New Lead", "Lead", "Lead Identified", 10, ()),
	(2, "Initial Contact", "Lead", "Lead Identified", 15, ()),
	(3, "Initial Discussion", "Lead", "Lead Identified", 20, ()),
	(4, "Requirement Gathering / Needs Assessment", "Opportunity", "Converted", 25, ()),
	(5, "Solution Design / Technical Discussion", "Opportunity", "Converted", 30, ()),
	(6, "Product Demo / POC", "Opportunity", "Converted", 35, ()),
	(7, "Pre-RFP", "Opportunity", "Converted", 35, ()),
	(8, "PC-I / PC-1 Stage", "Opportunity", "Converted", 35, ()),
	(9, "Budgetary Proposal", "Opportunity", "Converted", 40, ()),
	(10, "RFP / Tender Expected", "Opportunity", "Converted", 40, ()),
	(11, "Bid Preparation", "Opportunity", "In Progress", 50, ()),
	(12, "Bid Submitted", "Opportunity", "In Progress", 60, ()),
	(13, "Customer Evaluation / Follow-up", "Opportunity", "In Progress", 60, ()),
	(14, "Technical Evaluation", "Opportunity", "In Progress", 65, ()),
	(15, "Financial Evaluation", "Opportunity", "In Progress", 70, ()),
	(16, "Negotiation", "Opportunity", "In Progress", 80, ()),
	(17, "Contract / PO awarded", "Opportunity", "Won", 100, ()),
	# The one genuinely ambiguous stage: the deal can be re-tendered while still being
	# pursued, disqualified outright, or parked. Default keeps it in play.
	(18, "Retender", "Opportunity", "In Progress", 40, ("Disqualified", "On Hold")),
	(19, "PG / EM Released", "Opportunity", "Closed", 100, ()),
	(20, "Cancelled-Customer permanently cancels requirement", "Both", "Disqualified", 0, ()),
	(21, "Cancelled-Customer temporarily postpones requirement", "Both", "On Hold", 0, ()),
	(22, "Lost-Competitor selected", "Opportunity", "Lost", 0, ()),
)

# ERPNext's stock stage list. None of them is one of Book4's 22, so they are retired
# with custom_active = 0 rather than deleted: existing records keep resolving.
STOCK_STAGES = (
	"Prospecting",
	"Qualification",
	"Needs Analysis",
	"Value Proposition",
	"Identifying Decision Makers",
	"Perception Analysis",
	"Proposal/Price Quote",
	"Negotiation/Review",
	"PO Received",
)

# Old Select values → Book4 statuses. Anything not listed is left alone and reported.
OPPORTUNITY_STATUS_MAP = {
	"New": "In Progress",
	"Open": "In Progress",
	"In Review": "In Progress",
	"Converted": "In Progress",
	"Won": "Won",
	"Lost": "Lost",
}
LEAD_STATUS_MAP = {
	"New": "Lead Identified",
	"Contacted": "Lead Identified",
	"Nurturing": "Lead Identified",
	"Qualified": "Lead Identified",
	"Unqualified": "Disqualified",
	"Converted": "Converted",
	"Lost": "Lost",
}
STAGE_RENAME = {"PO Received": "Contract / PO awarded"}

STAGE_FIELDS = (
	{
		"fieldname": "custom_sequence",
		"label": "Sequence",
		"fieldtype": "Int",
		"insert_after": "stage_name",
		"description": "Order on the process bar. Book4 row number.",
	},
	{
		"fieldname": "custom_category",
		"label": "Category",
		"fieldtype": "Select",
		"options": "Lead\nOpportunity\nBoth",
		"insert_after": "custom_sequence",
		"description": "Which record type may use this stage.",
	},
	{
		"fieldname": "custom_statuses",
		"label": "Allowed Statuses",
		"fieldtype": "Table",
		"options": CHILD_DOCTYPE,
		"insert_after": "custom_category",
		"description": "Statuses this stage allows; the default one is set automatically.",
	},
	{
		"fieldname": "custom_probability",
		"label": "Probability",
		"fieldtype": "Percent",
		"insert_after": "custom_statuses",
		"description": "Win likelihood at this stage, for weighted pipeline.",
	},
	{
		"fieldname": "custom_active",
		"label": "Active",
		"fieldtype": "Check",
		"default": "1",
		"insert_after": "custom_probability",
		"description": "Untick to retire a stage without deleting the history behind it.",
	},
)

# fieldname → (label) for the two transaction fields that become Links.
STATUS_FIELDS = (
	("Opportunity", "custom_opportunity_status", "Opportunity Status"),
	("Lead", "custom_lead_status", "Lead Status"),
)


def sync() -> dict:
	"""Create/adopt the model. Returns a small report of what was touched."""
	report = {
		"statuses": _seed_statuses(),
		"fields": _ensure_stage_fields(),
		"stages": _seed_stages(),
		"retired": _deactivate_unused_stages(),
		"renamed": _rename_stage_values(),
		"statuses_migrated": _migrate_status_values(),
		"statuses_repaired": _converge_statuses(),
		"link_fields": _switch_status_fields(),
	}
	frappe.clear_cache()
	frappe.logger().info(f"[flowire] pipeline.sync {report}")
	return report


# ─── Reference data ───────────────────────────────────────────────────────────


def _seed_statuses() -> int:
	"""Insert/update the 8 statuses. Returns how many rows were created."""
	created = 0
	for name, status_type, applies_to, sequence, tone in STATUSES:
		values = {
			"status_type": status_type,
			"applies_to": applies_to,
			"sequence": sequence,
			"tone": tone,
		}
		if frappe.db.exists(STATUS_DOCTYPE, name):
			current = frappe.db.get_value(
				STATUS_DOCTYPE, name, list(values.keys()), as_dict=True
			) or {}
			changed = {k: v for k, v in values.items() if current.get(k) != v}
			if changed:
				frappe.db.set_value(STATUS_DOCTYPE, name, changed, update_modified=False)
			continue
		doc = frappe.get_doc({"doctype": STATUS_DOCTYPE, "status_name": name, **values})
		doc.insert(ignore_permissions=True)
		created += 1
	return created


def _ensure_stage_fields() -> int:
	"""Add the five fields to Sales Stage. Returns how many were created."""
	if not frappe.db.exists("DocType", STAGE_DOCTYPE):
		return 0

	created = 0
	for spec in STAGE_FIELDS:
		fieldname = spec["fieldname"]
		if frappe.db.exists("Custom Field", {"dt": STAGE_DOCTYPE, "fieldname": fieldname}):
			continue
		if frappe.db.exists("DocField", {"parent": STAGE_DOCTYPE, "fieldname": fieldname}):
			continue
		create_custom_field(
			STAGE_DOCTYPE,
			{**spec, "module": MODULE},
			is_system_generated=False,
		)
		created += 1
	if created:
		frappe.clear_cache(doctype=STAGE_DOCTYPE)
	return created


def _seed_stages() -> int:
	"""Insert/update the 22 stages and their allowed-status rows."""
	created = 0
	for sequence, name, category, default_status, probability, extra in STAGES:
		desired = [(default_status, 1)] + [(status, 0) for status in extra]

		if frappe.db.exists(STAGE_DOCTYPE, name):
			doc = frappe.get_doc(STAGE_DOCTYPE, name)
		else:
			doc = frappe.new_doc(STAGE_DOCTYPE)
			doc.stage_name = name
			created += 1

		doc.custom_sequence = sequence
		doc.custom_category = category
		doc.custom_probability = probability
		doc.custom_active = 1

		current = [(row.status, 1 if row.is_default else 0) for row in (doc.get("custom_statuses") or [])]
		if current != desired:
			doc.set(
				"custom_statuses",
				[{"status": status, "is_default": is_default} for status, is_default in desired],
			)
		elif doc.is_new():
			pass

		doc.save(ignore_permissions=True)
	return created


def _deactivate_unused_stages() -> int:
	"""Retire ERPNext's stock stages, which none of Book4's 22 replaces."""
	if not frappe.db.exists("Custom Field", {"dt": STAGE_DOCTYPE, "fieldname": "custom_active"}):
		return 0

	retired = 0
	for name in STOCK_STAGES:
		if not frappe.db.exists(STAGE_DOCTYPE, name):
			continue
		if frappe.db.get_value(STAGE_DOCTYPE, name, "custom_active"):
			frappe.db.set_value(STAGE_DOCTYPE, name, "custom_active", 0, update_modified=False)
			retired += 1
	return retired


# ─── Existing data ────────────────────────────────────────────────────────────


def _stage_categories() -> dict:
	return {
		row.name: row.custom_category
		for row in frappe.get_all(
			STAGE_DOCTYPE, fields=["name", "custom_category"], limit_page_length=0
		)
	}


def _rename_stage_values() -> int:
	"""Point records at the renamed stage, both doctypes.

	`PO Received` no longer exists, so anything still sitting on it would fail the
	category check and drop out of the project queue.
	"""
	renamed = 0
	for old, new in STAGE_RENAME.items():
		if not frappe.db.exists(STAGE_DOCTYPE, new):
			continue
		for doctype, field in (("Opportunity", "sales_stage"), ("Lead", "custom_stage_1")):
			if not frappe.db.has_column(doctype, field):
				continue
			count = frappe.db.count(doctype, {field: old})
			if not count:
				continue
			frappe.db.sql(
				f"UPDATE `tab{doctype}` SET `{field}` = %s WHERE `{field}` = %s", (new, old)
			)
			renamed += count
	return renamed


def _migrate_status_values() -> int:
	"""Old Select words → Book4 statuses, before the field becomes a Link."""
	migrated = 0
	for doctype, field, mapping in (
		("Opportunity", "custom_opportunity_status", OPPORTUNITY_STATUS_MAP),
		("Lead", "custom_lead_status", LEAD_STATUS_MAP),
	):
		meta_field = frappe.get_meta(doctype).get_field(field)
		if not meta_field or meta_field.fieldtype != "Select":
			continue
		for old, new in mapping.items():
			if not frappe.db.exists(STATUS_DOCTYPE, new):
				continue
			count = frappe.db.count(doctype, {field: old})
			if not count:
				continue
			frappe.db.sql(
				f"UPDATE `tab{doctype}` SET `{field}` = %s WHERE `{field}` = %s", (new, old)
			)
			migrated += count
	return migrated


def _converge_statuses() -> int:
	"""Make every saved record agree with its stage: right category, allowed status.

	Runs after the rename, so a record inherited from the old model lands on a valid
	pair instead of being refused the next time somebody opens it.
	"""
	categories = _stage_categories()
	lead_only = [name for name, cat in categories.items() if cat == "Lead"]
	opp_only = [name for name, cat in categories.items() if cat == "Opportunity"]
	allowed, default = _stage_status_map()

	fixed = 0
	# `foreign` is the set of stages this doctype may NOT use: a Lead cannot sit on an
	# Opportunity-only stage, and an Opportunity cannot sit on a Lead-only one.
	plans = (
		("Lead", "custom_stage_1", "custom_lead_status", "New Lead", opp_only),
		(
			"Opportunity",
			"sales_stage",
			"custom_opportunity_status",
			"Requirement Gathering / Needs Assessment",
			lead_only,
		),
	)

	for doctype, stage_field, status_field, fallback_stage, foreign_stages in plans:
		if not frappe.db.has_column(doctype, stage_field):
			continue
		rows = frappe.get_all(
			doctype,
			fields=["name", stage_field, status_field],
			limit_page_length=0,
		)
		for row in rows:
			changes = {}
			stage = row.get(stage_field)
			if stage in foreign_stages and frappe.db.exists(STAGE_DOCTYPE, fallback_stage):
				# A Lead cannot sit on an Opportunity-only stage, and vice versa.
				stage = fallback_stage
				changes[stage_field] = fallback_stage

			if stage:
				permitted = allowed.get(stage) or []
				status = row.get(status_field)
				if permitted and status not in permitted:
					changes[status_field] = default.get(stage) or permitted[0]
			if changes:
				frappe.db.set_value(doctype, row.name, changes, update_modified=False)
				fixed += 1
	return fixed


def _stage_status_map() -> tuple[dict, dict]:
	"""`{stage: [allowed statuses]}` and `{stage: default status}`."""
	rows = frappe.get_all(
		CHILD_DOCTYPE,
		fields=["parent", "status", "is_default"],
		filters={"parenttype": STAGE_DOCTYPE},
		limit_page_length=0,
		order_by="idx asc",
	)
	allowed: dict = {}
	default: dict = {}
	for row in rows:
		allowed.setdefault(row.parent, []).append(row.status)
		if row.is_default:
			default[row.parent] = row.status
	for stage, statuses in allowed.items():
		default.setdefault(stage, statuses[0])
	return allowed, default


# ─── The two transaction fields ───────────────────────────────────────────────


def _switch_status_fields() -> int:
	"""Turn the two Select fields into Links to CRM Status. Returns how many changed.

	Frappe's own ``CustomField.validate`` refuses this transition ("cannot be changed
	from Select to Link") and deleting the field would drop the column with the data in
	it. Select and Link are both ``varchar(140)``, so the stored values stay exactly
	where they are and only the definition moves — which is what this writes.
	"""
	changed = 0
	for doctype, fieldname, label in STATUS_FIELDS:
		cf_name = frappe.db.get_value("Custom Field", {"dt": doctype, "fieldname": fieldname})
		if not cf_name:
			continue

		current = frappe.db.get_value(
			"Custom Field", cf_name, ["fieldtype", "options", "label"], as_dict=True
		) or {}
		if (
			current.get("fieldtype") == "Link"
			and current.get("options") == STATUS_DOCTYPE
			and current.get("label") == label
		):
			continue

		frappe.db.set_value(
			"Custom Field",
			cf_name,
			{
				"fieldtype": "Link",
				"options": STATUS_DOCTYPE,
				"label": label,
				"module": MODULE,
			},
			update_modified=False,
		)
		frappe.clear_cache(doctype=doctype)
		changed += 1
	return changed
