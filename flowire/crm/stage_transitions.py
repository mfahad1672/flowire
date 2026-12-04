"""Stage-transition policy, from the CRM Stage Rules workbook.

The only moves a record may make:

    * **Forward**, one stage at a time — never two.
    * **Back**, one stage at a time, so a stage picked by mistake can be undone; the move
      is recorded in the same stage history as a forward one. A step back into Bid
      Preparation is the workbook's Retender and stays a Sales Manager move.
    * **Exit** to ``On Hold`` (anyone who sells), ``Disqualified`` / ``Lost`` (Sales
      Manager). Entering an exit remembers the stage it came from so the record can be
      reopened there.
    * **Retender** back to Bid Preparation (Sales Manager) from any post-submission
      opportunity stage, and from Lost.
    * **Reopen** from On Hold (owner), Disqualified (Sales Manager), and from the
      awarded stage (System Manager, and only while no Sales Order is submitted).

Everything is derived from the masters (``Sales Stage.custom_sequence``,
``custom_category`` and the status type of each stage's default status), so renaming a
stage never needs a code change. When the masters are not seeded — or a stage is
unknown to them — the policy returns ``None`` and the save is not blocked; a missing
master must never lock a site out of its own records.
"""

import frappe
from frappe.utils import flt, now_datetime

from flowire.crm import pipeline_rules

STAGE_FIELDS = {"Lead": "custom_stage_1", "Opportunity": "sales_stage"}
PREVIOUS_FIELD = "custom_previous_stage"
HISTORY_FIELD = "custom_stage_history"
EXIT_REASON_FIELD = "custom_exit_reason"
EXIT_REMARKS_FIELD = "custom_exit_remarks"
REASON_DOCTYPE = "CRM Reason"

# The deal's terms stop moving once it is Won. A System Manager reopening the record is
# the only exception (rule 7 of the workbook).
WON_LOCKED_FIELDS = (
	"opportunity_from",
	"party_name",
	"opportunity_amount",
	"currency",
	"expected_closing",
)

# CRM Stage Rules workbook, sheet "Gate Requirements".
GATE_REQUIREMENTS = {
	"Lead": (
		("custom_rfp_ref_no", "RFP Reference No."),
		("custom_rfp_issue_date", "RFP Issue Date"),
		("custom_submission_deadline", "Submission Deadline"),
	),
	"Opportunity": (
		("custom_po_no", "PO / Contract No."),
		("custom_po_date", "PO Date"),
		("custom_po_value", "PO Value"),
		("custom_po_attachment", "PO Attachment"),
		("custom_final_quotation", "Final Quotation"),
		("custom_won_approved_by", "Won Approved By"),
	),
}

# Roles from the workbook. Administrator/System Manager imply every permission.
SELLER_ROLES = {"Sales User", "Sales Manager", "System Manager", "Administrator"}
MANAGER_ROLES = {"Sales Manager", "System Manager", "Administrator"}
ADMIN_ROLES = {"System Manager", "Administrator"}


# ─── Reading the master ───────────────────────────────────────────────────────


def _exit_kind(status: str | None) -> str | None:
	"""`hold` / `terminal` / `awarded` / `completed` for an exit stage, else None."""
	kind = (pipeline_rules.status_types().get(status or "") or "").lower()
	return {
		"temporarily inactive": "hold",
		"terminal": "terminal",
		"awarded": "awarded",
		"completed": "completed",
	}.get(kind)


def _stage_rows(doctype: str) -> list[dict]:
	"""Active stages for this doctype, in process order, with their exit kind.

	Cached per request: the form config asks for the transitions of every stage, and
	each row otherwise costs a master lookup plus its child rows.
	"""
	cache = getattr(frappe.local, "_flowire_stage_rows", None)
	if cache is None:
		cache = {}
		frappe.local._flowire_stage_rows = cache
	if doctype in cache:
		return cache[doctype]

	rows = []
	for row in pipeline_rules.stage_for_scope(doctype):
		config = pipeline_rules.stage_config(row["name"])
		rows.append(
			{
				"name": row["name"],
				"sequence": row.get("custom_sequence") or 0,
				"kind": _exit_kind(config.get("default")),
			}
		)
	rows.sort(key=lambda item: (item["sequence"], item["name"]))
	cache[doctype] = rows
	return rows


def _split(rows: list[dict]) -> tuple[list[dict], dict[str, dict]]:
	"""Process stages (including the two gates) and the three side exits."""
	side = ("hold", "terminal")
	flow = [row for row in rows if row["kind"] not in side]
	exits = {row["name"]: row for row in rows if row["kind"] in side}
	return flow, exits


def _exit_by_status_applies(rows: list[dict], applies_to: str) -> dict | None:
	"""The terminal stage whose default status applies only to ``applies_to``."""
	for row in rows:
		if row["kind"] != "terminal":
			continue
		status = pipeline_rules.default_status(row["name"])
		if _status_applies(status) == applies_to:
			return row
	return None


def _status_applies(status: str | None) -> str | None:
	cache = getattr(frappe.local, "_flowire_status_applies", None)
	if cache is None:
		cache = {}
		frappe.local._flowire_status_applies = cache
	if status not in cache:
		cache[status] = frappe.db.get_value(
			pipeline_rules.STATUS_DOCTYPE, status or "", "applies_to"
		)
	return cache[status]


def _first_by_kind(rows: list[dict], kind: str) -> dict | None:
	return next((row for row in rows if row["kind"] == kind), None)


def _gate(flow: list[dict], name: str) -> bool:
	"""Whether entering ``name`` is a gate the workbook reserves for Sales Manager."""
	row = next((item for item in flow if item["name"] == name), None)
	return bool(row and row["kind"] in ("awarded", "completed"))


# ─── Roles ────────────────────────────────────────────────────────────────────


def _roles() -> set[str]:
	return set(frappe.get_roles())


def _is_seller(roles: set[str]) -> bool:
	return bool(roles & SELLER_ROLES)


def _is_manager(roles: set[str]) -> bool:
	return bool(roles & MANAGER_ROLES)


def _is_admin(roles: set[str]) -> bool:
	return bool(roles & ADMIN_ROLES)


def _submitted_order(opportunity: str) -> bool:
	"""A submitted Sales Order is the contract — it freezes the Won stage."""
	if not opportunity:
		return False
	try:
		return bool(frappe.db.exists("Sales Order", {"opportunity": opportunity, "docstatus": 1}))
	except Exception:
		return False


# ─── The matrix ───────────────────────────────────────────────────────────────


def _step_back(doctype: str, flow: list[dict], position: int, roles: set[str]) -> str | None:
	"""The one stage behind ``position``, or None on the first stage.

	Going back into the first stage is the workbook's Retender, which a Sales Manager owns,
	so a seller does not reach it by stepping backwards.
	"""
	if position < 1:
		return None
	target = flow[position - 1]["name"]
	if doctype == "Opportunity" and target == flow[0]["name"] and not _is_manager(roles):
		return None
	return target


def _exit_targets(doctype: str, exits: dict[str, dict], roles: set[str]) -> list[str]:
	rows = list(exits.values())
	targets = []
	hold = _first_by_kind(rows, "hold")
	if hold and _is_seller(roles):
		targets.append(hold["name"])
	disqualified = _exit_by_status_applies(rows, "Both")
	# On a Lead, Disqualified is a seller-level exit; on a deal it needs a manager.
	if disqualified and (_is_manager(roles) if doctype != "Lead" else _is_seller(roles)):
		targets.append(disqualified["name"])
	# Lost is an Opportunity-only stage, so a Lead never offers it.
	lost = _exit_by_status_applies(rows, "Opportunity")
	if lost and doctype == "Opportunity" and _is_manager(roles):
		targets.append(lost["name"])
	return targets


def allowed_targets(
	doctype: str,
	stage: str | None,
	roles: set[str] | None = None,
	previous_stage: str | None = None,
	record: str | None = None,
) -> list[str] | None:
	"""Stages this record may move to. ``None`` means "no policy — do not block"."""
	if not stage or not pipeline_rules.pipeline_is_configured():
		return None

	rows = _stage_rows(doctype)
	by_name = {row["name"]: row for row in rows}
	if stage not in by_name:
		return None

	roles = roles or _roles()
	flow, exits = _split(rows)
	info = by_name[stage]

	if info["kind"] == "completed":
		return []

	if info["kind"] in ("hold", "terminal"):
		if info["kind"] == "terminal":
			lost = _exit_by_status_applies(list(exits.values()), "Opportunity")
			if lost and lost["name"] == stage:
				# Lost is re-tendered, not resumed: the workbook sends it to Bid Preparation.
				return [flow[0]["name"]] if flow and _is_manager(roles) else []
		if not previous_stage or previous_stage not in by_name:
			return []
		if by_name[previous_stage]["kind"] in ("hold", "terminal"):
			return []
		if info["kind"] == "hold" and _is_seller(roles):
			return [previous_stage]
		if info["kind"] == "terminal" and _is_manager(roles):
			return [previous_stage]
		return []

	position = next((index for index, row in enumerate(flow) if row["name"] == stage), -1)
	later = flow[position + 1 :] if position >= 0 else []
	# One stage each way: the stage after this one, plus the one before it, so a stage
	# picked by mistake can be undone in the same form.
	targets = [row["name"] for row in later[:1]]
	# The two gates (Contract / PO Awarded, PG / EM Released) are Sales Manager moves.
	targets = [name for name in targets if _is_manager(roles) or not _gate(flow, name)]

	if _is_seller(roles) and info["kind"] not in ("awarded", "completed"):
		back = _step_back(doctype, flow, position, roles)
		if back:
			targets.append(back)

	if info["kind"] == "awarded" and _is_admin(roles):
		if previous_stage and not _submitted_order(record or ""):
			targets.append(previous_stage)

	if doctype == "Opportunity" and position >= 1 and _is_manager(roles) and info["kind"] != "awarded":
		targets.append(flow[0]["name"])  # Retender: back to Bid Preparation

	targets.extend(_exit_targets(doctype, exits, roles))
	return [name for name in dict.fromkeys(targets) if name]


def describe_block(
	doctype: str,
	stage: str | None,
	desired: str | None,
	previous_stage: str | None = None,
	record: str | None = None,
) -> str:
	"""The refusal message, naming what the current stage actually allows."""
	targets = (
		allowed_targets(doctype, stage, previous_stage=previous_stage, record=record) or []
	)
	allowed = ", ".join(targets) if targets else "nothing"
	return (
		f"'{desired}' is not reachable from '{stage}'. "
		f"Moves allowed now: {allowed}. Stage changes move one stage at a time; a step "
		"back is allowed, and exits, Retender and reopens follow the CRM Stage Rules."
	)


# ─── The hook ─────────────────────────────────────────────────────────────────


def validate_stage_transition(doc, method=None):
	"""``Lead`` / ``Opportunity`` validate: only the moves in the matrix are allowed."""
	doctype = doc.doctype
	stage_field = STAGE_FIELDS.get(doctype)
	if not stage_field or doc.is_new():
		return

	saved_stage = frappe.db.get_value(doctype, doc.name, stage_field)
	_validate_won_lock(doc, doctype, saved_stage)

	new_stage = doc.get(stage_field)
	if not saved_stage or not new_stage or saved_stage == new_stage:
		return

	previous_stage = None
	if frappe.db.has_column(doctype, PREVIOUS_FIELD):
		previous_stage = doc.get(PREVIOUS_FIELD) or frappe.db.get_value(
			doctype, doc.name, PREVIOUS_FIELD
		)
	targets = allowed_targets(
		doctype,
		saved_stage,
		previous_stage=previous_stage,
		record=doc.name,
	)
	if targets is None:
		return

	if new_stage not in targets:
		frappe.throw(
			describe_block(
				doctype, saved_stage, new_stage, previous_stage=previous_stage, record=doc.name
			),
			frappe.ValidationError,
		)

	_remember_stage(doc, doctype, saved_stage, new_stage)
	_validate_exit_reason(doc, doctype, saved_stage, new_stage)
	_validate_gate_requirements(doc, doctype, new_stage)
	_append_history(doc, saved_stage, new_stage)


def _validate_won_lock(doc, doctype: str, saved_stage: str | None):
	"""A Won opportunity's terms are frozen; only a System Manager may reopen it."""
	if doctype != "Opportunity" or not saved_stage:
		return
	if not pipeline_rules.is_awarded_stage(saved_stage):
		return
	if _is_admin(_roles()):
		return

	fields = [name for name in WON_LOCKED_FIELDS if doc.meta.has_field(name)]
	if not fields:
		return
	saved = frappe.db.get_value("Opportunity", doc.name, fields, as_dict=True) or {}
	changed = [name for name in fields if doc.get(name) != saved.get(name)]
	if changed:
		frappe.throw(
			"This opportunity is Won and read-only. Ask a System Manager to reopen it "
			f"before changing {', '.join(changed)}.",
			frappe.ValidationError,
		)


def _append_history(doc, saved_stage: str, new_stage: str):
	"""Rule 8: one row per move, written in the same save that makes it."""
	if not doc.meta.has_field(HISTORY_FIELD):
		return
	reason = doc.get(EXIT_REASON_FIELD) if doc.meta.has_field(EXIT_REASON_FIELD) else None
	remarks = doc.get(EXIT_REMARKS_FIELD) if doc.meta.has_field(EXIT_REMARKS_FIELD) else None
	doc.append(
		HISTORY_FIELD,
		{
			"from_stage": saved_stage,
			"to_stage": new_stage,
			"changed_by": frappe.session.user,
			"changed_on": now_datetime(),
			"reason": reason,
			"remarks": remarks,
		},
	)


def _filled(value) -> bool:
	if value is None:
		return False
	if isinstance(value, str):
		return bool(value.strip())
	if isinstance(value, (int, float)):
		return value > 0
	return bool(value)


def _validate_gate_requirements(doc, doctype: str, new_stage: str):
	"""Entering a gate stage blocks the save until its requirements are filled.

	Only checked on the move into the gate, so records that were already sitting on one
	before these fields existed remain editable. A requirement whose field is not on the
	doctype (an older site that has not migrated yet) is skipped rather than failing.
	"""
	if not pipeline_rules.stage_config(new_stage).get("is_gate"):
		return

	requirements = [
		(field, label)
		for field, label in GATE_REQUIREMENTS.get(doctype, ())
		if doc.meta.has_field(field)
	]
	missing = [label for field, label in requirements if not _filled(doc.get(field))]
	problems = []
	if missing:
		problems.append(f"fill {', '.join(missing)}")
	problems.extend(_gate_cross_checks(doc, doctype))

	if problems:
		detail = "; ".join(problems)
		# Labels such as "PO / Contract No." already end in a stop.
		frappe.throw(
			f"'{new_stage}' is a gate. Before saving, {detail}{'' if detail.endswith('.') else '.'}",
			frappe.ValidationError,
		)


def _gate_cross_checks(doc, doctype: str) -> list[str]:
	problems = []
	if doctype == "Lead":
		issue = doc.get("custom_rfp_issue_date")
		deadline = doc.get("custom_submission_deadline")
		if issue and deadline and str(deadline) < str(issue):
			problems.append("set the Submission Deadline on or after the RFP Issue Date")
		reference = (doc.get("custom_rfp_ref_no") or "").strip() if doc.meta.has_field("custom_rfp_ref_no") else ""
		if reference:
			clash = frappe.db.exists(
				"Lead", {"custom_rfp_ref_no": reference, "name": ["!=", doc.name]}
			)
			if clash:
				problems.append(f"use an RFP Reference No. not already on {clash}")
	if doctype == "Opportunity":
		value = doc.get("custom_po_value")
		if doc.meta.has_field("custom_po_value") and value is not None and flt(value) <= 0:
			problems.append("set a PO Value above zero")
		approver = doc.get("custom_won_approved_by")
		if approver:
			roles = set(frappe.get_roles(approver))
			if not roles & MANAGER_ROLES:
				problems.append(f"name a Sales Manager as Won Approved By ({approver} is not one)")
	return problems


def _validate_exit_reason(doc, doctype: str, saved_stage: str, new_stage: str):
	"""An exit needs a reason from the Reason Master; leaving one clears it.

	Only checked when the stage actually changes into an exit, so a record that was
	parked before this rule existed can still be edited.
	"""
	if not doc.meta.has_field(EXIT_REASON_FIELD):
		return

	rows = {row["name"]: row for row in _stage_rows(doctype)}
	new_kind = (rows.get(new_stage) or {}).get("kind")
	saved_kind = (rows.get(saved_stage) or {}).get("kind")

	if new_kind not in ("hold", "terminal"):
		if saved_kind in ("hold", "terminal"):
			doc.set(EXIT_REASON_FIELD, None)
			if doc.meta.has_field(EXIT_REMARKS_FIELD):
				doc.set(EXIT_REMARKS_FIELD, None)
		return

	reason = (doc.get(EXIT_REASON_FIELD) or "").strip()
	status = pipeline_rules.default_status(new_stage)
	if not reason:
		frappe.throw(
			f"Pick a reason for '{new_stage}'. Every exit records why it left the pipeline.",
			frappe.ValidationError,
		)

	row = frappe.db.get_value(
		REASON_DOCTYPE, reason, ["applies_to_status", "applies_to"], as_dict=True
	)
	if not row:
		frappe.throw(f"'{reason}' is not a CRM Reason.", frappe.ValidationError)
	if row.applies_to_status != status:
		frappe.throw(
			f"'{reason}' is recorded against {row.applies_to_status}, not {status}.",
			frappe.ValidationError,
		)
	if (row.applies_to or "Both") not in (doctype, "Both"):
		frappe.throw(
			f"'{reason}' applies to {row.applies_to} records, not {doctype}.",
			frappe.ValidationError,
		)


def _remember_stage(doc, doctype: str, saved_stage: str, new_stage: str):
	"""Keep ``custom_previous_stage`` so an exit can be reopened where it was.

	The awarded stage is remembered too: the workbook lets a System Manager reopen Won,
	and that reopen target is the stage the deal was won from.
	"""
	if not doc.meta.has_field(PREVIOUS_FIELD):
		return
	rows = {row["name"]: row for row in _stage_rows(doctype)}
	leaving_flow = not (rows.get(saved_stage) or {}).get("kind")
	entering_exit = (rows.get(new_stage) or {}).get("kind") in ("hold", "terminal", "awarded")
	if entering_exit and leaving_flow:
		doc.set(PREVIOUS_FIELD, saved_stage)
	elif not entering_exit:
		doc.set(PREVIOUS_FIELD, None)
