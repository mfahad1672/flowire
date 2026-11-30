"""One status a Lead or Opportunity can carry.

``status_type`` is the only classification any report may read: it turns a status word
into a reporting bucket, so a record can never land in two cards at once.
"""

from frappe.model.document import Document


class CRMStatus(Document):
	pass
