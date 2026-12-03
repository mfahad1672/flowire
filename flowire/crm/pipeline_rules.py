"""The rule that keeps stage and status in step, on both Lead and Opportunity.

One sentence: **the stage decides the status**. A stage declares which statuses it
allows (``CRM Stage Status``) and which one it sets by default, so a person can never
save a pair that cannot exist — "Won" on "Bid Preparation", or "Lead Identified" on a
deal that already has a PO.

``CRM Stage Status`` declares the statuses a stage allows and which one it sets, so a
person can never save a pair that cannot exist — "Won" on "Bid Preparation", or "Lead
Identified" on a deal that already has a PO.

The workbook maps every stage to exactly one status, so in practice the rule is "the
stage decides the status". The check stays "must be in the allowed list" (rather than
"must equal the default") so a stage may legitimately offer a choice — which is how the
exit stages and any future multi-status stage are expressed without a code change.

Everything here is defensive: a site that has not run ``setup.pipeline.sync`` yet has no
CRM Status doctype, and a missing table must never block a save.
"""

import frappe

STATUS_DOCTYPE = "CRM Status"
STAGE_DOCTYPE = "Sales Stage"
CHILD_DOCTYPE = "CRM Stage Status"

# Literal fallback for a site whose masters are not seeded yet.
AWARDED_STAGE_FALLBACK = "Contract / PO awarded"
# The pre-migration name: what the gate used before CRM Status existed.
LEGACY_AWARDED_STAGE = "PO Received"

STAGE_FIELDS = {"Lead": "custom_stage_1", "Opportunity": "sales_stage"}
STATUS_FIELDS = {
	"Lead": "custom_lead_status",
	"Opportunity": "custom_opportunity_status",
}
SCOPE = {"Lead": "Lead", "Opportunity": "Opportunity"}


def _ready() -> bool:
	return frappe.db.exists("DocType", STATUS_DOCTYPE) and frappe.db.exists(
		"DocType", CHILD_DOCTYPE
	)


def pipeline_is_configured() -> bool:
	"""True once ``setup.pipeline.sync`` has created the masters on this site."""
	return _ready() and bool(status_types())


def status_types() -> dict[str, str]:
	"""`{status: status type}` — the only classification reports are allowed to read."""
	if not frappe.db.exists("DocType", STATUS_DOCTYPE):
		return {}
	cached = getattr(frappe.local, "_flowire_status_types", None)
	if cached is None:
		cached = {
			row.name: row.status_type
			for row in frappe.get_all(
				STATUS_DOCTYPE, fields=["name", "status_type"], limit_page_length=0
			)
		}
		frappe.local._flowire_status_types = cached
	return cached


def statuses_of_type(*types: str) -> list[str]:
	"""Every status whose type is one of ``types`` — used to build report filters."""
	wanted = {value.lower() for value in types}
	return [name for name, kind in status_types().items() if (kind or "").lower() in wanted]


def stage_config(stage: str | None) -> dict:
	"""`{category, allowed: [...], default, active}` for one stage.

	Cached per request: the form config asks for every active stage, and each row costs a
	master lookup plus its child rows.
	"""
	if not stage or not frappe.db.exists(STAGE_DOCTYPE, stage):
		return {}

	cache = getattr(frappe.local, "_flowire_stage_config", None)
	if cache is None:
		cache = {}
		frappe.local._flowire_stage_config = cache
	if stage in cache:
		return cache[stage]

	row = frappe.db.get_value(
		STAGE_DOCTYPE,
		stage,
		fields_for_stage(),
		as_dict=True,
	) or {}
	allowed = frappe.get_all(
		CHILD_DOCTYPE,
		filters={"parent": stage, "parenttype": STAGE_DOCTYPE},
		fields=["status", "is_default"],
		order_by="idx asc",
		limit_page_length=0,
	)
	default = next((item.status for item in allowed if item.is_default), None)
	cache[stage] = {
		"category": row.get("custom_category"),
		"active": row.get("custom_active"),
		"sequence": row.get("custom_sequence"),
		"is_gate": bool(row.get("custom_is_gate")),
		"allowed": [item.status for item in allowed],
		"default": default or (allowed[0].status if allowed else None),
	}
	return cache[stage]


def fields_for_stage() -> list[str]:
	"""The stage columns this build knows about — ``custom_is_gate`` arrived later."""
	fields = ["custom_category", "custom_active", "custom_sequence"]
	if frappe.db.has_column(STAGE_DOCTYPE, "custom_is_gate"):
		fields.append("custom_is_gate")
	return fields


def allowed_statuses(stage: str | None) -> list[str]:
	return stage_config(stage).get("allowed") or []


def default_status(stage: str | None) -> str | None:
	return stage_config(stage).get("default")


def awarded_stage() -> str:
	"""The stage that means the contract is won.

	Resolved from the data (a stage whose default status has type ``Awarded``) rather
	than from a hard-coded label, so renaming the stage can never break project
	creation again.
	"""
	cached = getattr(frappe.local, "_flowire_awarded_stage", None)
	if cached:
		return cached

	resolved = AWARDED_STAGE_FALLBACK
	if _ready():
		awarded = set(statuses_of_type("Awarded"))
		if awarded:
			stages = frappe.get_all(
				STAGE_DOCTYPE,
				filters={"custom_active": 1},
				fields=["name"],
				order_by="custom_sequence asc",
				limit_page_length=0,
			)
			for stage in stages:
				if set(allowed_statuses(stage.name)) & awarded:
					resolved = stage.name
					break

	# Before the masters exist, the site still uses the old literal name.
	if not pipeline_is_configured() and frappe.db.exists(STAGE_DOCTYPE, LEGACY_AWARDED_STAGE):
		resolved = LEGACY_AWARDED_STAGE

	frappe.local._flowire_awarded_stage = resolved
	return resolved


def is_awarded_stage(stage: str | None) -> bool:
	"""Whether ``stage`` is the contract-awarded stage, under either model."""
	if not stage:
		return False
	if stage == awarded_stage():
		return True
	return not pipeline_is_configured() and stage == LEGACY_AWARDED_STAGE


def stage_for_scope(doctype: str) -> list[dict]:
	"""Active stages this doctype may use, in process order."""
	if not frappe.db.exists("DocType", STAGE_DOCTYPE):
		return []
	scope = SCOPE.get(doctype)
	filters = {"custom_active": 1}
	rows = frappe.get_all(
		STAGE_DOCTYPE,
		filters=filters,
		fields=["name", "stage_name", "custom_category", "custom_sequence", "custom_probability"],
		order_by="custom_sequence asc, name asc",
		limit_page_length=0,
	)
	if not scope:
		return rows
	return [row for row in rows if (row.custom_category or "Both") in (scope, "Both")]


@frappe.whitelist()
def get_pipeline_config(
	scope: str | None = None, doctype: str | None = None, name: str | None = None
) -> dict:
	"""Everything a form needs to draw the stage bar and derive the status.

	One call instead of three queries: the stages for this record type in process order,
	each with the statuses it allows and — for a saved record — the stages it may move to
	next, plus the status master itself (types and tones). Child tables cannot be listed
	through the generic resource API, which is why this exists rather than being assembled
	from the browser.

	``name`` is the record being edited. It is optional: without it the transitions are
	computed without a resume target, which is all a new record needs.
	"""
	# Local import: stage_transitions reads this module, so a module-level import cycles.
	from flowire.crm import stage_transitions

	doctype = doctype or ("Lead" if scope == "Lead" else "Opportunity")
	stages = stage_for_scope(doctype)
	statuses = []
	if frappe.db.exists("DocType", STATUS_DOCTYPE):
		statuses = frappe.get_all(
			STATUS_DOCTYPE,
			fields=["name", "status_type", "applies_to", "sequence", "tone"],
			order_by="sequence asc, name asc",
			limit_page_length=0,
		)

	roles = set(frappe.get_roles())
	previous_stage = None
	if name and doctype in stage_transitions.STAGE_FIELDS:
		if frappe.db.has_column(doctype, stage_transitions.PREVIOUS_FIELD):
			previous_stage = frappe.db.get_value(doctype, name, stage_transitions.PREVIOUS_FIELD)

	rows = []
	for stage in stages:
		config = stage_config(stage["name"])
		default_status = config.get("default")
		kind = (status_types().get(default_status or "") or "").lower()
		rows.append(
			{
				"name": stage["name"],
				"stage_name": stage.get("stage_name") or stage["name"],
				"category": stage.get("custom_category") or "Both",
				"sequence": stage.get("custom_sequence"),
				"probability": stage.get("custom_probability"),
				"allowed_statuses": config.get("allowed") or [],
				"default_status": default_status,
				"is_exit": kind
				in ("temporarily inactive", "terminal", "awarded", "completed"),
				"exit_kind": {
					"temporarily inactive": "hold",
					"terminal": "terminal",
					"awarded": "awarded",
					"completed": "completed",
				}.get(kind),
				"is_gate": bool(config.get("is_gate")),
				"allowed_next": stage_transitions.allowed_targets(
					doctype,
					stage["name"],
					roles,
					previous_stage=previous_stage,
					record=name,
				)
				or [],
			}
		)

	reasons = []
	if frappe.db.exists("DocType", "CRM Reason"):
		reasons = frappe.get_all(
			"CRM Reason",
			filters={"active": 1},
			fields=["name", "reason", "applies_to_status", "applies_to", "sequence"],
			order_by="sequence asc, reason asc",
			limit_page_length=0,
		)

	return {
		"scope": scope,
		"doctype": doctype,
		"stages": rows,
		"statuses": statuses,
		"reasons": reasons,
		"previous_stage": previous_stage,
		"awarded_stage": awarded_stage(),
		"configured": pipeline_is_configured(),
	}


def _article(word: str) -> str:
	return "an" if word[:1].lower() in "aeiou" else "a"


def validate_pipeline(doc, method=None):
	"""``Lead`` and ``Opportunity`` validate: the stage decides the status."""
	if not _ready():
		return

	doctype = doc.doctype
	stage_field = STAGE_FIELDS.get(doctype)
	status_field = STATUS_FIELDS.get(doctype)
	if not stage_field or not status_field:
		return

	stage = doc.get(stage_field)
	status = doc.get(status_field)
	if not stage and not status:
		# A record may not be born unclassified: the first stage for this type is the
		# default, and its status follows from it.
		if doc.is_new():
			first = stage_for_scope(doctype)
			if first:
				doc.set(stage_field, first[0]["name"])
				config = stage_config(first[0]["name"])
				if config.get("default"):
					doc.set(status_field, config["default"])
		return

	scope = SCOPE[doctype]

	# A status on its own still has to belong to this record type.
	if status and status not in status_types() and status_types():
		frappe.throw(
			f"'{status}' is not a valid {scope} status. Pick one from the CRM Status list.",
			frappe.ValidationError,
		)

	if status:
		applies_to = frappe.db.get_value(STATUS_DOCTYPE, status, "applies_to") or "Both"
		if applies_to not in (scope, "Both"):
			frappe.throw(
				f"'{status}' only applies to {_article(applies_to)} {applies_to}. "
				f"Choose {_article(scope)} {scope} status.",
				frappe.ValidationError,
			)

	if not stage:
		return

	config = stage_config(stage)
	if not config:
		return

	# A retired stage cannot be saved on. ERPNext still defaults `sales_stage` to
	# "Prospecting", which Book4 replaced, so a record that arrives on a retired stage is
	# moved to the first active one instead of failing or staying unclassified.
	if config.get("active") == 0:
		first = stage_for_scope(doctype)
		if first:
			stage = first[0]["name"]
			doc.set(stage_field, stage)
			config = stage_config(stage)
			if config.get("default"):
				doc.set(status_field, config["default"])
				status = config["default"]

	category = config.get("category") or "Both"
	if category not in (scope, "Both"):
		frappe.throw(
			f"'{stage}' is {_article(category)} {category} stage and cannot be used on "
			f"{_article(scope)} {scope}. Choose {_article(scope)} {scope} stage.",
			frappe.ValidationError,
		)

	permitted = config.get("allowed") or []
	if not permitted:
		return

	if not status:
		doc.set(status_field, config.get("default") or permitted[0])
		return

	if status in permitted:
		return

	# The stage was just changed: derive the status instead of refusing the save, so
	# moving the bar forward is one click rather than two.
	if doc.get_doc_before_save() and doc.get_doc_before_save().get(stage_field) != stage:
		doc.set(status_field, config.get("default") or permitted[0])
		return

	frappe.throw(
		f"'{status}' is not available at '{stage}'. Allowed here: "
		f"{', '.join(permitted)}.",
		frappe.ValidationError,
	)
