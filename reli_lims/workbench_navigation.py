"""Native Workspace home, three business centers and compatible field presentation."""
import json
import re
from pathlib import Path
import frappe

from reli_lims.crm_navigation import (
    add_missing_shortcut_blocks,
    convert_workspace,
    is_crm_doctype_row,
    merge_crm_shortcuts,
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
WORKSPACE_ROOT = Path(__file__).parent / "reli_lims" / "workspace"
COMMERCIAL_WORKSPACE_JSON = (WORKSPACE_ROOT / "commercial_intake_center"
                             / "commercial_intake_center.json")
CENTER_WORKSPACE_FOLDERS = ("commercial_intake_center", "laboratory_capability_center",
                            "testing_fulfillment_center")
# 三个中心页不再自带「返回 RELI LIMS V2」：侧栏首页入口已经覆盖这件事，
# 页面里再来一条就是第二套页头（reli-lims#87）。
RETIRED_SHORTCUT_LABELS = frozenset({"返回 RELI LIMS V2"})
SHORTCUT_SIGNATURE_FIELDS = ("label", "type", "link_type", "link_to", "url", "doc_view", "color")


def _signature(rows):
    return [
        {field: row.get(field) or "" for field in SHORTCUT_SIGNATURE_FIELDS}
        for row in rows
    ]


def plain_text(html):
    """Block text without markup, used to recognise the page's own title."""
    return re.sub(r"<[^>]+>", "", html or "").strip()


def clean_center_page(shortcuts, blocks, definition, retired=RETIRED_SHORTCUT_LABELS):
    """Drop the page's own title block and the retired home shortcut.

    Pure function so the offline tests can prove idempotency without a site.
    Admin-added shortcuts and blocks are left untouched: only the two known
    duplicates are removed.
    """
    titles = {(definition.get("title") or "").strip(),
              (definition.get("label") or "").strip()} - {""}
    kept_shortcuts = [row for row in shortcuts if row.get("label") not in retired]
    kept_blocks = []
    for block in blocks:
        data = block.get("data") or {}
        if block.get("type") == "shortcut" and data.get("shortcut_name") in retired:
            continue
        if block.get("type") == "header" and plain_text(data.get("text")) in titles:
            continue
        kept_blocks.append(block)
    return kept_shortcuts, kept_blocks


def merge_canonical_links(current, canonical):
    """把定义里新增的卡片链接补进站点，已存在的不动。

    ``enforce_crm_navigation`` 原来只处理 CRM 入口，社区的商务中心因此停在
    旧卡片（客户/地址/销售订单）上，缺「报价单」。这里按 canonical 的顺序补齐
    缺失的 Link 行：插在它在 canonical 里的前一条之后，保持「地址 → 报价单 →
    销售订单」的阅读顺序；管理员自行加的行原样保留，函数幂等。
    """
    rows = [dict(row) for row in current or []]
    keys = {(row.get("type"), row.get("link_to"), row.get("label")) for row in rows}
    previous_key = None
    for expected in canonical or []:
        key = (expected.get("type"), expected.get("link_to"), expected.get("label"))
        if key in keys:
            previous_key = key
            continue
        if expected.get("type") != "Link":
            previous_key = key
            continue
        position = 0
        if previous_key is not None:
            for index, row in enumerate(rows):
                if (row.get("type"), row.get("link_to"), row.get("label")) == previous_key:
                    position = index + 1
        rows.insert(position, dict(expected))
        keys.add(key)
        previous_key = key
    return rows


def enforce_crm_navigation():
    """把商务中心的 CRM 入口固定为唯一的「打开 CRM」，避免站点旧数据退回 Desk 表单。

    只处理 CRM 入口：标签已不再属于 canonical 的 /crm/ 历史行会被清掉，
    站点管理员新增的非 CRM 卡片与快捷方式保持原样。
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
    # 定义里新增的卡片链接（如商务中心的「报价单」）要补进站点，否则老站点永远少一张卡。
    new_links = merge_canonical_links(new_links, expected.get("links") or [])
    new_shortcuts = merge_crm_shortcuts(current_shortcuts, crm_shortcuts)

    content = prune_content_blocks(
        doc.content or "[]",
        {row.get("label") for row in new_shortcuts},
        {row.get("label") for row in new_links if row.get("type") == "Card Break"},
    )
    content = add_missing_shortcut_blocks(
        content, {row.get("label") for row in new_shortcuts}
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
                              fields=["name", "label", "is_hidden", "sequence_id"],
                              limit_page_length=0):
        # frappe.get_all 返回 dict，不是 Document 对象：用属性访问会 AttributeError，
        # 这曾让整段「隐藏重复工作区」静默失效（Testing Center 一直和 V2 争 sequence 1）。
        name = row["name"]
        if name not in canonical:
            # 重复入口不删除（保留历史链接可用），只在侧边栏隐藏；
            # 同时把序号挪到 99，避免它继续和 RELI LIMS V2 争 sequence 1。
            if row.get("is_hidden") and float(row.get("sequence_id") or 0) == 99:
                continue
            frappe.db.set_value("Workspace", name,
                                {"is_hidden": 1, "sequence_id": 99},
                                update_modified=False)


def enforce_center_pages():
    """让三个中心页只剩 Workspace 自己的页头。

    定义文件里已经删掉「二次标题」区块与「返回 RELI LIMS V2」快捷方式，但
    Workspace 不是 standard doctype，站点上的 content/shortcuts 不会随定义刷新。
    这里按定义把这两类多余项从已有站点清掉，不碰管理员自行添加的其他行。
    """
    for folder in CENTER_WORKSPACE_FOLDERS:
        definition = json.loads((WORKSPACE_ROOT / folder / f"{folder}.json")
                                .read_text(encoding="utf-8"))
        name = definition["name"]
        if not frappe.db.exists("Workspace", name):
            continue
        doc = frappe.get_doc("Workspace", name)
        shortcuts = [row.as_dict() for row in doc.get("shortcuts") or []]
        blocks = json.loads(doc.content or "[]")
        new_shortcuts, new_blocks = clean_center_page(shortcuts, blocks, definition)
        if _signature(shortcuts) == _signature(new_shortcuts) and blocks == new_blocks:
            continue
        doc.set("shortcuts", new_shortcuts)
        doc.content = json.dumps(new_blocks, ensure_ascii=False, separators=(",", ":"))
        doc.save(ignore_permissions=True)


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
    enforce_center_pages()
    enforce_workspaces()
    frappe.clear_cache()
