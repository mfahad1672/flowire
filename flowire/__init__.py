__version__ = "0.1.0"

import frappe


def check_app_permission() -> bool:
	"""Who sees the Flowire tile on the desk's Apps screen.

	Declared by ``add_to_apps_screen`` in hooks.py. Everyone who sells or runs the
	pipeline sees it; System Manager always does.
	"""
	if frappe.session.user == "Administrator":
		return True

	return bool(
		set(frappe.get_roles())
		& {"System Manager", "Sales Manager", "Sales Master Manager", "Sales User"}
	)
