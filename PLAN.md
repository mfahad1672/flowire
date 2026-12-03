# Plan — Flowire app

Tagged tasks the architecture view reads. `[x]` = built and checked, `[~]` = in
progress, `[ ]` = not started. Each task names what proves it.

## Foundations

- [x] [flowire] App skeleton, hooks, `required_apps=["erpnext"]` — proof: `flowire/hooks.py`, `bench --site verp list-apps`
- [x] [flowire] Fixture strategy for Custom Field / Property Setter / Custom DocPerm — proof: `flowire/hooks.py` + `docs/inventory.md`
- [x] [flowire] Setup hooks: install/migrate replay of notifications, templates, schema fields, pipeline seed — proof: `flowire/setup/`, migrate log 2026-12-03
- [x] [flowire] Desk identity: `add_to_apps_screen`, public workspace, logo — proof: `frappe.apps.get_apps` → flowire; `tabWorkspace` row (2026-12-03)

## CRM rules

- [x] [flowire] Pipeline + stage/status validation on Lead and Opportunity — proof: `flowire/crm/pipeline_rules.py`, `stage_transitions.py`
- [x] [flowire] Stage history (one row per move, forward-only, exit reason) — proof: `tabCRM Stage History` on verp
- [x] [flowire] Sales-order guards (Won gate, PO value) + project attribution — proof: `flowire/crm/sales_order_guards.py`, hooks
- [x] [flowire] PG guarantee created from a submitted Sales Order, cancelled with it — proof: `flowire/crm/guarantees.py`, `tabGuarantee`

## Project costing

- [x] [flowire] Cost fields on Project refreshed by Timesheet / PO / PI / Payment Entry / Expense Claim — proof: `flowire/flowire/project_costing.py`, hooks
- [x] [flowire] Project Cost Estimate, Resource Allocation, Employee Cost Rate doctypes — proof: `flowire/flowire/*/doctype/`, migrate on verp

## Hardening

- [ ] [flowire] Run `flowire/tests/` on a v15 test site and write `docs/QA-REPORT.md`
- [ ] [flowire] TLS in front of the bench (nginx 443 + certificate), then `security.tls: true`
- [ ] [flowire] Move `site_config.json` secrets into a vault

## Delivery

- [x] [flowire] Pinned deployment to `verp.netlogg.ai` (frappe 16.56.0 / erpnext 16.55.0 / flowire commit in `deploy/versions.lock`) — proof: `docs/deploy/verp-vm.md`
- [x] [flowire] Assets/desk verified after deploy (80/80 asset URLs 200, login styled, apps API) — proof: `docs/deploy/verp-vm.md`
