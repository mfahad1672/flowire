# Deploy runbook — `verp.netlogg.ai` (VM `Vm-gen-01`)

Deployed on **2026-12-03** from `~/frappe-bench-v16`. The bench hosts **two** sites
(`verp.netlogg.ai`, `flowirerp.netlogg.ai`) and one shared checkout per app — an app
version change is therefore bench-wide. Only `verp.netlogg.ai` was migrated.

Pins live in `deploy/versions.lock`. They were verified on the VM with
`bench version` and `git rev-parse HEAD`.

## What changed

| App | Before | After | Why |
|---|---|---|---|
| frappe | 16.56.0 `49789a1` | unchanged | already on target |
| erpnext | 16.54.0 `495380b` | **16.55.0 `8e10a34`** | match the reference bench |
| crm | 1.92.0 `638bf3d` | unchanged | already on target (not installed on this site) |
| hrms | 16.53.2 `ba5371c` | unchanged | already on target (not installed on this site) |
| flowire | f8131f7 `feat/guarantee-document` | **9093b39** same branch | 1 commit: CRM Stage Rules + Sales Order Guards |

`9093b39` adds `CRM Reason` and `CRM Stage History` doctypes, `stage_transitions.py`,
`sales_order_guards.py`, pipeline seeding, and four new `doc_events`. `patches.txt` did
not change — the new schema comes from `migrate` + the `after_migrate` hook.

## Commands (replayed as run)

```bash
cd ~/frappe-bench-v16
B=/home/adminnoadmin/.local/bin/bench
SITE=verp.netlogg.ai

$B --site $SITE backup --with-files
$B --site $SITE set-config maintenance_mode 1

# remote is named `upstream` on this bench; both repos are shallow clones
git -C apps/erpnext fetch --depth 1 upstream tag v16.55.0
git -C apps/erpnext checkout --detach v16.55.0
git -C apps/flowire fetch --depth 1 upstream feat/guarantee-document
git -C apps/flowire checkout --detach FETCH_HEAD

export NVM_DIR=$HOME/.nvm && . $NVM_DIR/nvm.sh && nvm use 24   # Frappe v16 needs node >= 24
$B setup requirements
$B build --app erpnext

$B --site $SITE migrate
$B --site $SITE clear-cache
$B --site $SITE set-config maintenance_mode 0
sudo systemctl restart frappe-bench-v16
```

## Gotchas found (do not rediscover these)

1. **`bench restart` does not work on this VM.** Supervisor has no `frappe` group
   (`sudo supervisorctl restart frappe:` → `no such group`). The bench runs as a systemd
   unit running `bench start`; restart with `sudo systemctl restart frappe-bench-v16`.
2. **Remotes are named `upstream`, not `origin`.** `git -C apps/<app> fetch origin …`
   fails with *"'origin' does not appear to be a git repository"*.
3. **Both repos are shallow** (`shallow_clone: true`). An older commit cannot simply be
   checked out; fetch it explicitly — `--depth 1 upstream tag v16.55.0` for a release,
   `--depth 1 upstream <branch>` for a branch tip.
4. **Node default is v18**; nvm has v24.22.3 (`nvm use 24`) and Frappe v16 declares
   `engines.node >= 24`. Build with node 18 is not supported.
5. **Disk is ~96 % full** (61 G, ~2.8 G free). Watch `df -h /` around `bench build`;
   `/var/log` is 9.1 G and is the obvious cleanup target.
6. `sites/apps.json` on this bench is stale (it listed hrms 16.60.0). Trust
   `bench version` + `git rev-parse HEAD`, never `apps.json`.

## Verification performed

```text
bench version        frappe 16.56.0 (49789a1) · erpnext 16.55.0 (8e10a34)
                     crm 1.92.0 (638bf3d) · hrms 16.53.2 (ba5371c) · flowire 0.1.0 (9093b39)
systemctl            frappe-bench-v16.service active since 2026-12-03 05:33:30 UTC
worker.error.log     0 errors after the restart
HTTP (Host header)   /api/method/ping 200 · /login 200 (<title>Login</title>)
                     /app 301 · erpnext bundle asset 200 · flowirerp.netlogg.ai ping 200
tables               tabCRM Reason (9 seeded rows), tabCRM Stage History
columns              Lead.custom_previous_stage, Opportunity.custom_previous_stage,
                     Opportunity.custom_po_value, Sales Order.custom_opportunity
patch log            flowire.patches.v1_0.migrate_opportunity_guarantees applied
```

`verp.netlogg.ai` had 0 Lead and 0 Opportunity records at deploy time, so the new stage
rules were verified structurally (doctypes, columns, seeded reasons) rather than by
moving an existing record.

## Deliberately not done

- **`flowirerp.netlogg.ai` was not migrated.** It shares the bench code, so it now also
  runs erpnext 16.55.0 / flowire 9093b39, but its DB is untouched. The new hooks are
  defensive (`frappe.db.has_column` / `doc.meta.has_field`) and skip when the fields are
  absent, so it keeps working; the stage rules simply do not apply there until it is
  migrated on purpose.
- No `bench update` (it would move the pins back to branch heads).
- No `uninstall-app` (it drops `Company Bidder` / `EM Banks` tables).

## Rollback

```bash
cd ~/frappe-bench-v16
B=/home/adminnoadmin/.local/bin/bench
SITE=verp.netlogg.ai
B2=sites/$SITE/private/backups

$B --site $SITE set-config maintenance_mode 1
git -C apps/erpnext checkout 495380b59c8701629f25089bd3807e6ddf7f26c6
git -C apps/flowire checkout f8131f72a356dd8e55f31f1cc6a8f837e3dc7534
$B --site $SITE --force restore $B2/20261203_102827-verp_netlogg_ai-database.sql.gz \
  --with-public-files  $B2/20261203_102827-verp_netlogg_ai-files.tar \
  --with-private-files $B2/20261203_102827-verp_netlogg_ai-private-files.tar
$B --site $SITE migrate
$B --site $SITE clear-cache
sudo systemctl restart frappe-bench-v16
$B --site $SITE set-config maintenance_mode 0
```
