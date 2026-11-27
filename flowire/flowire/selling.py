"""Free-text selling lines.

ERPNext requires an item on every transaction line: ``Sales Order Item.item_code`` is a
mandatory link and ``item_name`` / ``uom`` are mandatory with it, so a line cannot be saved on
its description alone. Flowire's users type what they are selling instead of maintaining an
item master, so every free-text line points at one non-stock stand-in item while the text they
typed lives on the line's own name and description.
"""

import frappe

FREE_TEXT_ITEM = "FLOWIRE-FREE-TEXT"
FREE_TEXT_UOM = "Nos"

# The site's own groups, in the order a stand-in item fits them.
ITEM_GROUP_CANDIDATES = ("Services", "Products", "Consumable")


@frappe.whitelist()
def get_free_text_item() -> dict:
	"""The stand-in item for free-text lines, created on first use.

	Created lazily rather than shipped as a fixture so a site that already sells with a real
	item master is untouched until someone actually types a free-text line.
	"""
	existing = frappe.db.get_value("Item", FREE_TEXT_ITEM, ["name", "stock_uom"], as_dict=True)
	if existing:
		return {"item_code": existing.name, "uom": existing.stock_uom}

	if not frappe.has_permission("Item", "create"):
		frappe.throw(
			"Raising a free-text order line needs permission to create the stand-in item.",
			frappe.PermissionError,
		)

	item = frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": FREE_TEXT_ITEM,
			"item_name": "Free text line",
			"description": "Stand-in item for order lines entered as free text.",
			"item_group": _leaf_item_group(),
			"stock_uom": FREE_TEXT_UOM,
			"is_stock_item": 0,
			"is_sales_item": 1,
			# Purchasing is typed the same way, so the same stand-in serves both sides.
			"is_purchase_item": 1,
			"include_item_in_manufacturing": 0,
		}
	).insert()

	frappe.db.commit()
	return {"item_code": item.name, "uom": item.stock_uom}


def _leaf_item_group() -> str:
	"""An item group an item may actually be filed under (group nodes cannot hold items)."""
	for candidate in ITEM_GROUP_CANDIDATES:
		if frappe.db.exists("Item Group", candidate):
			return candidate

	group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")
	if not group:
		frappe.throw("Create an Item Group before raising a sales order.", frappe.ValidationError)
	return group
