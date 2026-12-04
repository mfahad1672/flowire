# Spec — `flowire` (the app)

Low-level design of the element `flowire` in `architecture/model.yaml`. It is a
Frappe app that extends ERPNext; it ships no server of its own.

## Responsibilities

1. **CRM pipeline rules** — Lead/Opportunity stage and status rules, one stage at a time
   transitions, exit reasons, per-move history (`flowire/crm/`).
2. **Sales-order guards** — a contract needs a Won opportunity and must fit the
   PO value; submitting creates the project and a draft PG guarantee.
3. **Project costing** — stored cost fields on Project, refreshed by the
   transactions that change them (Timesheet, PO/PI, Payment Entry, Expense Claim).
4. **Site setup** — notifications, email templates, schema fields and pipeline
   seeding, replayed on every migrate (`flowire/setup/`).
5. **Identity on the desk** — the app tile + workspace (`add_to_apps_screen`,
   `flowire/flowire/workspace/flowire/flowire.json`).

## Components

| Component | Source | Job |
|---|---|---|
| CRM rules | `flowire/crm/` | pipeline, transitions, sharing, guarantees, notification settings |
| Project costing | `flowire/flowire/project_costing.py` | cost aggregation and attribution |
| Doctypes | `flowire/flowire/*/doctype/` | Guarantee, Company Bidder, EM Banks, CRM Status/Reason/Stage Status/Stage History, Lead Source, Project Cost Estimate, Resource Allocation, Employee Cost Rate |
| Setup | `flowire/setup/` | install/migrate hooks, notifications, schema fields, pipeline seed |
| Workspace + logo | `flowire/flowire/workspace/`, `flowire/public/images/` | desk tile and landing page |

## Data model

- **Extends** ERPNext: `Lead`, `Opportunity`, `Sales Order`, `Project`,
  `Timesheet`, `Sales/Purchase Invoice`, `Purchase Order`, `Payment Entry`,
  `Expense Claim`, `ToDo`, `Communication`.
- **Owns**: `Guarantee` (against a Sales Order, a percentage of contract value),
  `Company Bidder`, `EM Banks`, `CRM Status`, `CRM Reason`, `CRM Stage Status`,
  `CRM Stage History` (child table of history rows), `Lead Source`,
  `Project Cost Estimate`, `Resource Allocation`, `Employee Cost Rate`.
- Custom fields travel as fixtures except the four `VERSION_DEPENDENT_FIELDS`,
  which `flowire.setup.schema` creates per site (v15 has them natively, v16 does
  not) — both lists must stay in step (`hooks.py`).

## Hooks (the contract with ERPNext)

See `flowire/hooks.py`: `doc_events` for Lead, Opportunity, Sales Order,
Timesheet, Purchase/Payment documents, Expense Claim, Project, ToDo,
Notification Settings; `after_install` / `after_migrate` → `flowire.setup.install`;
`add_to_apps_screen` → `/app/flowire`, gated by `flowire.check_app_permission`.

## Configuration

No environment file. Per-site configuration lives in `site_config.json`
(secrets: DB password, `encryption_key`) and in `flowire_*` keys where a site
overrides behaviour (e.g. the frontend URL used by notifications).
`required_apps = ["erpnext"]`; Frappe `>=15,<17` (`pyproject.toml`).

## Errors

Every rule raises `frappe.ValidationError` through `frappe.throw`, so the desk
shows the message on the field and the REST envelope is `417` with
`_server_messages` (see `architecture/contracts/desk-api.md`). Hooks are
defensive on purpose: a field or doctype a site has not migrated yet is skipped
(`has_column` / `meta.has_field`), so an older site degrades instead of failing.

## Testing

`flowire/tests/` holds the domain tests (ownership, project costing, executive
dashboard, pipeline). They run on a Frappe v15 test site; there is no local
bench in this repo, so the deploy-time checks are the ones recorded in
`docs/deploy/verp-vm.md`.

## Deployment

A pinned bench (see `deploy/versions.lock`): fetch the exact commit, `bench
--site <site> migrate`, restart the bench service. Migrate is what creates the
workspace, the doctypes and the seeded pipeline — never a manual Desk change.
