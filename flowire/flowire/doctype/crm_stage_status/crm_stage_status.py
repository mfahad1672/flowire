"""Which statuses a stage allows, and which one it sets by default.

The CRM Stage Rules workbook maps each stage to exactly one status, so every row has a
single child with ``is_default`` ticked — which is what lets the stage derive the status
instead of letting a person pick a combination that cannot happen. The table is still
one-to-many so a stage may offer a choice without a schema change.
"""

from frappe.model.document import Document


class CRMStageStatus(Document):
	pass
