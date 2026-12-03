"""Flowire CRM — Frappe hooks.

This app is installed on EVERY Flowire site. Anything a site needs in order to be
identical to the reference CRM must be declared here (as fixtures) or shipped as
code under this package. Nothing is created by hand through Desk and nothing is
created at runtime by the frontend.

Plan: ``docs/flowire-app-separation-plan.md`` in the flowire-crm repo (Track A).
"""

app_name = "flowire"
app_title = "Flowire"
app_publisher = "Netlogg"
app_description = "Flowire CRM customizations for ERPNext"
app_email = "dev@flowire.app"
app_license = "proprietary"

# The customizations extend ERPNext doctypes (Lead, Opportunity, Communication,
# ToDo), so erpnext must be installed first.
required_apps = ["erpnext"]

# ─── Apps screen ─────────────────────────────────────────────────────────────
#
# Without this hook the app is installed (and its doctypes work) but it never
# appears on the desk's Apps screen — Frappe only lists apps that declare one.
# The route is the app's public Workspace, shipped as
# `flowire/flowire/workspace/flowire/flowire.json`.
add_to_apps_screen = [
	{
		"name": app_name,
		"logo": "/assets/flowire/images/flowire-logo.svg",
		"title": app_title,
		"route": "/app/flowire",
		"has_permission": "flowire.check_app_permission",
		"sequence_id": 2,
	}
]

# ─── Fixtures ─────────────────────────────────────────────────────────────────
#
# The three rules below matter more than anything else in this file:
#
#   1. Filter Custom Field / Property Setter by `module` — NEVER by `dt` alone.
#      A `dt`-only filter would capture a customization a *site* created from the
#      UI (see AddCustomFieldDialog / useCreateCustomField) and then push it into
#      every other site.
#
#   2. Filter Custom DocPerm by `parent` — NEVER by `role`. Frappe ignores a
#      doctype's standard permissions as soon as it has a single Custom DocPerm
#      row, so a role-filtered export revokes access from every role it omits.
#
#   3. The four fields in VERSION_DEPENDENT_FIELDS are app-owned but NOT fixtures:
#      ERPNext v15 ships them natively and v16 dropped them, so a fixture would add
#      a duplicate column on v15. `flowire.setup.schema` creates them instead, per
#      site, against what the doctype actually has. Keep the two lists in step.
#
# The Custom DocPerm parent list is the set from scripts/setup-erpnext.mjs
# (§1 #6 of the plan), extended with the three CRM doctypes that carry their own
# permissions on some sites (Prospect, Company Bidder, EM Banks — a site with none
# simply exports nothing for them). Confirm it against the audit output before the
# first `bench export-fixtures`, and extend it if the audit finds another parent.
VERSION_DEPENDENT_FIELDS = (
	"Lead-source",
	"Lead-campaign_name",
	"Opportunity-source",
	"Opportunity-campaign",
)

fixtures = [
	{
		"dt": "Custom Field",
		"filters": [
			["module", "=", "Flowire"],
			["name", "not in", VERSION_DEPENDENT_FIELDS],
		],
	},
	{"dt": "Property Setter", "filters": [["module", "=", "Flowire"]]},
	{
		"dt": "Custom DocPerm",
		"filters": [
			[
				"parent",
				"in",
				[
					"Lead",
					"Opportunity",
					"Communication",
					"ToDo",
					"Prospect",
					"Company Bidder",
					"EM Banks",
				],
			],
		],
	},
	# The option list behind Lead.source / Opportunity.source. The rows travel as a
	# fixture (`flowire/fixtures/lead_source.json`); the definition ships as a file in
	# `flowire/flowire/doctype/lead_source/`, so a fresh site gets both.
	{"dt": "Lead Source"},
]

# ─── Doc events ───────────────────────────────────────────────────────────────
#
# Ported from the Server Scripts that scripts/setup-erpnext.mjs created over the
# REST API. Server Scripts are database rows: they cannot ship from an app, so
# without this port a fresh site would have no assignment sharing at all.
#
# Event-name mapping used:
#   Server Script "After Insert"  -> after_insert
#   Server Script "After Save"    -> on_update
#   Server Script "Before Delete" -> on_trash
#
REFRESH_PROJECT_COSTS = "flowire.flowire.project_costing.refresh_projects_for"
PROJECT_ATTRIBUTION = "flowire.flowire.project_costing.fill_header_project"
# Opportunity → Sales Order → Project is the only supported chain. A project made before
# its order has no contract value, so submitting the order creates (or adopts) the project
# and links both records; the same hook then refreshes the stored cost fields.
PROJECT_FROM_SALES_ORDER = "flowire.flowire.project_costing.ensure_project_for_sales_order"
# A submitted order is the PO contract, so its Grand Total is the value the opportunity's
# guarantee percentage applies to. The guarantee is created as a draft: the sales person
# records the instrument and submits it, which is the approval.
PG_GUARANTEE_FROM_SALES_ORDER = "flowire.crm.guarantees.upsert_pg_from_sales_order"
CANCEL_PG_GUARANTEE = "flowire.crm.guarantees.cancel_pg_from_sales_order"

# WHEN THIS GOES LIVE, DISABLE THE MATCHING SERVER SCRIPTS IN THE SAME CHANGE.
# Both sides are idempotent (each checks DocShare first), so a brief overlap is
# survivable, but it does double work and pollutes the error log.
doc_events = {
	"Lead": {
		"validate": [
			"flowire.crm.pipeline_rules.validate_pipeline",
			"flowire.crm.stage_transitions.validate_stage_transition",
		],
		"on_update": "flowire.crm.sharing.share_with_owner",
	},
	"Opportunity": {
		# Stage decides status first, then the Won gate and the project lock, then the
		# transition matrix — the move itself is the last thing checked.
		"validate": [
			"flowire.crm.pipeline_rules.validate_pipeline",
			"flowire.crm.opportunity_flow.validate_opportunity_stage",
			"flowire.crm.stage_transitions.validate_stage_transition",
		],
		"on_update": "flowire.crm.sharing.share_with_owner",
	},
	"Timesheet": {
		"before_validate": "flowire.flowire.project_costing.apply_employee_cost_rates",
		"before_submit": "flowire.flowire.project_costing.validate_project_timesheet_rates",
		"on_submit": REFRESH_PROJECT_COSTS,
		"on_cancel": REFRESH_PROJECT_COSTS,
	},
	# Everything that can change a project's stored cost figures. ERPNext refreshes its own
	# aggregates on these same events; this keeps the Flowire fields in step.
	"Sales Order": {
		"validate": [
			# The CRM guards first: a contract needs a Won deal and must fit its PO.
			"flowire.crm.sales_order_guards.validate_sales_order_guards",
			PROJECT_ATTRIBUTION,
		],
		# Project first: the guarantee then records the project the order just created.
		"on_submit": [PROJECT_FROM_SALES_ORDER, PG_GUARANTEE_FROM_SALES_ORDER],
		"on_cancel": [REFRESH_PROJECT_COSTS, CANCEL_PG_GUARANTEE],
	},
	"Sales Invoice": {
		"validate": PROJECT_ATTRIBUTION,
		"on_submit": REFRESH_PROJECT_COSTS,
		"on_cancel": REFRESH_PROJECT_COSTS,
	},
	"Purchase Order": {"validate": PROJECT_ATTRIBUTION},
	"Purchase Invoice": {
		"validate": PROJECT_ATTRIBUTION,
		"on_submit": REFRESH_PROJECT_COSTS,
		"on_cancel": REFRESH_PROJECT_COSTS,
	},
	"Payment Entry": {
		"validate": "flowire.flowire.project_costing.derive_payment_project",
		"on_submit": REFRESH_PROJECT_COSTS,
		"on_cancel": REFRESH_PROJECT_COSTS,
	},
	"Expense Claim": {
		# The employee's allocation names the project their cost belongs to; the claim follows it.
		"validate": "flowire.flowire.project_costing.assign_expense_project",
		"on_submit": REFRESH_PROJECT_COSTS,
		"on_cancel": REFRESH_PROJECT_COSTS,
	},
	"Resource Allocation": {
		"on_update": REFRESH_PROJECT_COSTS,
		"on_trash": REFRESH_PROJECT_COSTS,
	},
	# Management cost is entered on the project itself; there is no transaction to hang the
	# refresh off, so the project's own save triggers it.
	"Project": {"on_update": "flowire.flowire.project_costing.refresh_management_cost"},
	"ToDo": {
		"after_insert": "flowire.crm.sharing.share_on_assignment",
		"on_update": "flowire.crm.sharing.unshare_on_cancel",
		"on_trash": "flowire.crm.sharing.unshare_on_delete",
	},
	"Notification Settings": {
		"before_insert": "flowire.crm.notification_settings.default_assignment_email_off",
	},
}

# ─── Install / migrate ────────────────────────────────────────────────────────
#
# The Notifications and Email Templates are replayed from the definitions in
# flowire/setup/data/ (captured from the reference site with
#   bench --site <reference> execute flowire.setup.notifications.capture
# ). Running it on every migrate keeps a site that was created before a
# notification was added from drifting.
after_install = "flowire.setup.install.after_install"
after_migrate = "flowire.setup.install.after_migrate"
