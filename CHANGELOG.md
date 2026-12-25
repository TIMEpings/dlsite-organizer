# 更新记录

## v1.6.0（未发布）

### 整理和查询

- 新吉祥物「收仓」是一只抱着文件夹的仓鼠。应用图标、轻量窗口和“关于与帮助”页都能看到它。界面也沿用了它的配色，蓝色标出主要操作，青绿色标出当前页，浅金色突出生成的名称。
- 重新设计轻量窗口和完整界面。一次拖放可查看逐项结果，快速重命名失败后，可在历史页回看本次运行中的问题。
- 完整窗口按可用屏幕大小启动。窄窗口侧栏收为图标，矮窗口调整插图、搜索栏和表单布局，留出选择目录、执行和撤销的位置。
- 改名和撤销前可直接对照新旧名称。历史批次按原文件夹名区分，多项显示首项和总数。查询页的前进、后退按钮可预览要切换的作品。
- 重命名历史支持撤销指定批次。部分撤销后可继续，全部撤销后可按当时的目标名重新应用。新记录会核对文件夹身份，避免改动后来放到同一路径的其他文件夹。
- 整理页选目录后直接生成预览。按 Ctrl+F 查找作品，F3 切换结果，F8 定位冲突、警告和上次失败的项目。反向查找只高亮目标行，保留所有勾选。
- 批量操作部分完成时保留各项计数。“查看记录”直接定位失败项，重新扫描前可核对原因。
- 查询页支持粘贴 DLsite 作品链接和文件夹名。标题和文件夹名随窗口折行，单击复制完整名称，也可以拖选或用键盘复制片段，选区不会被延迟复制覆盖。
- 按语言分组展示译者作品，用 Tab 和回车可直接切换版本。返回时保留阅读位置和已填的特典编号。
- 特典搜索实时显示编号范围和数量。搜索明细与判断依据可分别展开，取消续查或确认配对后保留查找进度。
- 命名设置可用示例、缺少部分资料的作品或最近查询结果预览。按 Ctrl+S 保存，按 F1 查看快捷键。

### 性能和修复

- 修复首次切换模式时窗口尺寸不对、拖动标题栏后窗口突然变宽的问题。切回已调整过的窗口时保留它的大小。
- 修复首次悬停可能只显示透明框的问题。过长的文件夹名和路径会在提示框内换行。
- 拖入文件夹时只在进入窗口和松手时检查目录，移动鼠标不再反复读盘。
- 若确认期间的快速重命名使预览过期，完整窗口会停止执行旧预览。
- 加快目录扫描、追加预览、缓存批量读取和撤销记录查找。大批预览中，全选后也能快速切换当前行。特典搜索复用活动索引，按批次保存配对。历史页在后台检查路径，浏览批次无需等待磁盘响应。
- 重命名或撤销前只列一次目录，逐项执行时重新检查。整批被阻止时会标明具体原因，撤销冲突记录一次写入。
- 限制封面下载大小与内存占用。封面加载失败时，已查到的资料仍然可用。
- 修复特典登记日期容差未即时生效、系统时钟回拨后缓存误判和日期模板校验问题。
- 改名前重新核对目录身份，修复链接路径、失效目录联接和重名目标的边界情况。升级时为已有 SQLite 数据库补充索引。

## v1.5.0

- 查询页可主动查找期限特典并识别历史候选；本体与特典可双向跳转。活动仍有效且标题、社团、登记日期等证据交叉吻合时，可保存高置信关联。历史或证据不足的候选可人工确认、拒绝或退回待审；人工判断优先。
- 新增翻译语言版本发现和查询历史前进／后退；改进作品元数据及封面缓存。特典扫描可补充普通查询缓存，但不会覆盖普通查询写入的条目。
- 特典搜索支持非线性 RJ 范围滑块、自定义正负偏移和分段续查；优先复用本地证据及仍有效的缓存，保留已筛查结果。
- 设置中可控制 Explorer 右键快速重命名后是否自动唤醒轻量窗口。改进单实例命令、原生 Helper 回执及持久化请求处理，修复退出和窗口切换中的稳定性问题。
- 继续兼容现有 SQLite 数据；升级时补充特典证据字段。建议在升级前备份数据库和配置。

特典发现依赖 DLsite 的非公开 AJAX 接口，可能因接口变化、缺失记录或请求失败而受限。每次搜索至多发起 1 次本体查询、5 次优先候选查询；maniax 范围搜索最多 20 批，每批至多 5 个 RJ，批请求串行且开始时间至少间隔 10 秒，4 分钟后不再发起新的范围请求。历史特典可能已不再公开展示，也可能无法从 AJAX 取得；未找到不代表从未存在。范围覆盖数字来自离线样本，只用于选范围，不能作为实际发现率。高置信关联是应用对证据的判断，并非 DLsite 官方确认。

## v1.4.0 — 2026-10-29

### 新增功能

- 完整模式采用新的侧边导航和 Windows 集成标题栏，常用页面与底部的设置、关于入口更清晰。
- 整理预览新增批量设置执行勾选，以及 Delete 键和右键菜单移除预览项的快捷操作；移除仅影响预览，不删除磁盘目录。

### 功能改进

- 整理页改为表格与项目详情结合的审阅工作区，分别呈现高亮项目、执行勾选、状态摘要和操作进度。
- 重命名及撤销后按当前预览范围刷新结果；追加或移除项目后重新检查相关冲突，避免遗漏仍被占用的目标或保留过期冲突。
- 重命名历史改进事务列表、操作详情、状态图标和路径复制，并将当前文件系统观察与历史日志事实分开展示。
- 查询页突出作品编号、标题和格式化名称，改进封面、复制入口与窄窗口布局；轻量模式、设置和关于页统一视觉与焦点反馈。
- 优化批量重命名规划和本地关系查询，减少重复目录遍历与无关历史数据读取；候选关系仍为非确认信息，判断策略不变。

### 问题修复

- 修复运行中保存命名、语言、超时和缓存设置后的应用不一致；新操作使用新配置，已开始的批次保持同一份配置，过期整理预览必须重新生成。
- 修复数值设置在界面和保存过程中被截断或丢失精度，以及恢复默认设置时意外替换自定义数据库路径的问题。
- 撤销前先持久化撤销意图，并在每次反向改名前再次检查目录身份与目标占用；中断或日志失败时保留恢复状态并阻止后续不安全操作。
- 改进本地请求异常与连接清理，以及 Python 与原生 Helper 的持久化请求排序、重试和去重记录处理；不承诺所有 Explorer 场景均已验证。
- 修复完整模式未显示 Quick Rename 失败、轻量模式部分撤销结果提示不准确，以及控制器忙碌期间撤销资格显示不一致的问题。
- 修复关于页检查更新时的键盘焦点保持、回车激活和响应式布局；改进设置页中文标题字体及 Explorer 操作按钮的悬停、焦点反馈。
- 修复可选 greenlet 未安装时打包许可证审计错误拒绝构建的问题；实际包含该依赖时仍要求匹配的原始许可证。

### 兼容性与升级说明

- 支持沿用现有配置和 SQLite 数据；数据库初始化会补充撤销状态及起止时间三个可空字段，不要求重建资料库。升级前建议备份配置与数据库。
- 新版恢复保护依赖新增的撤销状态；存在未解决事务时，请保留新版与原数据进行检查，不要用旧版继续重命名或撤销。升级兼容性不代表支持降级。
- Explorer 多选、每批最多 32 项、整批拒绝超限、一次批处理对应一次撤销，以及当前用户注册约定均沿用旧版。便携目录移动后仍需在设置中显式更新注册。
- 更新检查仍由用户手动触发，不自动安装；本次没有更改项目依赖声明或引入新的运行时依赖。

### 已知限制

- 历史间歇性无响应风险尚未确认根因或彻底消除；已通过的启动与退出观察不代表所有场景均无此风险。
- Explorer/Helper 的全部冷启动、已有实例、多选边界与排队组合，以及所有拖放路径尚未完整验证。
- 不同显示缩放、多显示器、放大字体和屏幕阅读器尚未完成全面验证；小工作区的完整可用性仍有验证限制。
- 过期限定特典关系的自动恢复或识别仍未实现。

## v1.3.1 — 2026-09-26

### 改进

- 重命名历史改为固定行高的操作概览和完整选中项详情，长路径与错误不再扩展表格行。
- 事务列表显示状态图标、文字和本地秒级时间；详情保留数字 UTC 偏移，事务 ID 移至技术信息。
- 调整历史页分栏与窄宽度下的路径显示，保留复制完整路径的入口。

## v1.3.0 — 2026-09-26

### 新增

- 新增“重命名历史”页，可分页查看已保存的重命名事务、操作结果、撤销结果和恢复信息。
- Organizer 可从未解决事务提示直接打开对应的事务详情。

### 安全与可靠性

- 历史页只读；当前文件系统观察与持久化 journal 事实分开展示，不将路径存在解释为原目录身份，也不自动恢复或修改事务。
- 保持未解决事务对新的重命名和撤销操作的阻止。

## v1.2.1 — 2026-09-25

### 修复

- 修复应用启动期间通过资源管理器右键执行 Quick Rename 时，所选文件夹偶发丢失或操作失败的问题。

## v1.2.0 — 2026-09-03

### 新增

- Explorer 右键快捷重命名支持多文件夹选择。

### 改进

- 一次 Explorer 多选作为一个批处理事务处理，并沿用同一套 Quick Rename、journal 和 Undo 流程。
- portable package 包含独立原生 x64 Shell helper；helper 不在 `explorer.exe` 内加载 Python/PySide，且没有可见控制台窗口。

### 安全与可靠性

- 一次撤销可以恢复整个多文件夹批次；批次最多处理 32 个文件夹，超过上限时整批拒绝。
- Explorer 独立请求不会被时间窗口合并；helper 仅负责选择传递和本地 IPC，不是 daemon 或后台服务。

## v1.1.0 — 2026-09-01

- Added: manual update check from the About page using the public GitHub Releases API.
- Changed: Lightweight mode now uses a more compact unified drop/recent-operation surface.
- Changed: one active application instance per user/profile now owns normal activation and Explorer
  Quick Rename forwarding; rapid Quick Rename actions are serialized in the primary application.
- Fixed: the recent-operation presentation stays compact after Undo.

## v1.0.0 — 2026-08-31

首个 Windows standalone release。该版本冻结 feature behavior，并聚焦 packaging、
upgrade safety、documentation 和 launch validation。

- RJ lookup with normalized DLsite metadata and cover retrieval.
- Metadata cache and append-only observation/history storage.
- Current and historical confirmed translation relations with separate provenance.
- Folder scan and safe formatting of proposed names.
- Safe rename workflow with preview, explicit confirmation, preflight, durable
  journal, crash/recovery states, and Undo.
- Candidate relations using `same-maker-same-date v1`, kept non-confirmed and
  without score or probability.
- Local Manual Review and Review Queue history, including review-time evidence.
- Evaluation support for review history and derived datasets. The 24-pair Pilot
  documents workflow and taxonomy use; it is not an accuracy or precision evaluation.
- Bonus observation preservation from v0.10.3 onward, including the distinction
  between `NULL` unknown/legacy evidence and an explicitly empty bonus list.
- Transient bonus evidence preservation; no automatic recovery or detection of
  expired limited-bonus relations.

Candidate is derived/non-confirmed. The candidate policy remains
`same-maker-same-date v1`; it does not auto-confirm or learn from labels.
Automatic recovery/detection of expired limited-bonus relations is not implemented.

## 0.10.3 — 2026-08-30

- Preserve normalized bonus metadata observations in historical SQLite rows.
- Keep legacy `bonus_evidence_json = NULL` distinct from explicit `bonuses: []`.
- Do not infer or create bonus relations from transient observations.

## 0.10.2

- Add the local candidate Review Queue and expanded Manual Review taxonomy.
- Preserve candidate policy provenance and review-time evidence.

## 0.10.1

- Add the derived evaluation dataset workflow for manual review history.

## 0.10.0

- Add historical confirmed translation relation queries over metadata observations.

## 0.9.0

- Add explainable, non-scored relation candidates from local metadata.

## 0.5–0.8

- Add persistent metadata cache, append-only observations, and stale-cache
  fallback behavior.
- Harden provider parsing and explicit translation topology handling.
- Add safe Organizer preview, durable rename execution, crash recovery, and Undo.

## 0.1–0.4

- Bootstrap the desktop application, manual RJ lookup, DLsite metadata parsing,
  local folder scanning, naming, and the first safe rename preview flow.
