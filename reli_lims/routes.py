"""Desk routes for this app's own workspaces, derived from one definition.

``hooks.app_home`` and :mod:`reli_lims.v2_setup` used to spell the same route
out twice, so a rename of the Workspace silently left the app home pointing at
a page that no longer resolved.  Both now derive it here.

Pure standard library on purpose: ``hooks.py`` is imported at boot and the
offline tests execute it with ``runpy``, so nothing here may import frappe.
"""

# Workspace.autoname is "field:label", therefore the record name *is* the label
# used in ``workspace/*/*.json``. Desk routes are /desk/<module>/<workspace>.
WORKSPACE_MODULE = "Reli LIMS"
COMMAND_CENTER = "RELI LIMS V2"


def slug(value):
    """Lowercase URL segment: every run of non-alphanumerics becomes one '-'."""
    text = str(value or "").strip().lower()
    segment = "-".join(part for part in _split(text) if part)
    return segment


def _split(text):
    current = []
    for char in text:
        if char.isalnum():
            current.append(char)
        else:
            yield "".join(current)
            current = []
    yield "".join(current)


def workspace_route(name, module=WORKSPACE_MODULE):
    """The Desk route a user opens for ``name`` (never the editor route)."""
    return f"/desk/{slug(module)}/{slug(name)}"


def command_center_route():
    """The app home: the unified workspace every role can open."""
    return workspace_route(COMMAND_CENTER)
