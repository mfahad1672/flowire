# Flowire — EXACT local Docker bench

A **second, self-contained** Frappe stack that reproduces [`deploy/versions.lock`](../versions.lock)
**exactly** and installs **all five apps** on one site:

| app | version | commit |
|---|---|---|
| frappe | 16.56.0 | `49789a1` |
| erpnext | 16.55.0 | `8e10a34` |
| crm | 1.92.0 | `638bf3d` |
| hrms | 16.53.2 | `ba5371c` |
| flowire | 0.1.0 | **local working tree** (`D:\CRM\flowire`) |

It is isolated from the other local stacks — its own project name (`flowire-exact`),
containers, volumes and ports:

| | this stack | `flowire-frappe` | `flowire-costing-v16` |
|---|---|---|---|
| web URL | **http://localhost:3011** | :3010 | :8001 |
| realtime | **http://localhost:9001** | :9000 | — |
| site | `flowire-exact.local` | `flowire.local` | `staging.local` |

## Prerequisites

- Docker Desktop (Compose v2). Images already used: `frappe/bench:latest`, `mariadb:11.8`,
  `redis:7-alpine`, `nginx:1.27-alpine`.
- ~3 GB free disk (bench volume + node modules) and a decent internet link for the first run.
- Path to the flowire app source (the folder that contains `flowire/` + `pyproject.toml`).

## 1. Configure

```powershell
cd D:\CRM\flowire\deploy\local-docker
Copy-Item .env.example .env      # already created; edit if needed
```

The important knobs in `.env`:

| Variable | Default | Meaning |
|---|---|---|
| `FRAPPE_PORT` | `3011` | web port (nginx → frappe:8000) |
| `SOCKETIO_PORT` | `9001` | realtime port (nginx → socketio:9000) |
| `SITE_NAME` | `flowire-exact.local` | site created on the bench |
| `FLOWIRE_SRC_DIR` | `D:/CRM/flowire` | host folder copied into `apps/flowire` |
| `FRAPPE_REF`/`ERPNEXT_REF`/`CRM_REF`/`HRMS_REF` | lock commits | exact pins (do not edit unless the lock changes) |
| `ADMIN_PASSWORD` / `DB_ROOT_PASSWORD` | `@Welcome.123` | local dev creds |

> `FLOWIRE_SRC_DIR` must use **forward slashes** and point at the **repo root** (the folder
> holding `flowire/`). Its working tree — including uncommitted edits — is copied into the
> bench on every start, so the stack always runs your current local code.

## 2. Start

```powershell
cd D:\CRM\flowire\deploy\local-docker
docker compose up -d --build
docker compose logs -f frappe
```

The **first run** takes **15–40 min**: it clones frappe + erpnext + hrms + crm, checks each
one out to the **exact pinned commit**, copies your local `flowire`, installs python/node
dependencies, creates the site, installs all five apps (ERPNext install alone is several
minutes), and builds assets. Wait for the log line:

```
[exact] setup complete — site 'flowire-exact.local' is ready.
```

Later starts are fast — everything is cached in the `bench-data` volume.

## 3. Verify the pins

```powershell
docker exec --user frappe flowire-exact-backend bash -lc "cd /home/frappe/frappe-bench && bench version"
```

Expected (exact):

```
crm 1.92.0 main (638bf3d)
erpnext 16.55.0 version-16 (8e10a34)
flowire 0.1.0 main (local working-tree snapshot)
frappe 16.56.0 version-16 (49789a1)
hrms 16.53.2 version-16 (ba5371c)
```

```powershell
docker exec --user frappe flowire-exact-backend bash -lc "cd /home/frappe/frappe-bench && bench --site flowire-exact.local list-apps"
# erpnext, hrms, crm, flowire, frappe

curl.exe http://localhost:3011/api/method/ping        # {"message":"pong"}
curl.exe -I http://localhost:3011/login               # 200
```

- **Desk:** <http://localhost:3011/app>
- **ERPNext:** <http://localhost:3011/app>
- **Frappe CRM:** <http://localhost:3011/crm>
- **Login:** `Administrator` / `@Welcome.123` (from `.env`)

## Refreshing after you edit the flowire app

Because the source is copied from `FLOWIRE_SRC_DIR` on start:

```powershell
docker compose restart frappe          # re-syncs apps/flowire from your working tree
# then hit the site again; assets only need a rebuild if you changed JS/CSS:
docker exec --user frappe flowire-exact-backend bash -lc "cd /home/frappe/frappe-bench && bench build --app flowire"
```

## Changing a pin

Edit the matching `*_REF` in `.env`, then rebuild cleanly (pins live in the volume):

```powershell
docker compose down -v
docker compose up -d --build
```

`docker compose down -v` **wipes** the bench and database.

## Ops cheat-sheet

Run from `deploy/local-docker`:

```powershell
docker compose ps                                    # status
docker compose logs -f frappe                        # setup / web logs
docker compose restart frappe                        # restart web only
docker exec --user frappe flowire-exact-backend bash -lc "cd /home/frappe/frappe-bench && bench --site flowire-exact.local console"
docker exec --user frappe flowire-exact-backend bash -lc "cd /home/frappe/frappe-bench && bench --site flowire-exact.local migrate"
docker compose down                                  # stop, KEEP data
docker compose down -v                               # stop, WIPE bench + db
```

## Troubleshooting

- **`bench setup requirements` / build fails on node** — Frappe v16 needs Node ≥ 24; the image
  ships Node 24 via nvm and `FRAPPE_NODE` selects it. Check `docker compose logs frappe` for the
  `toolchain → python … node v24…` line.
- **`fetch … <sha>` fails** — a pin commit may no longer be reachable; verify it still exists
  (`git -C apps/erpnext fetch --depth 1 origin <sha>`). The lock file is the source of truth.
- **Site unstyled after a code change** — run `bench build --app <app>` (assets are not watched).
- **Port already in use** — another stack holds `3011`/`9001`; change `FRAPPE_PORT`/`SOCKETIO_PORT`
  in `.env` and `docker compose up -d`.
- **flowire changes not showing** — confirm `FLOWIRE_SRC_DIR` points at the repo root and
  `docker compose restart frappe`.
