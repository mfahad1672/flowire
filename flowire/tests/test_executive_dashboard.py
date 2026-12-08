from frappe.tests import IntegrationTestCase

from flowire.flowire.executive_dashboard import (
	_apply_guarantee_filters,
	_guarantee_scope,
	_guarantee_summary,
	_link_project_ids,
	_withheld_expression,
)


class TestInvoiceDeductionSource(IntegrationTestCase):
	"""Where the withheld amount is read from, per side.

	The two sides keep it in different places and only one has a column for it, so the
	expression has to be chosen by doctype. Reading `taxes_and_charges_deducted` on a
	sales invoice fails the whole dashboard with "Unknown column".
	"""

	def test_sales_reads_the_flagged_tax_rows(self):
		expression = _withheld_expression("Sales Invoice", "inv")

		self.assertNotIn("taxes_and_charges_deducted", expression)
		self.assertIn("is_tax_withholding_account", expression)
		self.assertIn("tabSales Taxes and Charges", expression)

	def test_purchase_uses_the_deducted_total(self):
		expression = _withheld_expression("Purchase Invoice", "inv")

		self.assertIn("taxes_and_charges_deducted", expression)
		self.assertNotIn("is_tax_withholding_account", expression)


def _guarantee(**overrides) -> dict:
	"""One register row: only the fields the guarantee filters read."""
	item = {
		"opportunity": "CRM-OPP-2026-00001",
		"type": "PG",
		"customer": "PSW",
		"bidder": "NLG",
		"account_manager": "Administrator",
		"amount": 1000.0,
		"issue_date": "2026-12-05",
		"bucket": "active",
	}
	item.update(overrides)
	return item


class TestGuaranteeFilterScope(IntegrationTestCase):
	"""A dashboard filter has to move the guarantee panels, not only the project table.

	The register used to be filtered by type, status and manager only, so selecting a
	project left every guarantee on screen. These cover the scope each filter now applies.
	"""

	def test_project_filter_limits_the_register_to_linked_opportunities(self):
		rows = [{"project": "PROJ-0002", "opportunity": "CRM-OPP-2026-00001"}]
		scope = _guarantee_scope(rows, {"projects": ["PROJ-0002"]})
		items = [
			_guarantee(),
			_guarantee(opportunity="CRM-OPP-2026-00002"),
		]

		kept = _apply_guarantee_filters(items, {"projects": ["PROJ-0002"]}, scope)

		self.assertEqual([item["opportunity"] for item in kept], ["CRM-OPP-2026-00001"])

	def test_rows_carry_the_linked_project_id(self):
		# The opportunity's free-text project name is not a key; the Project row is.
		items = [_guarantee(), _guarantee(opportunity="CRM-OPP-2026-00002")]
		rows = [{"project": "PROJ-0004", "opportunity": "CRM-OPP-2026-00001"}]

		_link_project_ids(items, rows)

		self.assertEqual(items[0]["project_id"], "PROJ-0004")
		self.assertIsNone(items[1]["project_id"])

	def test_customer_filter_still_answers_an_opportunity_without_a_project(self):
		# With no project dimension selected there is no opportunity scope to join on, so the
		# guarantee's own customer decides. Otherwise a live bid would vanish from the panel.
		self.assertIsNone(_guarantee_scope([], {"customer": "PSW"}))

		items = [_guarantee(), _guarantee(opportunity="CRM-OPP-2026-00002", customer="HEC")]
		kept = _apply_guarantee_filters(items, {"customer": "PSW"}, None)

		self.assertEqual(len(kept), 1)
		self.assertEqual(kept[0]["customer"], "PSW")

	def test_bidder_and_manager_filters_match_the_guarantee_fields(self):
		items = [
			_guarantee(),
			_guarantee(opportunity="CRM-OPP-2026-00002", bidder="OTHER", account_manager="Sam"),
		]

		self.assertEqual(
			[item["opportunity"] for item in _apply_guarantee_filters(items, {"bidder": "OTHER"})],
			["CRM-OPP-2026-00002"],
		)
		self.assertEqual(
			[
				item["opportunity"]
				for item in _apply_guarantee_filters(items, {"account_manager": "Administrator"})
			],
			["CRM-OPP-2026-00001"],
		)

	def test_date_window_drops_undated_guarantees(self):
		items = [_guarantee(), _guarantee(issue_date=None)]

		kept = _apply_guarantee_filters(
			items, {"start_date": "2026-12-01", "end_date": "2026-12-08"}
		)

		self.assertEqual(len(kept), 1)
		self.assertEqual(kept[0]["issue_date"], "2026-12-05")

	def test_status_filter_excludes_a_released_guarantee(self):
		items = [_guarantee(), _guarantee(bucket="released")]

		kept = _apply_guarantee_filters(items, {"guarantee_status": "active"})

		self.assertEqual([item["bucket"] for item in kept], ["active"])

	def test_released_guarantee_never_reads_as_expiring(self):
		released = [_guarantee(bucket="released", type="EM", amount=280000.0)]

		summary = _guarantee_summary([], released)
		received_back = next(row for row in summary if row["item"] == "EM received back")

		self.assertEqual(received_back["count"], 1)
		self.assertEqual(received_back["amount"], 280000.0)
		self.assertEqual(received_back["expiring"], 0)
		self.assertEqual(received_back["expired"], 0)
