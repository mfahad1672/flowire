"""Why a record left the pipeline — the CRM Stage Rules workbook's Reason Master.

A reason belongs to one status (``Disqualified``, ``On Hold``, ``Lost``) and to one
record type, so the exit form can only offer reasons that make sense for the move being
made. ``stage_transitions`` refuses an exit whose reason does not match.
"""

from frappe.model.document import Document


class CRMReason(Document):
	pass
