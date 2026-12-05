"""Native Workspace home, three business centers and compatible field presentation."""
import json
from pathlib import Path
import frappe

from reli_lims.crm_navigation import (
    convert_workspace,
    is_crm_doctype_row,
    prune_content_blocks,
    prune_empty_cards,
)
from reli_lims.v2_setup import COMMAND_CENTER, install_v2_command_center

# 三中心 + 首页是唯一的公开入口。label 决定侧边栏文案，name 决定路由，
# 因此 name 保持不变，只统一 label/title/顺序/可见性。
CENTER_WORKSPACES = (
    (COMMAND_CENTER, COMMAND_CENTER, 1.0),
    ("Commercial Intake Center", "1 · 商务中心", 2.0),
    ("Laboratory Capability Center", "2 · 能力中心", 3.0),
    ("Testing Fulfillment Center", "3 · 履约中心", 4.0),
)

COMMERCIAL_WORKSPACE = "Commercial Intake Center"
COMMERCIAL_WORKSPACE_JSON = (Path(__file__).parent / "reli_lims" / "workspace"
                             / "commercial_intake_center" / "commercial_intake_center.json")
SHORTCUT_SIGNATURE_FIELDS = ("label", "type", "link_type", "link_to", "url", "doc_view", "color")


def _signature(rows):
    return [
        {field: row.get(field) or "" for field in SHORTCUT_SIGNATURE_FIELDS}
        for row in rows
    ]


def enforce_crm_navigation():
    """把商务中心的 CRM 入口固定为 FCRM URL，避免站点旧数据退回 Desk 表单。

    只改 CRM 入口：站点管理员新增的非 CRM 卡片与快捷方式保持原样。
    """
    if not frappe.db.exists("Workspace", COMMERCIAL_WORKSPACE):
        return
    expected = convert_workspace(
        json.loads(COMMERCIAL_WORKSPACE_JSON.read_text(encoding="utf-8"))
    )
    crm_shortcuts = {
        row.get("label"): row for row in expected.get("shortcuts") or []
        if (row.get("type") == "URL" and str(row.get("url", "")).startswith("/crm/"))
    }
    doc = frappe.get_doc("Workspace", COMMERCIAL_WORKSPACE)
    current_links = [row.as_dict() for row in doc.get("links") or []]
    current_shortcuts = [row.as_dict() for row in doc.get("shortcuts") or []]

    new_links = prune_empty_cards(
        [row for row in current_links if not is_crm_doctype_row(row)]
    )
    new_shortcuts = []
    replaced = set()
    for row in current_shortcuts:
        if is_crm_doctype_row(row) and row.get("label") in crm_shortcuts:
            new_shortcuts.append(crm_shortcuts[row["label"]])
            replaced.add(row.get("label"))
        else:
            new_shortcuts.append(row)
    for label, row in crm_shortcuts.items():
        if label not in replaced:
            new_shortcuts.append(row)

    content = prune_content_blocks(
        doc.content or "[]",
        {row.get("label") for row in new_shortcuts},
        {row.get("label") for row in new_links if row.get("type") == "Card Break"},
    )
    if (_signature(current_links) == _signature(new_links)
            and _signature(current_shortcuts) == _signature(new_shortcuts)
            and (doc.content or "[]") == content):
        return
    doc.set("links", new_links)
    doc.set("shortcuts", new_shortcuts)
    doc.content = content
    doc.save(ignore_permissions=True)


def enforce_workspaces():
    """把四个入口收敛为唯一形态，并隐藏历史遗留的重复工作区。"""
    canonical = {name for name, _, _ in CENTER_WORKSPACES}
    for name, label, sequence in CENTER_WORKSPACES:
        if not frappe.db.exists("Workspace", name):
            frappe.throw(f"缺少工作区 {name}，请检查模块安装是否完整。")
        current = frappe.db.get_value("Workspace", name,
                                      ["label", "title", "sequence_id", "is_hidden", "public"],
                                      as_dict=True)
        changes = {}
        if (current.get("label") or "") != label:
            changes["label"] = label
        if (current.get("title") or "") != label:
            changes["title"] = label
        if float(current.get("sequence_id") or 0) != sequence:
            changes["sequence_id"] = sequence
        if current.get("is_hidden"):
            changes["is_hidden"] = 0
        if not current.get("public"):
            changes["public"] = 1
        if changes:
            frappe.db.set_value("Workspace", name, changes, update_modified=False)
    for row in frappe.get_all("Workspace", filters={"module": "Reli LIMS"},
                              fields=["name", "label", "is_hidden"], limit_page_length=0):
        if row.name not in canonical and not row.is_hidden:
            # 重复入口不删除（保留历史链接可用），只在侧边栏隐藏。
            frappe.db.set_value("Workspace", row.name, {"is_hidden": 1}, update_modified=False)


def after_migrate():
    directory = Path(__file__).parent / "templates" / "workbench"
    values = {"html": (directory / "home.html").read_text(),
              "style": (directory / "home.css").read_text(),
              "script": (directory / "home.js").read_text(), "private": 0}
    name = "Reli Three Centers"
    if frappe.db.exists("Custom HTML Block", name):
        block = frappe.get_doc("Custom HTML Block", name)
        block.update(values)
        block.save(ignore_permissions=True)
    else:
        frappe.get_doc(dict(doctype="Custom HTML Block", name=name, **values)).insert(ignore_permissions=True)
    home = frappe.get_doc("Workspace", "Testing Center")
    home.set("custom_blocks", [{"custom_block_name": name, "label": name}])
    home.content = frappe.as_json([{"id": "reli-three-centers", "type": "custom_block",
                                  "data": {"custom_block_name": name, "col": 12}}])
    home.save(ignore_permissions=True)
    for field in ("custom_reli_test_method",):
        custom = frappe.db.get_value("Custom Field", {"dt": "Item", "fieldname": field}, "name")
        if custom:
            frappe.db.set_value("Custom Field", custom, {"hidden": 1, "read_only": 1}, update_modified=False)
    # Workspace.save() 会用 name 回写 label，因此中文标签必须在保存之后收敛。
    install_v2_command_center()
    enforce_crm_navigation()
    enforce_workspaces()
    frappe.clear_cache()
