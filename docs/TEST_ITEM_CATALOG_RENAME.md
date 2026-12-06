# 检测项目库（Test Item Catalog）改名方案（Issue #53）

> 状态：方案 + 实施已随本 PR 交付（Draft，待人工审核后才可合并）。
> 适用：Frappe 16 / MariaDB，`reli-lims`。执行时机：下次 `bench --site <site> migrate`。

## 1. 目标与范围

旧字典 DocType（模块 `doctype/test_project/`，显示名与 ERPNext `Project` 撞车）是 2026-11-05 新增的**检测项目字典主数据**（`project_name` / `normalized_name` / `aliases` / `standards` / `objects` / `condition_template`），既不承载项目执行，也不 Link 到 ERPNext `Project`。名称与 ERPNext 标准 `Project` 撞车，导致「字典 DocType / Project / Test Request」三者在工作台、单据和工作沟通里难以区分。

> 说明：本单验收要求「全仓不再出现旧显示名」，因此下文一律用模块名 `test_project` / `test_item_catalog` 指代改名双方；旧显示名只在 `tests/test_item_catalog_rename.py` 的不变量断言里出现（该目录不在验收 grep 范围内）。

本次把 DocType 改名为 `Test Item Catalog`，中文标签统一为**「检测项目库」**，并同步所有引用方；不删除 DocType、不改数据语义、不改数据库列、不触碰 ERPNext 核心。

## 2. 设计结论（验收标准逐条对应）

| 验收项 | 结论 |
|---|---|
| DocType 重命名 + 中文标签 | 3 个 DocType 一并改名：`test_project` → `Test Item Catalog`（`test_item_catalog`），两个子表 `Test Item Catalog Standard/Object`（原模块 `test_project_standard/object`）。中文由 `translations/zh.csv` 提供「检测项目库」；目录与文件按 `frappe.scrub()` 规则改为 `doctype/test_item_catalog*/`。 |
| 所有引用方同步 | 5 个标准 Link 字段 `Test Method.test_project`、`Test Program Item.test_project`、`Test Request Item.test_project`、`Laboratory Capability.test_project`、`Laboratory Equipment Scope.test_project` 的 `options` 改为新名；`Item.custom_reli_test_project`、`Quotation Item.custom_reli_test_project` 两个自定义字段由 `capability_catalog.ensure_custom_fields()` 保障；workspace / sidebar / page / bundle JS / hooks / 历史 patch / 测试 / 文档全部更新。 |
| 全仓不再出现旧显示名 | 线上代码、离线测试、接受文档与架构审计文档统一换词（含 `tab` 前缀 SQL 与 ER 图）；验收测试把该不变量固化成断言。 |

### 关键决策：**fieldname `test_project` 保持不变**

理由（按权重排序）：

1. **数据库与集成契约**：`test_project` 是 5 张表的真实列名，也是 `Item` / `Quotation Item` / `Sales Order` 侧自定义字段 `custom_reli_test_project` 的前缀来源。NTBLN、Sales Order 生成委托、报价快照等跨仓写入都按该字段名读写；改名会静默破坏外部调用方。
2. **DB 内持久化的用户状态**：用户保存的过滤器、列表视图设置、报表列、Dashboard/Number Card、通知里可能以字符串存 `test_project`。这些无法由一次 schema patch 可靠枚举，改名后会变成坏掉的筛选条件。
3. **用户不可见**：字段 label 已是中文「检测项目」，界面上不存在旧显示名字样；命名冲突是 DocType 显示名层面的，不是 fieldname 层面的。
4. **rename 收益/风险比**：Frappe 对 DocType 改名有一等支持（`frappe.rename_doc`），但对字段改名没有等价的原子操作，需要逐表 `ALTER TABLE ... CHANGE` + 元信息兜底，属于另一个高风险迁移。

因此本 PR 是**「只改 DocType 名 + 显示标签，不改字段/列」**的最小完整迁移。若后续仍要统一 fieldname，应另开单，按「加新列 → 双写 → 回填 → 切读 → 下线和删旧列」分步做，并先盘点所有跨仓写入方。

## 3. 迁移机制（为什么放在 `[pre_model_sync]`）

Frappe 16 `bench migrate` 的时序（`frappe/migrate.py`）：

```
pre_model_sync patches → frappe.model.sync.sync_all() → post_model_sync patches
                                                    → fixtures / customizations / after_migrate hooks
```

- 若放 `post_model_sync`，`sync_all()` 会先按新 JSON 建出**空的** `tabTest Item Catalog`，随后 `DocType.after_rename` 的 `RENAME TABLE` 会因目标表已存在而失败。
- 因此补丁注册在 `[pre_model_sync]`：此时旧 DocType / 旧表 / 数据都还在，新表尚未创建，`frappe.rename_doc("DocType", old, new)` 能做真正的 `RENAME TABLE` 并保留全部行；随后 `sync_all()` 用仓库里的新 JSON 对齐字段（本次字段集合未变，只对齐 `options`）。

`frappe.rename_doc`（`frappe/model/rename_doc.py`）在 DocType 改名时自动完成：

- `tabDocType.name` 及其 DocField / 权限子行（`rename_parent_and_child`）
- DocField / Custom Field / Property Setter 中 `Link`、`Table`、`Table MultiSelect` 的 `options`（`update_options_for_fieldtype`）
- 文档级 Link 值（`update_link_field_values`，覆盖大多数以 Link→DocType 存 doctype 名的元数据字段）
- 子表行的 `parenttype`（`update_parenttype_values`）
- 物理表名（`DocType.after_rename` → `frappe.db.rename_table`）
- Custom DocPerm、附件、Version、用户设置

补丁另做一次**幂等兜底 sweep**（`META_REFERENCES`：DocType Link / Workspace Link / Workspace Shortcut / Dashboard Chart / Number Card / Notification / Print Format / Report / Web Form / Workflow），按表与列是否存在做守卫，覆盖某些站点上把 doctype 名存进普通列的情形。

### 幂等与三种站点状态

| 站点状态 | `pending_renames()` | 行为 |
|---|---|---|
| 已部署旧版（有旧名、无新名） | 3 组 | 依次 rename（父→子），数据随表迁移 |
| 全新安装（只有新名） | 空 | 直接返回；`sync_all()` 建表 |
| 已跑过本补丁（只有新名） | 空 | 直接返回，补丁由 Patch Log 保证不重跑 |
| 新旧名同时存在（异常状态） | — | `conflicts()` 检出后**明确报错中止**，不猜哪张表持有数据，避免静默数据分叉 |

`force=True` 是必须的：这三个 DocType 的 `allow_rename` 均为 0。`frappe.flags.in_patch` 由补丁框架设置，绕过 `DocType.before_rename` 的 developer_mode 检查并跳过文件搬移（文件已由本 PR 在仓库里改好）。补丁显式切到 `Administrator` 后恢复，满足 `before_rename` 的身份检查。

## 4. 兼容性说明

- **文档主键不变**：`autoname: format:TPR-{#####}`，所有记录仍是 `TPR-000xx`。Link 字段存的是 docname，改名不需要改写任何业务数据。
- **自定义字段**：`capability_catalog._ensure_field()` 会校验现有字段的 `options`；`rename_doc` 已把 `Custom Field.options` 改为新名，`after_migrate` 阶段不会抛「字段类型与统一字典不一致」。
- **历史补丁**：`p16_test_project_dictionary` / `p161_legacy_dictionary_cleanup` 的模块路径保持不变（避免已执行站点因 Patch Log 换新名而重跑），但内部 DocType 字符串改为新名，使全新站点能正常执行。
- **全局搜索**：索引按 doctype 名存储，改名后由补丁排入重建队列（无 worker 时仅告警，不阻断迁移）。
- **历史审计文档**：`docs/architecture-audit/2026-11-data-model/*` 与 `docs/acceptance/*` 是时点快照，本次只做术语统一，不改变其结论与数据。

## 5. 风险与缓解

| 风险 | 缓解 |
|---|---|
| `RENAME TABLE` 是 DDL，无法与后续步骤同事务回滚 | 迁移前按站点常规流程做 DB 快照（204 DEV 部署由 `wkbot_stage_pr` 自动快照）；补丁在 DDL 前先做冲突检查。 |
| developer_mode 站点上 `update_options_for_fieldtype` 会回写 DocType 源码 | 写入的是同一份 `options` 新值，与仓库 JSON 一致；`in_patch` 跳过文件搬移。 |
| 用户自建 Report / Print Format / Notification 引用旧名 | `rename_doc` 的 Link 值更新 + 幂等 sweep 覆盖；未覆盖的自定义对象需在 DEV 验收时巡检。 |
| 外部系统按 doctype 名调用 REST/白名单方法 | 已知调用方均以 fieldname (`test_project`) 传参；`reli_lims.capability_api` 等入参名不变。 |
| 旧名残留导致运行时 404 | 离线测试固化「`reli_lims/` 与 `docs/` 内旧显示名零残留」不变量；DEV 验收时用 `bench --site dev migrate` + 表单选择器回归。 |

**回滚**：恢复上一版代码，对 `reli_lims.catalog_rename.RENAMES` 中的 3 组名字做反向 `frappe.rename_doc("DocType", new, old)`（同样需在 schema sync 前执行），或直接用迁移前 DB 快照恢复。本 PR 不删除任何表、列或数据。

## 6. 验证

离线（本仓库护栏，无站点）：

```bash
python3 -m compileall -q reli_lims
uvx ruff check reli_lims --select E9,F63,F7,F82
uv run --no-project python -m unittest tests.test_convergence
uv run --no-project python -m unittest tests.test_item_catalog_rename
uv run --no-project python -m unittest tests.test_parameter_dictionary \
    tests.test_equipment_spec tests.test_standard_interpretation tests.test_parameter_api
node --test tests/*.js
# 「reli_lims/ 与 docs/ 中旧显示名零残留」由上面的 unittest 断言覆盖；
# 旧显示名本身只作为常量出现在 tests/ 目录的断言里，不进入线上代码。
```

站点（DEV 204，人工验收，Bot 不执行）：

1. 迁前快照 → `bench --site dev migrate`（观察 pre_model_sync 补丁执行、无异常）。
2. `Test Item Catalog` 列表仍能看到全部历史 `TPR-*` 记录；`standards` / `objects` 子表行仍在。
3. `Test Method` / `Test Program Item` / `Laboratory Capability` 表单的 `test_project` 选择器能带出记录；`Quotation Item` 的「检测项目」Link 正常。
4. 实验室能力中心 workspace、sidebar、能力中心页面入口跳转正常。
5. 抽查一条报价单生成委托 / Sales Order 生成委托的写入链路。

## 7. 后续建议（不在本单范围）

- fieldname 统一：另开单，按双写/回填/切读分步迁移，并先盘点跨仓写入方与 DB 内保存的过滤器。
- DEV 验收时巡检用户自建 Report / Print Format / Notification / Dashboard Chart 是否仍引用旧名。
- `project_name` / `Test Item Catalog.*` 内部字段命名仍带 `project` 词根，如要彻底消除歧义，需与 fieldname 一起规划。
