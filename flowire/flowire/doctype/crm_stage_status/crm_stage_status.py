"""Which statuses a stage allows, and which one it sets by default.

Only ``Retender`` carries more than one row today. Everything else has a single row
with ``is_default`` ticked, which is what lets the stage derive the status instead of
letting a person pick a combination that cannot happen.
"""

from frappe.model.document import Document


class CRMStageStatus(Document):
	pass
