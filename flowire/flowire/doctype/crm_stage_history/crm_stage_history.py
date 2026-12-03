"""One row per stage move — the CRM Stage Rules workbook's rule 8.

Written by ``crm.stage_transitions`` in the same save that moves the record, so the
history can never disagree with the stage it explains.
"""

from frappe.model.document import Document


class CRMStageHistory(Document):
	pass
