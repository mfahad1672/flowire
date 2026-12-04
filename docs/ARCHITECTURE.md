# Architecture — Flowire

The machine-readable design is `architecture/model.yaml`; the scenarios are in
`architecture/flows/`; the desk contract is `architecture/contracts/desk-api.md`.
This page explains them — it does not replace them.

## Shape

Flowire is **a Frappe app, not a service**. It has no process, port or database of
its own: it is installed into a bench that already runs ERPNext, and it speaks to
ERPNext through hooks and to MariaDB through Frappe's ORM. That is why the model
has one built element (`flowire`) and four reused ones.

| Element | Kind | Decision | Why |
|---|---|---|---|
| `edge` | reverse-proxy (nginx) | reuse | the bench already fronts every site with nginx |
| `flowire` | service (Frappe app) | build | the customizations are the product |
| `erpnext` | external (host app + framework) | integrate | doctypes, permissions, transactions already exist there |
| `db` | database (MariaDB) | reuse | one site database per bench |
| `cache` | cache (Redis) | reuse | Frappe cache, RQ queue, socketio |

A separate service would have meant re-implementing permissions, transactions and
the desk — and a distributed transaction between it and ERPNext's ledger.

## Flows

- `lead-stage-transition` — one stage at a time each way, exit reason, one history row per move.
- `sales-order-to-guarantee` — Won gate + PO-value guard, then project and draft
  guarantee creation, idempotent on retry.

Both enter through nginx and are enforced inside `validate()`/`on_submit`, so a
REST caller and the desk form get identical rules.

## Decisions worth knowing

1. **Rules live in the app, not in Server Scripts.** The original site had them as
   Server Scripts (database rows, which cannot ship). They were ported into
   `doc_events` so a fresh site gets them with `install-app`.
2. **Customizations ship as fixtures, not hand-made Desk changes**, filtered by
   `module` (Custom Field / Property Setter) and `parent` (Custom DocPerm) — see
   the three rules at the top of `flowire/hooks.py`.
3. **Four fields are created per site, not shipped as fixtures**
   (`VERSION_DEPENDENT_FIELDS`): ERPNext v15 has them natively and v16 does not, so
   a fixture would add a duplicate column on v15.
4. **The app declares itself on the desk** — `add_to_apps_screen` plus a public
   workspace, because Frappe silently omits installed apps that declare neither.
5. **Hooks are defensive**: a field or doctype a site has not migrated is skipped,
   so an older site degrades instead of failing.

## Environments

| Env | Topology | Platform | Provision |
|---|---|---|---|
| dev | compose | `frappe/bench` image on the developer machine | manual |
| prod | vm | Ubuntu VM `Vm-gen-01` — bench under systemd, nginx in front | manual, approval required |

Pinned versions live in `deploy/versions.lock`; the runbook and its incidents are
in `docs/deploy/verp-vm.md`.

## Security posture (as built, 2026-12-03)

- **Auth**: Frappe session login; the app tile and workspace are role-gated by
  `flowire.check_app_permission()`; doctype access from permissions + Custom
  DocPerm fixtures.
- **Secrets**: `site_config.json` on the bench host (DB password, encryption key).
  No vault in use — this is the one open deviation the design check reports.
- **TLS**: the Next.js frontend is HTTPS; the ERP endpoint is served over plain
  HTTP on `4.193.107.21:8085`. Recorded as `tls: false` in the model rather than
  claimed away.
- **Backups**: `bench backup --with-files` on a 6-hour cron.

## Open items

1. Put the bench behind TLS (certificate + nginx `listen 443`), then set
   `security.tls` accordingly.
2. Move `site_config.json` secrets to a vault and reference them at boot.
3. Run `flowire/tests/` on a v15 test site and record the result in
   `docs/QA-REPORT.md`; the deploy checks so far are in `docs/deploy/verp-vm.md`.
