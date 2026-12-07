"""表单工具栏分组守卫：public/js 里的自定义按钮必须挂到分组下拉上（reli-lims#81）。

Frappe 的 `frm.add_custom_button(label, action, group)` 第三个参数会把按钮收进
一个下拉按钮里。缺了这个参数，按钮就平铺到工具栏一级，几十个按钮挤在标题行上，
和官方表单长得不一样。这里做静态守卫：所有调用都必须带 group，且分组名符合约定。
"""

import re
import unittest
from pathlib import Path

JS_DIR = Path(__file__).resolve().parent.parent / "reli_lims" / "public" / "js"

# 文件 → {按钮文案: 分组名}
EXPECTED = {
    "document_output.js": {"生成文档": "文档", "最近生成文档": "文档"},
    "sales_order_testing.js": {"选择检测服务": "订单", "来源报价": "订单", "重试生成检测委托": "订单"},
    "quotation_acceptance.js": {"在 CRM 中打开": "客户", "记录客户接受": "客户"},
    "capability_request.js": {"选择检测能力": "能力", "从报价导入项目": "能力"},
    "capability_quotation.js": {"选择检测服务": "订单"},
}


def _iter_calls(source: str, name: str):
    """产出每次 `name(` 调用括号内的原文（跳过字符串与注释中的出现）。"""
    i = 0
    length = len(source)
    while i < length:
        if source[i] in "\"'`":
            quote = source[i]
            i += 1
            while i < length and source[i] != quote:
                i += 2 if source[i] == "\\" else 1
            i += 1
            continue
        if source.startswith("//", i):
            i = source.find("\n", i) + 1 or length
            continue
        if source.startswith("/*", i):
            end = source.find("*/", i)
            i = length if end < 0 else end + 2
            continue
        if source.startswith(name + "(", i):
            depth, start = 0, i + len(name)
            j = start
            while j < length:
                ch = source[j]
                if ch in "\"'`":
                    quote = ch
                    j += 1
                    while j < length and source[j] != quote:
                        j += 2 if source[j] == "\\" else 1
                elif ch == "/" and source.startswith("//", j):
                    j = source.find("\n", j) + 1 or length
                    continue
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        yield source[start + 1 : j]
                        break
                j += 1
            i = j + 1
            continue
        i += 1


def _split_args(text: str):
    """把调用参数按顶层逗号切开（字符串、模板串、嵌套括号与注释内部不切）。"""
    args, depth, current, i = [], 0, [], 0
    while i < len(text):
        ch = text[i]
        if ch in "\"'`":
            quote = ch
            current.append(ch)
            i += 1
            while i < len(text) and text[i] != quote:
                current.append(text[i])
                if text[i] == "\\" and i + 1 < len(text):
                    i += 1
                    current.append(text[i])
                i += 1
            current.append(quote)
        elif ch in "([{":
            depth += 1
            current.append(ch)
        elif ch in ")]}":
            depth -= 1
            current.append(ch)
        elif ch == "," and depth == 0:
            args.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
        i += 1
    tail = "".join(current).strip()
    if tail:
        args.append(tail)
    return args


def _label_of(arg: str) -> str:
    """按钮文案取第一个参数里的中文字面量，如 `__("来源报价") + " " + name` → 来源报价。"""
    literals = re.findall(r"[\"'`]([^\"'`]*)[\"'`]", arg)
    return literals[0] if literals else ""


class FormToolbarGroupTest(unittest.TestCase):
    def test_every_custom_button_is_grouped(self):
        for filename in sorted(EXPECTED):
            source = (JS_DIR / filename).read_text(encoding="utf-8")
            calls = list(_iter_calls(source, "frm.add_custom_button"))
            self.assertTrue(calls, f"{filename} 应该至少有一个自定义按钮")
            for call in calls:
                args = _split_args(call)
                self.assertGreaterEqual(
                    len(args), 3, f"{filename} 的 add_custom_button 缺少 group：{args[0]}"
                )
                group = _label_of(args[2])
                self.assertTrue(
                    group, f"{filename} 的分组名必须是非空字面量，实际：{args[2]!r}"
                )
                label = _label_of(args[0])
                self.assertEqual(
                    EXPECTED[filename].get(label), group,
                    f"{filename} 的「{label}」应归入「{EXPECTED[filename].get(label)}」，实际「{group}」",
                )

    def test_no_ungrouped_button_left_in_public_js(self):
        """任何一个 public/js 文件里都不允许出现第 2 个参数就结束的调用。"""
        for filename in sorted(EXPECTED):
            source = (JS_DIR / filename).read_text(encoding="utf-8")
            for call in _iter_calls(source, "frm.add_custom_button"):
                self.assertEqual(
                    len(_split_args(call)), 3,
                    f"{filename} 存在参数数量不是 3 的调用：{call.strip()[:60]}",
                )

    def test_group_names_are_stable(self):
        """分组名是界面文案，改动会让工具栏分组漂移，必须先改这里。"""
        used = set()
        for filename in sorted(EXPECTED):
            source = (JS_DIR / filename).read_text(encoding="utf-8")
            for call in _iter_calls(source, "frm.add_custom_button"):
                args = _split_args(call)
                if len(args) >= 3:
                    used.add(_label_of(args[2]))
        self.assertEqual(used, {"文档", "订单", "客户", "能力"})


if __name__ == "__main__":
    unittest.main()
