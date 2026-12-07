"""同一 DocType 被多个 app 重复注册同一个 JS 的离线守卫（reli-lims#73）。

背景：`Quotation` / `Test Request` 的详情页曾整页打不开——`wekona_documents`
与 `suite` 各自在 `hooks.py` 里把 `public/js/document_studio.js` 注册到同一个
DocType，两份脚本顶层都声明 `const DS_SOURCES`，Frappe 把两段脚本拼进同一函数体
执行，直接 `SyntaxError: Identifier 'DS_SOURCES' has already been declared`，
`Form.setup` 中断，表现为 5 个 tab 全部隐藏、表单高度 1px（#46 用 IIFE 做了隔离，
但重复注册本身一直在）。

这类冲突在浏览器里只表现为「页面空白」，很难归因。所以把判据搬到离线：
读取每个已装 app 的 `hooks.py`，若同一个 DocType 上出现了 **同一相对路径** 的
`doctype_js` 且来自两个及以上 app，就判定为冲突并给出可读的冲突对。

只在离线测试/巡检里跑，不做运行时拦截：Frappe 加载脚本发生在浏览器侧，
服务端既拦不住也不该拦。
"""

import runpy

SCRIPT_KEY = "doctype_js"


def read_doctype_js(app_root):
    """读一个 app 的 hooks.py 里注册的 doctype_js；读不了就当它没有注册。"""
    hooks_path = f"{app_root}/hooks.py"
    try:
        hooks = runpy.run_path(hooks_path)
    except (FileNotFoundError, SyntaxError):
        return {}
    registered = hooks.get(SCRIPT_KEY) or {}
    if not isinstance(registered, dict):
        return {}
    return registered


def _scripts_of(value):
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [item for item in value if isinstance(item, str)]
    return []


def _normalize(path):
    """跨 app 比较只认 app 内的相对路径：/assets/x/js/a.js 与 public/js/a.js 视为同一份。"""
    path = path.strip().lstrip("/")
    if path.startswith("assets/"):
        parts = path.split("/")
        path = "/".join(parts[2:]) if len(parts) > 2 else path
    for prefix in ("public/", "js/"):
        if path.startswith(prefix):
            path = path[len(prefix):]
    return path.lstrip("/")


def collect(app_roots):
    """{doctype: [(app, 相对路径), ...]}，按 app 名去重。"""
    registry = {}
    for root in app_roots:
        app = str(root).rstrip("/").split("/")[-1]
        for doctype, value in read_doctype_js(str(root).rstrip("/")).items():
            for script in _scripts_of(value):
                registry.setdefault(doctype, []).append((app, _normalize(script)))
    return registry


def conflicts(app_roots):
    """返回冲突描述列表；空列表表示没有重复注册。"""
    found = []
    for doctype, entries in sorted(collect(app_roots).items()):
        by_script = {}
        for app, script in entries:
            by_script.setdefault(script, set()).add(app)
        for script, apps in sorted(by_script.items()):
            if len(apps) > 1:
                found.append(f"{doctype}: {script} 被 {', '.join(sorted(apps))} 重复注册")
    return found
