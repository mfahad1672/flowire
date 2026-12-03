"""The Sales Order guards (workbook rules 5-6) and the link they read.

ERPNext's Sales Order has no opportunity column of its own — this app adds
``custom_opportunity`` — so the guards resolve the link before reading it. These cases pin
that resolution, because a wrong field name only shows up as a SQL error at save time.
"""

import frappe
from frappe.tests import IntegrationTestCase

from flowire.crm import sales_order_guards as guards


class TestSalesOrderGuards(IntegrationTestCase):
	def test_the_link_resolves_to_a_real_column(self):
		link = guards._link_field()
		self.assertIsNotNone(link)
		self.assertTrue(frappe.db.has_column("Sales Order", link))

	def test_an_order_without_an_opportunity_is_left_alone(self):
		doc = frappe._dict(custom_opportunity=None, is_new=lambda: True)
		guards.validate_sales_order_guards(doc)

	def test_an_order_for_a_deal_that_is_not_won_is_rejected(self):
		names = frappe.get_all(
			"Opportunity",
			filters={"custom_opportunity_status": ["!=", "Won"]},
			pluck="name",
			limit=1,
		)
		if not names:
			self.skipTest("no non-Won opportunity on this site")
		doc = frappe._dict(custom_opportunity=names[0], is_new=lambda: True)
		with self.assertRaises(frappe.ValidationError):
			guards.validate_sales_order_guards(doc)

	def test_orders_above_the_po_value_are_rejected(self):
		# The ceiling only exists once a deal is Won with a PO value, and the sum spans
		# every live order for it, so this needs both — the guard must not run blind.
		rows = frappe.get_all(
			"Opportunity",
			filters={"custom_opportunity_status": "Won", "custom_po_value": [">", 0]},
			fields=["name", "custom_po_value"],
			limit=1,
		)
		if not rows:
			self.skipTest("no Won opportunity with a PO value on this site")
		opportunity = rows[0]
		self.assertGreater(opportunity.custom_po_value, 0)
		doc = frappe._dict(
			custom_opportunity=opportunity.name,
			is_new=lambda: True,
			grand_total=opportunity.custom_po_value + 1000,
		)
		with self.assertRaises(frappe.ValidationError):
			guards.validate_sales_order_guards(doc)
