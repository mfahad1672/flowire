from frappe.tests import IntegrationTestCase

from flowire.flowire.executive_dashboard import _withheld_expression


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
