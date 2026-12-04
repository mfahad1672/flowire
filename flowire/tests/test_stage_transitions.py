"""The stage-transition matrix, asserted against the seeded masters.

Run with ``bench --site <site> run-tests --app flowire``. Every case names a stage from
the CRM Stage Rules workbook, so re-seeding the master with different names fails here
instead of silently widening (or locking) the rules.
"""

from frappe.tests import IntegrationTestCase

from flowire.crm import pipeline_rules
from flowire.crm import stage_transitions as transitions

SELLER = {"Sales User"}
MANAGER = {"Sales Manager"}
ADMIN = {"System Manager"}


class TestStageTransitions(IntegrationTestCase):
	def setUp(self):
		if not pipeline_rules.pipeline_is_configured():
			self.skipTest("pipeline masters are not seeded on this site")

	def targets(self, doctype, stage, roles, previous=None):
		return transitions.allowed_targets(doctype, stage, roles=set(roles), previous_stage=previous) or []

	# ── Lead ──────────────────────────────────────────────────────────────────

	def test_lead_moves_one_stage_at_a_time(self):
		self.assertEqual(
			set(self.targets("Lead", "New Lead", SELLER)),
			{"Contact", "On Hold", "Disqualified"},
		)
		self.assertNotIn("Pre-RFP", self.targets("Lead", "New Lead", SELLER))

	def test_lead_steps_back_one_stage_only(self):
		targets = self.targets("Lead", "RFP Expected", SELLER)
		self.assertIn("Budgetary Proposal", targets)
		self.assertIn("RFP Issued", targets)
		self.assertNotIn("PC-Stage", targets)

	def test_the_gate_lead_stage_steps_back(self):
		self.assertEqual(
			set(self.targets("Lead", "RFP Issued", SELLER)),
			{"RFP Expected", "On Hold", "Disqualified"},
		)

	def test_lead_exits_are_seller_level_but_lost_is_not_available(self):
		targets = self.targets("Lead", "New Lead", SELLER)
		self.assertIn("On Hold", targets)
		self.assertIn("Disqualified", targets)
		self.assertNotIn("Lost", targets)

	# ── Opportunity ───────────────────────────────────────────────────────────

	def test_opportunity_moves_one_stage_at_a_time(self):
		targets = self.targets("Opportunity", "Bid Preparation", SELLER)
		self.assertIn("Bid Submitted", targets)
		self.assertNotIn("Customer Evaluation / Follow-up", targets)

	def test_a_seller_steps_back_one_stage(self):
		targets = self.targets("Opportunity", "Technical Evaluation", SELLER)
		self.assertIn("Customer Evaluation / Follow-up", targets)
		self.assertNotIn("Bid Submitted", targets)

	def test_a_seller_does_not_get_retender_by_stepping_back(self):
		# Bid Preparation sits behind Bid Submitted, but that move is the workbook's
		# Retender, so the step back is withheld and the manager-only exits stay hidden.
		self.assertEqual(
			self.targets("Opportunity", "Bid Submitted", SELLER),
			["Customer Evaluation / Follow-up", "On Hold"],
		)

	def test_awarded_stage_needs_a_manager(self):
		self.assertNotIn("Contract / PO Awarded", self.targets("Opportunity", "Negotiation", SELLER))
		self.assertIn("Contract / PO Awarded", self.targets("Opportunity", "Negotiation", MANAGER))

	def test_retender_returns_to_bid_preparation_for_a_manager_only(self):
		self.assertIn("Bid Preparation", self.targets("Opportunity", "Bid Submitted", MANAGER))
		self.assertNotIn("Bid Preparation", self.targets("Opportunity", "Bid Submitted", SELLER))
		self.assertNotIn(
			"Bid Preparation", self.targets("Opportunity", "Contract / PO Awarded", MANAGER)
		)

	def test_won_moves_to_closed_and_not_backwards(self):
		targets = self.targets("Opportunity", "Contract / PO Awarded", MANAGER)
		self.assertIn("PG / EM Released", targets)
		self.assertNotIn("Bid Preparation", targets)

	def test_won_reopen_is_system_manager_only(self):
		self.assertNotIn(
			"Negotiation",
			self.targets("Opportunity", "Contract / PO Awarded", MANAGER, previous="Negotiation"),
		)
		self.assertIn(
			"Negotiation",
			self.targets("Opportunity", "Contract / PO Awarded", ADMIN, previous="Negotiation"),
		)

	def test_closed_is_final(self):
		self.assertEqual(self.targets("Opportunity", "PG / EM Released", ADMIN), [])

	# ── Gates ─────────────────────────────────────────────────────────────────

	def test_the_two_gate_stages_are_marked(self):
		self.assertTrue(pipeline_rules.stage_config("RFP Issued").get("is_gate"))
		self.assertTrue(pipeline_rules.stage_config("Contract / PO Awarded").get("is_gate"))

	def test_a_process_stage_is_not_a_gate(self):
		self.assertFalse(pipeline_rules.stage_config("Bid Preparation").get("is_gate"))

	# ── Exits ─────────────────────────────────────────────────────────────────

	def test_on_hold_resumes_the_previous_stage(self):
		self.assertEqual(
			self.targets("Opportunity", "On Hold", SELLER, previous="Negotiation"), ["Negotiation"]
		)
		self.assertEqual(self.targets("Opportunity", "On Hold", SELLER), [])

	def test_lost_is_retendered_to_bid_preparation(self):
		self.assertEqual(self.targets("Opportunity", "Lost", MANAGER), ["Bid Preparation"])
		self.assertEqual(self.targets("Opportunity", "Lost", SELLER), [])

	def test_disqualified_reopens_only_for_a_manager(self):
		self.assertEqual(
			self.targets("Opportunity", "Disqualified", SELLER, previous="Bid Submitted"), []
		)
		self.assertEqual(
			self.targets("Opportunity", "Disqualified", MANAGER, previous="Bid Submitted"),
			["Bid Submitted"],
		)
