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
7. **`bench start` runs `bench watch`** (esbuild `--watch`), and every service restart triggers a
   fresh asset build → the bundle files get **new content hashes** (`login.bundle.F2OLAPTO.css` →
   `O65CJYKT` → …). The web process caches the asset map at boot, so pages keep asking for the
   previous hash → `404` on every CSS/JS → the site renders unstyled. Fixed by removing `watch`
   from the Procfile (see the incident below). After any code change, run
   `bench build --app <app>` manually.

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

## Incident 2026-12-03 — site loaded unstyled (`4.193.107.21:8085`)

**Symptom.** ERPNext's Sign In page returned HTML but no CSS/JS: oversized icons, black blobs,
blank right-hand side. The Next.js frontend loaded normally.

**Cause.** `Procfile` ran `bench watch` alongside `bench serve`. Every service restart made
`bench watch` rebuild the bundles with new hashes (05:33:30 restart vs 05:33:45 bundle mtime),
while the web process had already loaded the previous `assets.json`. The page then requested
`/assets/frappe/dist/css/login.bundle.ZXWQ5VFY.css` etc., which no longer existed → nginx
`try_files $uri =404` → unstyled page. `bench --site <site> clear-cache` could not help because the
asset map is per-process.

**Fix.**

```bash
cd ~/frappe-bench-v16
cp Procfile Procfile.bak-20261203
sed -i 's/^watch: bench watch/# watch: bench watch  # disabled: rebuilds change asset hashes/' Procfile
sudo systemctl restart frappe-bench-v16
```

**Verification.** Login page referenced `login.bundle.O65CJYKT.css`; all 80 asset URLs on the page
returned `200` (0 broken); `desk.bundle.WK6LQ2TI.css` `200`; login page rendered styled in a real
browser; `flowirerp.netlogg.ai` ping `200` on the same assets.

**Consequence.** Assets no longer rebuild on their own — after touching JS, run
`bench build --app frappe|erpnext|crm|hrms` and then restart the service.

## Incident 2026-12-03 — the app was installed but had no tile on the desk

**Symptom.** After login the desk showed only **ERPNext** and **Framework**. The Flowire app was
installed (`bench --site <site> list-apps` lists it) and its doctypes worked, but there was no tile.

**Cause.** Frappe builds the Apps screen from the `add_to_apps_screen` hook only
(`frappe/apps.py:get_apps()` skips apps that do not declare it) and the tile's route must resolve to
a Workspace. `flowire` had neither the hook nor a workspace, so it was invisible even though installed.

**Fix (in the app, shipped by git — never hand-made in Desk, per hooks.py's rule).**

- `flowire/hooks.py` — `add_to_apps_screen` → `/app/flowire`, logo
  `/assets/flowire/images/flowire-logo.svg`, permission gate `flowire.check_app_permission`,
  `sequence_id: 2`.
- `flowire/__init__.py` — `check_app_permission()`: System Manager + Sales roles. (If it raises,
  `get_apps()` silently drops the app — it is wrapped in a bare `except`.)
- `flowire/flowire/workspace/flowire/flowire.json` — public workspace, 4 card breaks / 17 links
  (CRM, CRM Setup, Project Costing, Documents). **`name` is mandatory** in this file: v16's
  `import_file_by_path()` reads `doc["name"]` and migrate dies with `KeyError: 'name'` without it.
- `flowire/public/images/flowire-logo.svg`.

Commits `7adc439` (hook + workspace + logo) and `913012a` (the `name` fix). Deploy = `git fetch
--depth 1 upstream feat/guarantee-document` → `checkout --detach FETCH_HEAD` →
`bench --site <site> migrate` (this creates the workspace) → `systemctl restart frappe-bench-v16`.

**Verification.**

```text
frappe.apps.get_apps   -> erpnext, flowire (route /app/flowire, logo /assets/flowire/images/flowire-logo.svg)
tabWorkspace           Flowire | Flowire | module Flowire | public 1 | is_hidden 0 | sequence 3
tabWorkspace Link      17 rows
/workspace JSON        migrate completed; "Executing after_migrate hooks" reached
assets                 /assets/flowire/images/flowire-logo.svg 200 image/svg+xml
/app/flowire           301 (login redirect for an anonymous request)
worker.error.log       0 errors after the restart
```

**Caveat.** `add_to_apps_screen` is code-level, so `flowirerp.netlogg.ai` shows the tile too, but its
DB was not migrated — there the route has no workspace until someone runs
`bench --site flowirerp.netlogg.ai migrate`.

## Deploy record — 2026-12-04 15:23: flowire `55e448d` (Final Quotation leaves the gate)

**What shipped.** One code commit after `af16d9a`: *feat(crm): drop Final Quotation from the
Contract / PO Awarded gate*. `GATE_REQUIREMENTS` no longer lists `custom_final_quotation`, new sites
do not create the field, and a **patch** demotes it on sites that already have it — this time a
`bench migrate` was part of the deploy, unlike the previous one.

```text
backup verp                          → 20261204_152310 (db + files)
apps/flowire checkout                → 55e448d (working tree clean)
bench --site verp.netlogg.ai migrate → patch flowire.patches.v1_0.demote_final_quotation_field
                                        logged 2026-12-04 15:23:26
Tab Custom Field (Opportunity)       → custom_final_quotation  reqd=0 hidden=1
                                        insert_after=custom_po_attachment
systemctl restart frappe-bench-v16   → active; bench version: flowire 0.1.0 HEAD (55e448d)
```

**Gate behaviour, called directly on the deployed code** (real interpreter with `frappe.init`):

```text
final_quotation_in_GATE_REQUIREMENTS → false
gate_stage                           → Contract / PO Awarded
gate_result                          → PASS - accepted a save with no Final Quotation
```

**What the client actually sees** (Desk in the browser, `frappe.model.with_doctype('Opportunity')`):

```text
custom_final_quotation  { hidden: 1, reqd: 0, insert_after: 'custom_po_attachment' }
custom_won_approved_by  { hidden: 0, reqd: 0 }
```

**Live pages after the restart.** `verp.netlogg.com:8085/desk` — ERPNext desktop, 43 resources,
0 failed. `verp.netlogg.com:8084` — FloWireCRM shell, 60 resources, 0 failed.
`get_pipeline_config?scope=Opportunity` through the CRM proxy: 11 stages, gate
`Contract / PO Awarded`, `Bid Submitted` → `Customer Evaluation / Follow-up`, `Bid Preparation`
(manager Retender), `On Hold`, `Disqualified`, `Lost`.

**`flowirerp` needed nothing.** Its database has no `custom_final_quotation` Custom Field
(`reqd = NULL`), so the patch is a no-op there; it runs the same code from the shared checkout.

**Rollback.** `git -C apps/flowire checkout af16d9a && sudo systemctl restart frappe-bench-v16`
reverts the rule; to bring the field back in the form, untick *hidden* on
`Custom Field Opportunity-custom_final_quotation` (values were never deleted).

## Deploy record — 2026-12-08 14:45: flowire `ae784bf` (dashboard guarantee filters + project link)

**Two frontends, one backend.** `:8084` → `127.0.0.1:3011`
(`/root/nextjsverp/new-crm-frontend`, `BUILD_ID od0uDl8yVSJGmxxsSrYg_`) and `:8087` →
`127.0.0.1:3012` (`/root/nextjserp/flowire-crm-frontend`, `BUILD_ID kJpc-AqepPYIkSu0KXAeY`,
nginx `conf.d/crm-flowirerp-public-ip.conf`). Both `.env.local` point at
`ERPNEXT_API_URL=http://4.193.107.21:8085` — same bench, same site — so **one bench deploy serves
both ports**.

**What shipped.** Three commits after `55e448d`: `ec889f3` and `4218021` (docs / QA artefacts only)
and `ae784bf` *feat(dashboard): enhance guarantee filtering and project linking in executive
dashboard* — `flowire/flowire/executive_dashboard.py` plus its test module. No doctype change and no
patch, so **no `bench migrate`** ran: Python only, a service restart is the whole activation.

```text
backup verp          20261208_144414 (db + files, 8.6 MiB public)
backup flowirerp     20261208_144417 (db + files, 3.0 MiB public)
apps/flowire HEAD    55e448d -> ae784bf (git checkout --detach FETCH_HEAD, upstream shallow fetch)
blob match           executive_dashboard.py 753a2d2 / test  d989abb (identical to the local commit)
clear-cache          verp + flowirerp
restart              systemctl restart frappe-bench-v16 -> active
bench version        flowire 0.1.0 HEAD (ae784bf)
```

**The server was carrying a stale partial edit.** The working tree held an uncommitted 8-line change
to `executive_dashboard.py` (`.bak-2026-12-08-0731` alongside it) — the `item["bucket"]` →
`item.get("bucket")` guards, hand-applied. That change is a **subset of `ae784bf`**, so discarding it
lost nothing; checked by comparing blob hashes before the checkout, not by assuming.

**Behaviour verified against the deployed code** (real interpreter, synthetic rows, no writes):

```text
_link_project_ids        OPP-A -> PROJ-A, OPP-B -> PROJ-B, OPP-C -> None
_guarantee_scope         no project filter -> None ; projects=PROJ-A -> {'OPP-A','OPP-B'}
_apply_guarantee_filters customer C1 -> A,B ; bidder B2 -> B,C ; status released -> B
                         dates 05-01..12-31 -> B,C ; opp scope {OPP-A} -> A ; C1 + {OPP-B} -> B
```

**End-to-end, logged in through both frontends** (temp `Projects Manager` user, deleted afterwards):

```text
                        :8084            :8087
login (proxy)           200 Logged In   200 Logged In
get_executive_dashboard 200              200
guarantees_scoped       true             true
project_rows / register 4 / 7            4 / 7
```

**Filters through the live API** (`:8084` proxy, real data):

```text
<no filter>               rows=4 reg=7 pg=3 em=4 released=1
guarantee_status=undated  rows=4 reg=7 pg=3 em=4 released=0   (released carries bucket "released")
guarantee_status=active   rows=4 reg=0 pg=0 em=0 released=0
projects=PROJ-0001        rows=1 reg=0 pg=0 em=0 released=0   (scoped to that project's opportunity)
customer=HEC              rows=0 reg=1 pg=1 em=0 released=0   (a guarantee answers a customer filter
                                                               even with no project row)
```

`project_id` is `None` for all 7 live guarantees because none of their opportunities
(`CRM-OPP-2026-00019` … `00028`) has a Project row yet — data, not code: the site's projects link to
`CRM-OPP-2026-00004/00037/00038`.

**Post-restart health.** `assets/erpnext/.../erpnext-web.bundle.QOVDTNUE.css` → 200 (so the
`bench watch` hash rebuild did not leave the desk unstyled), 0 tracebacks in the unit's journal since
the restart, `bench version` on `ae784bf`.

**Rollback.** `git -C apps/flowire checkout 55e448d && sudo systemctl restart frappe-bench-v16`
(no migration to undo).

**Still open — not from this deploy.** Before the restart the journal shows two `417` responses for
`GET /api/resource/Lead?fields=[...+"currency"]`: `Lead` has no `currency` field, so Frappe raises
`DataError: Field not permitted in query: currency`. The CRM frontend asks for `currency` on Lead;
the fix belongs in the frontend field list (`custom_currency_name` is the field that exists).

## Deploy record — 2026-12-04: flowire `af16d9a` (one-stage step back)

**What shipped.** `feat/guarantee-document` up to `af16d9a` — *feat(crm): allow one-stage step back,
drop lead skip-ahead*. One code commit (the four before it are docs):

- `flowire/crm/stage_transitions.py` — moves go one stage each way; a step back into Bid Preparation
  stays the manager-only Retender; lead skip-ahead removed; two RFP gate fields dropped.
- `flowire/setup/pipeline.py` — module docstring only.
- `flowire/tests/test_stage_transitions.py` — the new expectations.

Python only: **no `bench build`, no `bench migrate`** (no doctype, field or fixture changed), so the
only interruption was the service restart.

**Before.** `bench --site verp.netlogg.ai backup --with-files` →
`20261204_102807-verp_netlogg_ai-*` (database 1.4 MiB, files 3.0 MiB). Disk: 4.6 G free (93 % used).

**The VM checkout was dirty** — `stage_transitions.py`, `setup/pipeline.py` and
`test_stage_transitions.py` modified, a whole-file diff (1327+/1294−). That is a **CRLF conversion**, not
lost work: `git diff -w FETCH_HEAD` returned 0 lines and `file` reported "CRLF line terminators". The
edits were discarded and the checkout done from the fetched commit.

```text
git fetch --depth 1 upstream feat/guarantee-document   → FETCH_HEAD af16d9a
git checkout --detach FETCH_HEAD                       → HEAD af16d9a (clean)
bench version                                          → flowire 0.1.0 HEAD (af16d9a)
sudo systemctl restart frappe-bench-v16                → active
```

**Verified — policy, straight from the deployed code** (`bench console` on `verp.netlogg.ai`):

```text
Lead / New Lead / seller        → Contact, Disqualified, On Hold        (no Pre-RFP skip-ahead)
Lead / RFP Expected / seller    → RFP Issued, Budgetary Proposal, …     (forward + one back)
Lead / RFP Issued / seller      → RFP Expected, …
Opp  / Bid Submitted / seller   → Customer Evaluation / Follow-up, On Hold   (no Retender)
Opp  / Bid Submitted / manager  → Bid Preparation (Retender), Customer Evaluation, Lost, …
```

**Verified — end to end through the CRM** (`:8084` proxy → verp), with a temporary Sales User:

```text
POST :8084/api/frappe/api/method/login                        → 200
GET  …/flowire.crm.pipeline_rules.get_pipeline_config?scope=Lead
     New Lead      → ['Contact', 'On Hold', 'Disqualified']
     RFP Expected  → ['RFP Issued', 'Budgetary Proposal', 'On Hold', 'Disqualified']
GET  …?scope=Opportunity
     Bid Submitted → ['Customer Evaluation / Follow-up', 'On Hold']
```

**Verified — pages after the restart:** `:8085/login` 200, `:8086/login` 200, CRM at
`verp.netlogg.com:8084` loads the full app shell (63 resources, 0 failed), no new tracebacks in
`journalctl -u frappe-bench-v16`.

Temp user `tmpe2e@example.com` created for the login test and **deleted** (verified `users 0,
sessions 0`).

**Side effect to know.** `verp` and `flowirerp` share one app checkout, so flowirerp now runs
`af16d9a` too; its database was not migrated and nothing schema-level changed.

**Rollback.** `git -C apps/flowire checkout d67066b && sudo systemctl restart frappe-bench-v16`
(code only — there is no schema to undo), or restore the `20261204_102807` backup if data is involved.

## Incident 2026-12-03 — follow-up: `:8086` (flowirerp) dropped sessions too

**Reported after the fix above:** "`http://4.193.107.21:8086` is also timing out over and over".
Same root cause seen from the other side — the shared `4.193.107.21` cookie jar only works if
**at most one site on that host writes `sid`**, and until the redirect went in, both did.

**Which listener on the bare IP actually stamps the cookie** (curl, `Host: 4.193.107.21`, browser UA):

| Port | Response | `Set-Cookie: sid` |
|---|---|---|
| `:80` | 404 | no |
| `:443` | 400 | no |
| `:8001` / `:8002` (gunicorn/socketio bindings) | 404 | no |
| `:8084` / `:8087` (CRM Next.js frontends) | 307 → `/login` | no — also not on `/login`, `/api/method/ping` or `get_logged_user` |
| `:8085` (verp) | 301 → `verp.netlogg.com:8085` | no (browser UA); `sid=Guest` for API clients by design |
| `:8086` (flowirerp) | 200 | **yes** |

So `:8086` is now the only site writing `sid` for the bare-IP host, and the browser redirect on
`:8085` is what stops it from being stomped.

**Hold test (flowirerp, measured).** Temporary user on `flowirerp.netlogg.ai`, `POST /api/method/login`
at `Host: 4.193.107.21:8086`, then 12 rounds over 60 s — each round sent a **browser-UA request to
`:8085/desk`** (what an open verp tab does) and then checked `get_logged_user` + a `get_count` API call:

```text
:8085=301 every round   logged_user=tmpdiag8086@example.com   count_api=200
alive 12/12, lost 0/12
```

Negative control: a guest `GET /login` on `:8086` **with a valid session** does *not* stamp `sid`
(Frappe answers `/app` instead), so the stomp requires a request that is genuinely guest.

**Browser check.** `http://4.193.107.21:8085/` → `301` → `verp.netlogg.com:8085`, styled login page.
`http://4.193.107.21:8086/` → styled login page, 12 resources, 0 with status ≥ 400,
0 console errors, form present.

**Separate finding (not changed — policy decision).** Every user on both sites has
`simultaneous_sessions = 2`. A third concurrent login invalidates the oldest session, which the user
experiences as "logged out again". Leave it, or raise it deliberately:
`bench --site <site> set-value "User" "<user>" simultaneous_sessions 0`.

**Left to the person.** `flowirerp.netlogg.com` does not resolve (checked `flowirerp.netlogg.com`,
`flowirerp.netlogg.ai`, `flowire.netlogg.com` — all NXDOMAIN; only `verp`/`erp`/`crm`.netlogg.com
do). Add a DNS A record → `4.193.107.21` and flowirerp can move off the bare IP too, retiring the
last shared-host cookie scope.

Diagnostics: temp user `tmpdiag8086@example.com` and its sessions **deleted** (verified `users 0,
sessions 0`). Scripts: `/tmp/hold8086.sh` on the VM.

## Incident 2026-12-03 — CRM login broke after the session fix (`:8084`)

**Symptom.** `http://4.193.107.21:8084/login` — the FloWireCRM SPA answers every sign-in with
`401` and the form shows **"Incomplete login details"**. DevTools: `POST /api/frappe/api/method/login
401`. The dashboard at `:8086` had just been fixed, so this looked like the same class of problem.

**Cause — self-inflicted by the `:8085` redirect.** The CRM's Next.js route handler
(`src/app/api/frappe/[...path]/route.ts`) proxies to `ERPNEXT_API_URL`, which `.env.local` sets to
`http://4.193.107.21:8085` (`.env.development.local` says `:8086`, but `next start` reads
`.env.local`). It forwards the **browser's** headers, `User-Agent` included. So nginx matched
"IP host + Mozilla UA" and answered `301 → verp.netlogg.com:8085`; `fetch` follows a 301 on a POST
by turning it into a **GET with no body**, Frappe therefore never sees `usr`/`pwd`, and
`LoginManager.authenticate` fails with "Incomplete login details" (`apps/frappe/frappe/auth.py:267`).

Evidence (all measured):

```text
curl through :8084, UA Mozilla/5.0 → 401 {"message":"Incomplete login details"}
curl through :8084, UA curl/8     → 401 {"message":"Invalid login credentials"}   # correct
same two calls straight to :8086  → 401 "Invalid login credentials" in both cases  # proxy is fine
nginx access log                  → 37 rows "POST /api/method/login HTTP/1.1" 301 162
                                     "Mozilla/5.0 … Edg/158", incl. the user's real attempts
```

**Fix.** Redirect only genuine document navigations, and give the CRM its own hostname.

- `frappe-bench-v16-public.conf` (8085): the redirect now also requires `GET`/`HEAD`, an
  `Accept` containing `text/html`, and a path that is not `/api/`, `/assets/` or `/socket.io`.
  Browsers navigating to the bare IP still move to `verp.netlogg.com:8085`; API traffic (including a
  proxy that forwards a browser UA) is proxied untouched.
- `crm-public-ip.conf` (8084): `server_name 4.193.107.21 verp.netlogg.com;` plus the same
  navigation-only redirect to `http://verp.netlogg.com:8084`. This also removes the *next* collision
  waiting to happen: the CRM relays a Frappe `sid` cookie, and on the bare IP that is the same cookie
  flowirerp uses on `:8086`.
- Backups: `/etc/nginx/conf.d/*.bak-20261203-1100`. `nginx -t` ok, `systemctl reload nginx`.

**Verification.**

```text
CRM login (browser UA, Accept */*)     200 {"message":"Logged In","full_name":"TmpCrm8084"}
                                        sid cookie non-Guest, get_logged_user → the user, get_count 200
worst case (browser UA, Accept text/html, POST)  reaches Frappe, no redirect
IP:8084 + Accept text/html (GET)       301 → http://verp.netlogg.com:8084/login?next=%2F
IP:8085 + Accept text/html (GET)       301 → http://verp.netlogg.com:8085/desk
IP:8085 API GET (browser UA)           200, no redirect
verp.netlogg.com:8084/login            200, styled SPA login (16 resources, 0 failed, inputs usr/pwd)
```

Temporary user `tmpcrm8084@example.com` (verp) created for the login test and **deleted**
(verified `users 0, sessions 0`).

**Open (pre-existing, not caused by this change).** The desk's socket.io client dials
`4.193.107.21:9002` directly and times out from outside (`ERR_CONNECTION_TIMED_OUT`) — socket.io
listens on `*:9002` on the VM but the provider's security group does not expose it. Real-time
updates are therefore dead on the public URL; either open 9002 or point the client at the `/socket.io`
proxy on the site port.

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

Rolling the Procfile back is a separate step if the live-reload dev loop is wanted again:
`cp Procfile.bak-20261203 Procfile && sudo systemctl restart frappe-bench-v16` — but that brings
the asset-hash churn (and the unstyled-page failure) back.

## Incident 2026-12-03 — session dies seconds after login on `4.193.107.21:8085`

**Symptom.** `POST /api/method/login` returns `200`, the desk starts loading, and 3–5 seconds later
requests come back `401`/`403` and the browser is pushed to `/login?redirect-to=…`. The user sees it
as "session timeout within a few seconds".

**Cause — cookies are keyed by host, not by port.** Both Frappe sites on this VM are reached through
the *same host* `4.193.107.21` on different ports: `verp` on `8085`
(`frappe-bench-v16-public.conf`) and `flowirerp` on `8086` (`frappe-flowirerp-public.conf`). The
browser therefore keeps **one** `sid` cookie for `4.193.107.21`, shared by both benches. Frappe stamps
`Set-Cookie: sid=Guest` on **every** guest response (`/`, `/login`, `/api/method/ping`,
`frappe.auth.get_logged_user` — verified with `curl`), so any unauthenticated request to `:8086`
overwrote the live session and logged the user out of `:8085`. Reproduced: log in on `8085`, send one
guest request to `8086` with the same cookie jar → the jar's `sid` becomes `Guest` → `8085` answers
"not permitted to access this resource".

**Ruled out (all measured, not assumed).**

| Check | Result |
|---|---|
| Clock / NTP | synced, `Etc/UTC`, no skew |
| `System Settings.session_expiry` | `170:00` (170 h) |
| `deny_multiple_sessions` | off |
| `tabSessions` | 10 rows, all `Active`, expiry `170:00:00`, no deletions |
| Redis session hash `_<db>|session` | present (3 entries) |
| `Set-Cookie: sid` | no `Domain`, no `Secure`, `Path=/`, `SameSite=Lax`, `Max-Age=612000` |
| Fresh login held 60 s (temp user, 12 polls + parallel load) | 12/12 `200`, same sid — login itself is healthy |

**Fix (applied).** Give each site its own hostname.

- Public DNS: `verp.netlogg.com` → `4.193.107.21`; `verp.netlogg.ai` and `flowirerp.netlogg.ai`
  do **not** resolve at all (which is why everything is used by IP).
- Added `server_name 4.193.107.21 verp.netlogg.com;` to the 8085 block
  (`/etc/nginx/conf.d/frappe-bench-v16-public.conf`, backup `*.bak-YYYYMMDD-HHMM`), `nginx -t`, reload.
- Use **`http://verp.netlogg.com:8085`** for this site; `http://4.193.107.21:8086` stays flowirerp.

**Verification.** Login at `verp.netlogg.com:8085` → guest request to `4.193.107.21:8086` set
`sid=Guest` for the *IP host only* → the verp cookie (`verp.netlogg.com`) was untouched and
`get_logged_user` still returned the user. Cookie jars are now per host.

**Still open.**

- `site_config.host_name` is `https://verp.netlogg.ai` — a domain that does not resolve. Point it at
  the canonical URL once DNS/TLS is decided (`bench --site <site> set-config host_name …`).
- The `8084`/`8087` CRM frontends sit on the same IP host too: same class of cookie collision if they
  ever write a cookie with the same name.
- The site still runs on `bench serve` (werkzeug dev server). The reloader restarted 18× in a day and
  dropped in-flight requests (`502`). Moving to production gunicorn + supervisor is the durable fix.

## Deploy 2026-12-08 — flowire `ae784bf` -> `30d90ae` (PO Attachment dropped from the gate)

**Why.** Entering *Contract / PO Awarded* demanded `custom_po_attachment` ("PO Attachment") even
though the field is not part of the working process; the field itself stays on the site, only the gate
requirement is gone (`flowire/crm/stage_transitions.py`, one line removed).

**Scope.** Python only (`flowire/crm/stage_transitions.py` + the deploy doc). No doctype, field,
fixture or JS changed: **no `bench build`, no `bench migrate`**.

```text
cd ~/frappe-bench-v16
B=/home/adminnoadmin/.local/bin/bench          # bench is pipx-installed; ./env/bin/bench does not exist
$B --site verp.netlogg.ai backup --with-files          # 1.5 MiB db + 8.6 MiB files (20261208_174633)
$B --site flowirerp.netlogg.ai backup --with-files     # 1.4 MiB db + 3.0 MiB files (20261208_174635)
git -C apps/flowire fetch --depth 1 upstream feat/guarantee-document   # shallow -> FETCH_HEAD 30d90ae
git -C apps/flowire checkout --detach FETCH_HEAD                       # HEAD ae784bf -> 30d90ae
$B --site <site> clear-cache                                           # both sites
sudo systemctl restart frappe-bench-v16                                # -> active
```

The untracked `flowire/flowire/executive_dashboard.py.bak-2026-12-08-0731` on the server was left in
place (checkout does not touch untracked files).

**Verification (all run on the VM, 2026-12-08).**

```text
bench version                     flowire 0.1.0 HEAD (30d90ae); systemd unit active
grep custom_po_attachment         apps/flowire/.../stage_transitions.py -> 0 matches
live module (bench console)       GATE_REQUIREMENTS["Opportunity"] = PO / Contract No., PO Date,
                                    PO Value, Won Approved By   (HAS_PO_ATTACHMENT: False)
Custom Field on site              Opportunity-custom_po_attachment still exists -> the removal is a
                                    real behaviour change, not a no-op
CRM login via :8084 proxy         POST /api/frappe/api/method/login (browser UA) -> 200 {"message":"Logged In"}
CRM backend call via :8084        flowire.crm.pipeline_rules.get_pipeline_config?doctype=Opportunity -> 200
desk page / assets (nginx :8085)  /login 200, /assets/frappe/dist/css/website.bundle.Q3OCLU5R.css 200
browser                           http://4.193.107.21:8084 -> 301 -> verp.netlogg.com:8084, app shell
                                    renders, 0 console errors
```

The temp login user (`tmpdeploy30d90ae@example.com`) and its session/session rows were deleted;
`tabUser` 0, `tabSessions` 0.

**Both sites.** `verp.netlogg.ai` and `flowirerp.netlogg.ai` share this checkout, so the rule is
active on both; neither database was migrated (nothing schema-level changed).

**Rollback.** `git -C apps/flowire checkout ae784bf && sudo systemctl restart frappe-bench-v16`
(brings the PO Attachment gate requirement back; no data to undo).

## Deploy 2026-12-27 11:59 — flowire `30d90ae` -> `72e2a3a` (PO fallback removed from contract value; both sites migrated)

**Why.** `72e2a3a` *refactor(project-costing): remove purchase order fallback for contract value*:
the contract value is the submitted Sales Order, else the value the project was created with
(`estimated_costing`). A Purchase Order is money going out — it is the project's purchase cost —
so it can never stand in for the contract value. `executive_dashboard.py` uses the same rule.

**Scope.** Python only (`project_costing.py`, `executive_dashboard.py`, tests) **plus a new patch**
`flowire.patches.v1_0.refresh_project_contract_values` (`patches.txt` changed) — so `bench migrate`
was required on both sites. No JS/CSS/doctype/field/fixture changed: **no `bench build`**.

```text
cd ~/frappe-bench-v16
B=/home/adminnoadmin/.local/bin/bench

$B --site verp.netlogg.ai backup --with-files         # 20261227_115859 (1.5 MiB db, 7.9 MiB files)
$B --site flowirerp.netlogg.ai backup --with-files    # 20261227_115901 (1.4 MiB db, 3.0 MiB files)

git -C apps/flowire fetch --depth 1 upstream feat/guarantee-document   # FETCH_HEAD 72e2a3a
git -C apps/flowire checkout --detach FETCH_HEAD                       # HEAD 30d90ae -> 72e2a3a

$B --site verp.netlogg.ai migrate        # patch refresh_project_contract_values  0.104s
$B --site flowirerp.netlogg.ai migrate    # patch refresh_project_contract_values  0.018s
$B --site verp.netlogg.ai clear-cache
$B --site flowirerp.netlogg.ai clear-cache
sudo systemctl restart frappe-bench-v16   # -> active
```

**flowirerp had pending ERPNext patches too.** Its database had not been migrated since the last
deploy that touched it, so this migrate also ran the queued erpnext v16 patches
(`restore_in_words_print_defaults`, `restore_auto_reconciliation_job`,
`update_operation_status_for_upstream_process_loss`, the index drops, `round_open_job_card_required_qty`,
`restrict_company_address_flag`) and `flowire.patches.v1_0.demote_final_quotation_field` — all `Success`.
`verp.netlogg.ai` ran only the new flowire patch.

**Verification (run on the VM, 2026-12-27).**

```text
bench version                     flowire 0.1.0 HEAD (72e2a3a)
git -C apps/flowire status        clean apart from the untracked .bak-2026-12-08-0731
Patch Log verp                    flowire.patches.v1_0.refresh_project_contract_values @ 11:59:11
Patch Log flowirerp               flowire.patches.v1_0.refresh_project_contract_values @ 11:59:30
Projects verp                     1 — PROJ-0002 custom_contract_value 58900000 = estimated_costing 58900000
Projects flowirerp                0
systemctl is-active               active
journal (10 min) / web.error.log  0 tracebacks, 0 errors
HTTP verp /api/method/ping        200
HTTP flowirerp /api/method/ping   200 (4.193.107.21:8086)
HTTP CRM :8084/login              200 (307 from /) · :8087 login 200 · :8086 login 200
```

**Frontend.** No frontend rebuild or redeploy — the Next.js apps on `:8084` / `:8087` were not
touched. What changes for the UI is data only: a project with no submitted Sales Order now shows
its `estimated_costing` as contract value instead of its Purchase Order value, and the stored
`custom_contract_value` was refreshed by the patch.

**Rollback.** Code: `git -C apps/flowire checkout 30d90ae && sudo systemctl restart frappe-bench-v16`.
The patch rewrote `custom_contract_value` on Project rows, so a full rollback is the
`20261227_115859` (verp) / `20261227_115901` (flowirerp) backup restore.
