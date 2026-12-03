# Desk ↔ Flowire contract

The app serves no routes of its own. The desk talks to Frappe's standard REST
endpoints, and Flowire enforces its rules inside `validate()` hooks, so every
client (desk form, list bulk edit, REST call, import) passes through them.

## Entry

| Route | Method | Auth | Used by |
|---|---|---|---|
| `/api/method/frappe.client.save` | POST | session cookie (`sid`) or API key/secret | Lead / Opportunity form save |
| `/api/method/frappe.client.submit` | POST | session cookie | Sales Order submit |
| `/api/method/frappe.client.cancel` | POST | session cookie | Sales Order cancel |
| `/app/flowire` | GET | session cookie | the app's workspace (desk SPA route) |
| `/assets/flowire/images/flowire-logo.svg` | GET | public | the app tile on the Apps screen |

## Request shape

Desktop sends `{"doc": {<full document JSON>}, "action": "Save"}`. The document
carries the fields the hooks read: `custom_stage`, `custom_previous_stage`,
`custom_exit_reason`, `custom_po_value`, `custom_opportunity`.

## Error shape

A rejected save returns HTTP `417` with Frappe's standard envelope:

```json
{"exc_type": "ValidationError", "_server_messages": "[\"{\\\"message\\\": \\\"<rule text>\\\", \\\"indicator\\\": \\\"red\\\"}\"]"}
```

No stack trace leaves the server; the message is the rule's own text
(`frappe.throw(...)`).

## Guarantees the server holds regardless of client

- a stage only moves forward, and an exit stage requires a `CRM Reason`;
- a Sales Order cannot be submitted for an Opportunity that is not Won, or above
  its PO value;
- submitting an order creates (or adopts) exactly one Project and one draft
  Guarantee — both idempotent, so a retry is safe.

## Authorization

`flowire.check_app_permission()` gates the app tile and the workspace: System
Manager plus `Sales Manager`, `Sales Master Manager`, `Sales User`. Doctype-level
access still comes from each doctype's permissions and the Custom DocPerm
fixtures for Lead / Opportunity.
