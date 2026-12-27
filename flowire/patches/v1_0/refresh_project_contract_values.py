"""Recompute the stored Project contract value after the purchase-order fallback was removed.

A project whose only document was a purchase order had that order's value written to
``custom_contract_value`` by the old rule — the same rows that are the project's purchase
cost — so expected profit read as zero. Re-run the refresh once so the stored field names the
submitted sales order, else the value the project was created with, exactly as the engine
already prices it.
"""

import frappe

from flowire.flowire.project_costing import refresh_project_fields


def execute():
	if not frappe.db.has_column("Project", "custom_contract_value"):
		return

	projects = frappe.get_all("Project", pluck="name", limit_page_length=0)
	refreshed = 0
	for project in projects:
		try:
			refresh_project_fields(project)
			refreshed += 1
		except Exception:
			# One bad project must not abort the deploy; the hooks will retry it.
			frappe.log_error(
				title=f"Project contract value refresh failed for {project}",
				message=frappe.get_traceback(),
			)

	frappe.db.commit()
	frappe.logger().info(
		f"[flowire] refreshed the contract value of {refreshed}/{len(projects)} project(s)"
	)
