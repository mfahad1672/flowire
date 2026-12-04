"""The pipeline model: Book4's stages and statuses, and the link between them.

Three things live here, all idempotent so ``after_install`` and ``after_migrate`` can
re-run them on every site:

    CRM Status      8 rows. ``status_type`` is the only classification reports read.
    Sales Stage     The CRM Stage Rules workbook's 22 rows: 11 Lead stages (ending at the
                    RFP Issued conversion gate), 8 Opportunity stages (Bid Preparation →
                    PG / EM Released) and 3 exits (On Hold, Disqualified, Lost). Each is
                    ordered, categorised, and carries the status it sets.
    The link        ``Opportunity.custom_opportunity_status`` and ``Lead.custom_lead_status``
                    become Link fields to CRM Status instead of hand-typed Select lists,
                    so one vocabulary covers both doctypes.
    The moves       ``crm.stage_transitions`` validates one stage at a time in either
                    direction, the exits, Retender and the reopens, per role.

Why a Link and not a Select: a Select cannot say what a status *means*. That meaning —
Open, Transition, Temporarily Inactive, Terminal, Awarded, Completed — is what stops a
record being counted as both Open and Won at the same time.

The stage is the source of truth and the status follows it. The link is an allowed-pair
table rather than a single foreign key, so a stage can offer more than one status without
a schema change.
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

# CRM Stage Rules workbook, sheet "Stage Master": sequence, stage, category,
# default status, probability, any *additional* statuses the stage also allows.
#
# The split is deliberate: everything up to and including RFP Issued is a LEAD stage
# (RFP Issued is the conversion gate and sets the Transition status), and the deal
# becomes an Opportunity at Bid Preparation. The three exits sit at 90+ so they sort
# after the process and are never part of the forward walk.
STAGES = (
	(1, "New Lead", "Lead", "Lead Identified", 10, ()),
	(2, "Contact", "Lead", "Lead Identified", 15, ()),
	(3, "Discussion", "Lead", "Lead Identified", 20, ()),
	(4, "Requirement Gathering", "Lead", "Lead Identified", 25, ()),
	(5, "Technical Discussion", "Lead", "Lead Identified", 30, ()),
	(6, "Demo", "Lead", "Lead Identified", 35, ()),
	(7, "Pre-RFP", "Lead", "Lead Identified", 35, ()),
	(8, "PC-Stage", "Lead", "Lead Identified", 35, ()),
	(9, "Budgetary Proposal", "Lead", "Lead Identified", 40, ()),
	(10, "RFP Expected", "Lead", "Lead Identified", 40, ()),
	# Gate 1: the lead has converted; the opportunity is created at Bid Preparation.
	(11, "RFP Issued", "Lead", "Converted", 45, ()),
	(12, "Bid Preparation", "Opportunity", "In Progress", 50, ()),
	(13, "Bid Submitted", "Opportunity", "In Progress", 60, ()),
	(14, "Customer Evaluation / Follow-up", "Opportunity", "In Progress", 60, ()),
	(15, "Technical Evaluation", "Opportunity", "In Progress", 65, ()),
	(16, "Financial Evaluation", "Opportunity", "In Progress", 70, ()),
	(17, "Negotiation", "Opportunity", "In Progress", 80, ()),
	# Gate 2: choosing this stage *is* the win; a Sales Order may follow.
	(18, "Contract / PO Awarded", "Opportunity", "Won", 100, ()),
	(19, "PG / EM Released", "Opportunity", "Closed", 100, ()),
	(90, "On Hold", "Both", "On Hold", 0, ()),
	(91, "Disqualified", "Both", "Disqualified", 0, ()),
	(92, "Lost", "Opportunity", "Lost", 0, ()),
)

# Renamed since the previous revision, and the pre-CRM-Status names. Renaming the
# master keeps every record, comment and child row attached to the same stage.
STAGE_RENAME = {
	"PO Received": "Contract / PO Awarded",
	"Initial Contact": "Contact",
	"Initial Discussion": "Discussion",
	"Requirement Gathering / Needs Assessment": "Requirement Gathering",
	"Solution Design / Technical Discussion": "Technical Discussion",
	"Product Demo / POC": "Demo",
	"PC-I / PC-1 Stage": "PC-Stage",
	"RFP / Tender Expected": "RFP Expected",
	"Contract / PO awarded": "Contract / PO Awarded",
	"Cancelled-Customer permanently cancels requirement": "Disqualified",
	"Cancelled-Customer temporarily postpones requirement": "On Hold",
	"Lost-Competitor selected": "Lost",
}

# Retired, never deleted: existing rows keep resolving, and the transition engine reads
# only active stages. `Retender` became an action (back to Bid Preparation), not a stage.
STOCK_STAGES = (
	"Prospecting",
	"Qualification",
	"Needs Analysis",
	"Value Proposition",
	"Identifying Decision Makers",
	"Perception Analysis",
	"Proposal/Price Quote",
	"Negotiation/Review",
	"Retender",
)

REASON_DOCTYPE = "CRM Reason"

# CRM Stage Rules workbook, sheet "Reason Master". `Retender Announced` is filed against
# Lost because that is the exit a re-tender returns from (Lost → Bid Preparation).
REASONS = (
	(1, "Cancelled by Customer", "Disqualified", "Both"),
	(2, "Not Qualified / Out of Scope", "Disqualified", "Both"),
	(3, "Budget Not Available", "Disqualified", "Both"),
	(4, "Customer Postponed Requirement", "On Hold", "Both"),
	(5, "Awaiting Customer Decision", "On Hold", "Both"),
	(6, "Won by Competitor", "Lost", "Opportunity"),
	(7, "Price Not Competitive", "Lost", "Opportunity"),
	(8, "Technically Non-Compliant", "Lost", "Opportunity"),
	(9, "Retender Announced", "Lost", "Opportunity"),
)

# The exit form's two fields, on both transaction doctypes.
EXIT_FIELDS = (
	{
		"fieldname": "custom_exit_reason",
		"label": "Exit Reason",
		"fieldtype": "Link",
		"options": REASON_DOCTYPE,
		"description": "Required when moving to On Hold, Disqualified or Lost.",
	},
	{
		"fieldname": "custom_exit_remarks",
		"label": "Exit Remarks",
		"fieldtype": "Small Text",
		"description": "Anything the reason alone does not explain.",
	},
)

# The first active stage each record type falls back to when its stage is retired or
# belongs to the other type.
FIRST_STAGE = {"Lead": "New Lead", "Opportunity": "Bid Preparation"}

# Gate stages: entering one requires the gate fields below.
GATE_STAGES = ("RFP Issued", "Contract / PO Awarded")

# CRM Stage Rules workbook, sheet "Gate Requirements" — the fields that must be filled
# before a record may enter a gate stage.
GATE_FIELDS = {
	"Lead": (
		{"fieldname": "custom_rfp_ref_no", "label": "RFP Reference No.", "fieldtype": "Data", "insert_after": "custom_exit_remarks"},
		{"fieldname": "custom_rfp_issue_date", "label": "RFP Issue Date", "fieldtype": "Date", "insert_after": "custom_rfp_ref_no"},
		{"fieldname": "custom_submission_deadline", "label": "Submission Deadline", "fieldtype": "Date", "insert_after": "custom_rfp_issue_date"},
		{"fieldname": "custom_rfp_attachment", "label": "RFP Document", "fieldtype": "Attach", "insert_after": "custom_submission_deadline"},
		{"fieldname": "custom_requirement_summary", "label": "Requirement Summary", "fieldtype": "Small Text", "insert_after": "custom_rfp_attachment"},
	),
	"Opportunity": (
		{"fieldname": "custom_po_date", "label": "PO Date", "fieldtype": "Date", "insert_after": "custom_po_no"},
		{"fieldname": "custom_po_value", "label": "PO Value", "fieldtype": "Currency", "insert_after": "custom_po_date"},
		{"fieldname": "custom_po_attachment", "label": "PO Attachment", "fieldtype": "Attach", "insert_after": "custom_po_value"},
		{"fieldname": "custom_final_quotation", "label": "Final Quotation", "fieldtype": "Link", "options": "Quotation", "insert_after": "custom_po_attachment"},
		{"fieldname": "custom_won_approved_by", "label": "Won Approved By", "fieldtype": "Link", "options": "User", "insert_after": "custom_final_quotation"},
	),
}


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

# Remembers the stage an exit was taken from, so On Hold / Disqualified / Won can be
# reopened where they left off. Written by `crm.stage_transitions`.
PREVIOUS_STAGE_FIELDS = (
	("Lead", "custom_lead_status", "Lead Status"),
	("Opportunity", "custom_opportunity_status", "Opportunity Status"),
)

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
	{
		"fieldname": "custom_is_gate",
		"label": "Is Gate",
		"fieldtype": "Check",
		"default": "0",
		"insert_after": "custom_active",
		"description": "Entering this stage requires the gate fields to be filled.",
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
		"reasons": _seed_reasons(),
		"fields": _ensure_stage_fields()
		+ _ensure_previous_stage_fields()
		+ _ensure_history_field()
		+ _ensure_exit_fields()
		+ _ensure_gate_fields(),
		# Rename before seeding: the seeded attributes then land on the renamed docs.
		"renamed": _rename_stages(),
		"stages": _seed_stages(),
		"retired": _deactivate_unused_stages(),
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


def _ensure_previous_stage_fields() -> int:
	"""Add ``custom_previous_stage`` to Lead and Opportunity. Returns how many were made."""
	created = 0
	for doctype, status_field, _label in PREVIOUS_STAGE_FIELDS:
		if frappe.db.exists("Custom Field", {"dt": doctype, "fieldname": "custom_previous_stage"}):
			continue
		if not frappe.db.exists("DocType", doctype):
			continue
		create_custom_field(
			doctype,
			{
				"fieldname": "custom_previous_stage",
				"label": "Previous Stage",
				"fieldtype": "Link",
				"options": STAGE_DOCTYPE,
				"insert_after": status_field,
				"read_only": 1,
				"no_copy": 1,
				"module": MODULE,
				"description": "Stage this record left for On Hold / Disqualified; used to reopen it.",
			},
			is_system_generated=False,
		)
		created += 1
		frappe.clear_cache(doctype=doctype)
	return created


def _ensure_exit_fields() -> int:
	"""Add the exit reason / remarks fields to Lead and Opportunity."""
	created = 0
	for doctype, status_field, _label in PREVIOUS_STAGE_FIELDS:
		if not frappe.db.exists("DocType", doctype):
			continue
		for spec in EXIT_FIELDS:
			fieldname = spec["fieldname"]
			if frappe.db.exists("Custom Field", {"dt": doctype, "fieldname": fieldname}):
				continue
			create_custom_field(
				doctype,
				{**spec, "insert_after": status_field, "module": MODULE, "no_copy": 1},
				is_system_generated=False,
			)
			created += 1
			frappe.clear_cache(doctype=doctype)
	return created


def _ensure_history_field() -> int:
	"""Add the ``custom_stage_history`` table to Lead and Opportunity."""
	created = 0
	for doctype, _status_field, _label in PREVIOUS_STAGE_FIELDS:
		if not frappe.db.exists("DocType", doctype):
			continue
		if frappe.db.exists("Custom Field", {"dt": doctype, "fieldname": "custom_stage_history"}):
			continue
		create_custom_field(
			doctype,
			{
				"fieldname": "custom_stage_history",
				"label": "Stage History",
				"fieldtype": "Table",
				"options": "CRM Stage History",
				"insert_after": "custom_previous_stage",
				"read_only": 1,
				"no_copy": 1,
				"module": MODULE,
				"description": "Every stage move, with who made it and why.",
			},
			is_system_generated=False,
		)
		created += 1
		frappe.clear_cache(doctype=doctype)
	return created


def _ensure_gate_fields() -> int:
	"""Add the gate requirement fields to Lead and Opportunity."""
	created = 0
	for doctype, specs in GATE_FIELDS.items():
		if not frappe.db.exists("DocType", doctype):
			continue
		for spec in specs:
			fieldname = spec["fieldname"]
			if frappe.db.exists("Custom Field", {"dt": doctype, "fieldname": fieldname}):
				continue
			create_custom_field(
				doctype, {**spec, "module": MODULE}, is_system_generated=False
			)
			created += 1
			frappe.clear_cache(doctype=doctype)
	return created


def _seed_reasons() -> int:
	"""Insert/update the Reason Master rows. Returns how many were created."""
	if not frappe.db.exists("DocType", REASON_DOCTYPE):
		return 0

	created = 0
	for sequence, reason, status, applies_to in REASONS:
		if not frappe.db.exists(STATUS_DOCTYPE, status):
			continue
		values = {
			"applies_to_status": status,
			"applies_to": applies_to,
			"sequence": sequence,
			"active": 1,
		}
		if frappe.db.exists(REASON_DOCTYPE, reason):
			frappe.db.set_value(REASON_DOCTYPE, reason, values, update_modified=False)
			continue
		frappe.get_doc({"doctype": REASON_DOCTYPE, "reason": reason, **values}).insert(
			ignore_permissions=True
		)
		created += 1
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
			created += 1

		# The label follows the reference name: a renamed stage must not keep showing the
		# name it had before the workbook changed it.
		doc.stage_name = name
		doc.custom_sequence = sequence
		doc.custom_category = category
		doc.custom_probability = probability
		doc.custom_active = 1
		if doc.meta.has_field("custom_is_gate"):
			doc.custom_is_gate = 1 if name in GATE_STAGES else 0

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
	"""Retire ERPNext's stock stages and the stages the workbook replaced with actions."""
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


def _rename_stages() -> int:
	"""Rename/merge the stage docs, then point stored values at the new name.

	Renaming the master (rather than creating a new row and moving records) keeps each
	stage's child rows, its history and its creation date. ``sales_stage`` is a Link, so
	Frappe rewrites it; ``custom_stage_1`` may be a Data field on older sites, which is
	why the row update below runs unconditionally.
	"""
	renamed = 0
	for old, new in STAGE_RENAME.items():
		if old == new or not frappe.db.exists(STAGE_DOCTYPE, old):
			continue
		try:
			if old.lower() == new.lower() and old != new:
				# A case-only rename: MariaDB compares names case-insensitively, so
				# rename_doc would see `new` as already taken. Go through a temp name.
				temp = f"{new} (renaming)"
				frappe.rename_doc(STAGE_DOCTYPE, old, temp, force=True)
				frappe.rename_doc(STAGE_DOCTYPE, temp, new, force=True)
			else:
				frappe.rename_doc(
					STAGE_DOCTYPE,
					old,
					new,
					force=True,
					merge=frappe.db.exists(STAGE_DOCTYPE, new),
				)
			renamed += 1
		except Exception:
			frappe.log_error(
				f"[flowire] could not rename Sales Stage {old!r} → {new!r}",
				"pipeline.sync",
			)
		for doctype, field in (("Opportunity", "sales_stage"), ("Lead", "custom_stage_1")):
			if not frappe.db.has_column(doctype, field):
				continue
			frappe.db.sql(
				f"UPDATE `tab{doctype}` SET `{field}` = %s WHERE `{field}` = %s", (new, old)
			)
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
	"""Make every saved record agree with its stage: usable stage, allowed status.

	Runs after the rename, so a record inherited from the old model lands on a valid
	pair instead of being refused the next time somebody opens it. A stage is usable
	when it is active and belongs to this record type; the workload moved by the
	Lead/Opportunity re-split (an Opportunity sitting on an early Lead stage) is walked
	forward to the first stage of its own type.
	"""
	active = {
		row.name: (row.custom_category or "Both")
		for row in frappe.get_all(
			STAGE_DOCTYPE,
			filters={"custom_active": 1},
			fields=["name", "custom_category"],
			limit_page_length=0,
		)
	}
	allowed, default = _stage_status_map()

	fixed = 0
	plans = (
		("Lead", "Lead", "custom_stage_1", "custom_lead_status"),
		("Opportunity", "Opportunity", "sales_stage", "custom_opportunity_status"),
	)
	for doctype, scope, stage_field, status_field in plans:
		if not frappe.db.has_column(doctype, stage_field):
			continue
		fallback = _first_active_stage(active, scope)
		rows = frappe.get_all(
			doctype,
			fields=["name", stage_field, status_field],
			limit_page_length=0,
		)
		for row in rows:
			changes = {}
			stage = row.get(stage_field)
			category = active.get(stage)
			if stage and (category is None or category not in (scope, "Both")):
				# Retired, or a stage of the other record type.
				if fallback:
					stage = fallback
					changes[stage_field] = fallback

			if stage:
				permitted = allowed.get(stage) or []
				status = row.get(status_field)
				if permitted and status not in permitted:
					changes[status_field] = default.get(stage) or permitted[0]
			if changes:
				frappe.db.set_value(doctype, row.name, changes, update_modified=False)
				fixed += 1
	return fixed


def _first_active_stage(active: dict[str, str], scope: str) -> str | None:
	"""The seeded first stage for this record type, if it is active."""
	fallback = FIRST_STAGE.get(scope)
	if fallback and fallback in active:
		return fallback
	for name, category in active.items():
		if category in (scope, "Both"):
			return name
	return None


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
