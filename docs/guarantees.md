# Guarantees — earnest money (EM) and performance guarantee (PG)

Status: **implemented on `feat/guarantee-document`.** Deploying it needs a `bench migrate`
(the new DocType, the doc events and the data patch all ride that one command).

## Why a document and not more fields

The money used to live as flat columns on Opportunity (`custom_bid_security`,
`custom_pg_*`, and the older single `custom_em_pg_*` block). That shape cannot do four
things the business needs: keep an attachment with the instrument, hold two guarantees for
one contract, record who approved a value, and print/report the guarantee as its own
document. A submittable `Guarantee` DocType does all four with no custom machinery.

The Opportunity keeps its EM/PG fields as **read-only mirrors**, so every existing list
filter (`emOnly` / `pgOnly`), report and the projects dialog keep reading the fields they
always read. The mirrors are written by `flowire.crm.guarantees.sync_opportunity_mirrors`
and never by hand.

## Where the numbers come from

```
Opportunity ── sales_stage = Contract / PO Awarded
   │  custom_pg_percentage  ← the sales person: 5%, 10%, never above 20%
   ▼
Sales Order (custom_opportunity) ── Grand Total = the contract value
   │  on_submit  → PG guarantee amount = percentage × Grand Total
   ▼
Guarantee (document)  ──► mirrored onto the Opportunity, shown on the Sales Order and Project
```

* **The Sales Order is the PO contract.** `custom_opportunity` on the order is the link; the
  customer PO number is the fallback for orders raised before the field existed
  (`contract_sales_order()`).
* **PG percentage is capped at 20%** — enforced in the Opportunity form, in the projects PO
  dialog, in the guarantee document, and when an order is submitted with a stale percentage.
* **A project is only created when the order exists.** `get_ready_for_project` lists only
  opportunities with a submitted order, and `create_project_from_po` refuses without one.
  The project's contract value then comes from that order through the costing engine.

## The two rules that make it safe

**EM — submit is the approval.** A draft is the working copy; `amount` becomes read-only the
moment the document is submitted (Frappe blocks edits on submitted documents). Changing a
value therefore has to be a **cancel + amend**, which keeps the original and the reason on
the record. Submitting requires `Sales Manager` / `Sales Master Manager`; a `Sales User` can
draft and read but not submit. No workflow engine is involved.

**PG — the sales person finishes it.** The document is created *Pending* by the order.
Submitting it requires the submission date and the validity, after which the status is
`Submitted`; setting `release_date` (allowed after submit) moves it to `Released`. The status
is never typed.

## Events

| Event | Handler | Effect |
|---|---|---|
| `Sales Order.on_submit` | `flowire.crm.guarantees.upsert_pg_from_sales_order` | Creates/refreshes the draft PG document from `% × grand_total` |
| `Sales Order.on_cancel` | `flowire.crm.guarantees.cancel_pg_from_sales_order` | Cancels a submitted guarantee, deletes a draft one, resyncs the mirror |
| `Guarantee.on_submit` / `on_update_after_submit` / `on_cancel` | controller | Recomputes the status and the opportunity mirror |

## Data migration

`flowire.patches.v1_0.migrate_opportunity_guarantees` (post-model-sync) creates one draft
document per opportunity that holds EM/PG money — current fields first, then the legacy
`custom_em_pg_*` block typed by `custom_em_pg_type` — preserving the recorded status in the
`status` field without submitting anything, then resyncs the mirrors. It is idempotent: an
opportunity that already has a non-cancelled guarantee of that type is skipped. Opportunities
without a Customer party are logged (`Flowire: guarantee migration skipped — no customer`)
rather than given a guessed party.

## What is still open

* A **Guarantees** screen in the Sales app (list, filters, print view) — the doctype and its
  permissions exist; the frontend list/report is the next piece.
* Read-only guarantee panels on the Sales Order and Project forms, and the SO print block.
* `Guarantee` should be added to the customization inventory (`scripts/customization-inventory.py`)
  if that check enumerates DocTypes.
