# 架构与数据流

[文档目录](README.md) · [开发与测试](development.md) · [原生助手](../native/shell_helper/README.md)

应用由 PySide6 桌面窗口、Python 服务、SQLite 数据库和一个可选的 Windows 资源管理器助手组成。完整模式和轻量模式共享同一套服务，切换窗口无需重新加载数据库。

## 从哪里读起

入口 [__main__.py](../src/dlsite_organizer/__main__.py) 处理启动参数、语言、单实例和窗口。依赖在 [bootstrap.py](../src/dlsite_organizer/app/bootstrap.py) 中组装。

| 目录 | 职责 |
| --- | --- |
| [ui](../src/dlsite_organizer/ui) | 页面与窗口、预览模型、表格绘制、主题、快捷键和后台任务 |
| [domain](../src/dlsite_organizer/domain) | 编号与名称规则、作品和关联、重命名计划与事务状态 |
| [services](../src/dlsite_organizer/services) | 查询、整理、冲突判断、执行、撤销、历史和设置联动 |
| [providers](../src/dlsite_organizer/providers) | 请求 DLsite，解析作品和关联证据 |
| [persistence](../src/dlsite_organizer/persistence) | SQLite 初始化与升级、元数据、人工判断和操作日志 |
| [app](../src/dlsite_organizer/app) | 配置、资源、应用生命周期、进程通信与请求队列 |

## 从文件夹到一次重命名

1. `FolderScanner` 遍历一层目录或校验显式选择。复用目录项属性，排除隐藏项、系统目录与链接。显式选择要求同一父目录。
2. `OrganizerService` 取得查询与命名设置的快照。相同编号只查一次，`RenamePlanner` 按每个文件夹生成计划，检测重名和路径冲突。
3. 整理页保留整份预览。追加和移除会重新计算冲突，查找只移动当前行。执行范围由用户勾选且状态可执行的行决定。命名等关键设置变化后，旧预览需要刷新。
4. `QuickRenameService` 复用扫描、计划和执行逻辑。拖放到轻量窗口或从右键菜单发起时，以一次选择为一批，整批预检通过才会开始改名。
5. `RenameExecutor` 取得 `MutationGate`，重新检查计划并建立持久化事务。每一步改名前再次核对根目录、来源目录身份和目标占用状态，改名后逐项写入日志。遇到失败会停止，已完成的项目保留记录。

[执行](../src/dlsite_organizer/services/rename_executor.py)与[撤销](../src/dlsite_organizer/services/undo_service.py)共用同一把锁。SQLite 和文件系统无法共同提交事务。如果日志不可写，或上一次操作中断、无法确认最终状态，应用会暂停新的文件变更。可用[历史页](../src/dlsite_organizer/ui/pages/rename_history_page.py)查看记录和当前路径。

### 历史与撤销

`TransactionJournal` 按创建时间和批次 ID 倒序读取，共用这两列组成的索引。历史列表先分页，再查询本页各批次的操作数和第一组名称。标题取自执行时记录的原名，撤销后仍能用同一名称找到批次。

整理页和轻量窗口按最近可撤销批次的摘要显示按钮。历史页按所选批次的详情显示操作。确认框和执行器共用撤销的筛选与倒序规则，跳过改名失败或已恢复的项目。整批撤销后，`RenameExecutor.reapply` 用已恢复项目的原始路径映射创建新批次，沿用原有预检、逐项写入和预览同步流程。

按历史操作时，服务在 `MutationGate` 内重新读取确认过的批次，按操作记录的自增 ID 检查后续仍生效的改名。新记录在写入改名意图时保存来源目录的设备号、文件索引和可用的创建时间，撤销与重新应用前再次比对。升级前的记录保留空值，无法据此识别应用外同名替换。两个窗口通过 `RuntimeSignals` 同步。

历史页单独在后台检查路径，切换记录时丢弃过期结果。路径存在只说明当前状态，无法据此判断它是否仍是当时的文件夹。时间以 UTC 保存，在界面上转换为本地时间。

## 查询、缓存与关联

- **手动查询**　从编号、文件夹名或 DLsite 作品链接中提取编号。`LookupService` 读取缓存或请求资料，结合翻译、特典与人工判断生成查询结果。刷新会重新请求资料。
- **批量预览**　`organizer_snapshot()` 只取命名所需的资料，`batch_reader()` 每次最多从 SQLite 预读 128 个编号。消费结果时检查有效期，过期或缺失的编号才进入普通查询流程。网络请求按需发起，取消后不会预取后续作品。
- **缓存与历史证据**　最近可用的作品资料和历次观察分开保存。过期缓存是否可在请求失败时使用由设置控制。未来时间戳不能当作新缓存。特典扫描可补充缺失的作品资料，保留普通查询已写入的记录。
- **封面**　独立加载。单次下载限制为 10,000,000 字节，运行期缓存按最近使用顺序淘汰，上限为 256 项或 32 MiB。封面不可用时仍可复制名称和查看作品。
- **关联判断**　明确的翻译信息、历史观察、候选与人工决定分别保留来源。期限特典按本体与特典的组合评估，人工判断优先。详见[关联证据](bonus-evidence-history.md)。
- **范围续查**　[查询服务](../src/dlsite_organizer/services/bonus_search.py)按本体、优先候选、范围批次的顺序共享限速和截止时间。[范围扫描](../src/dlsite_organizer/services/bonus_scan.py)按需生成编号，先查未尝试的编号，最后重试上次的缺口。

## 窗口、线程与退出

控件和页面状态由 Qt 主线程维护。查询、扫描、改名、撤销及路径检查由后台任务执行，通过信号返回进度和结果。保存设置会通知当前服务，已经开始的批次使用自己的快照。

[ApplicationLifecycle](../src/dlsite_organizer/app/application_lifecycle.py) 统一处理窗口切换和退出。退出时先停止接收新请求，等待已接收的任务和两个窗口结束工作，再关闭数据库、释放单实例锁并退出 Qt。

## 资源管理器和单实例

相同数据目录只运行一个主实例。后续实例通过 `QLocalServer` 转交命令。资源管理器每次调用只产生一个请求，原生助手优先使用本地命名管道，必要时通过 `handoff/v1` 持久化交接。回执描述请求是否被接收，改名结果由操作日志记录。

- 原生助手把请求写入 `prepared`，启动同目录主程序成功后才移入 `pending`。启动失败时保留到 `recoverable`。命令行只携带内部启动标志与请求 ID。
- Python 与 C++ 发布者通过 `publication.lock` 分配递增序号。主实例按发布顺序领取批次，队列已满时暂停。没有序号的旧请求优先，按 ID 排序。
- 主实例先持久化领取记录，再把请求提交给 `QuickActionController`。同一 ID 的重复请求不会再次执行。重启后，对已接收但执行结果不明的请求保留 `indeterminate` 状态，避免重复改名。已安全结束的交接记录保留七天。

协议与故障处理见 [single_instance.py](../src/dlsite_organizer/app/single_instance.py)、[durable_handoff.py](../src/dlsite_organizer/app/durable_handoff.py) 和[原生协议说明](../native/shell_helper/README.md)。
