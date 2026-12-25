# 在 Windows 上开发

[文档目录](README.md) · [架构](architecture.md) · [发布检查](release-checklist.md)

## 运行源码

在仓库根目录使用 PowerShell 7 和 x64 Python 3.12。下面的命令使用虚拟环境内的解释器，无需激活环境。

```powershell
py -3.12 -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -e ".[dev,package]"
& $py -m dlsite_organizer
```

源码和便携版默认共用当前用户的数据目录与单实例锁。想看界面，或确认两种模式都能启动，可以直接用下面的工具。它们在临时目录中运行，预览使用虚构作品，无需访问 DLsite。

```powershell
& $py tools/preview_desktop.py --output build/desktop-preview
& $py tools/smoke_windows.py
```

### 应用图标和截图

窗口、轻量模式拖放区和“关于与帮助”页共用「收仓」的[透明原图](../assets/branding/app_icon.png)。更新原图后，运行 `& $py tools/build_icon.py` 重新生成 [Windows 多尺寸图标](../assets/branding/app_icon.ico)，再打包。

文档截图使用 125% 缩放。系统缩放为 100% 时，可在运行预览工具前设置 `$env:QT_SCALE_FACTOR = "1.25"`。预览工具在临时作品库里执行重命名和撤销，历史截图只显示相对路径。重拍后，将 `lightweight.png`、`organizer.png`、`lookup.png`、`naming.png` 和 `history.png` 同步到 [images](images/)。

## 选择测试

开发时先运行与改动相关的用例。修复问题时，尽量用一条可复现原问题的操作或数据来验证结果。

| 修改点 | 从这里开始 |
| --- | --- |
| 设置布局、实时预览 | `tests/ui/test_settings_page.py` |
| 启动尺寸、窗口缩放、首次悬停 | `tests/ui/test_window_startup.py`、`tests/ui/test_main_window.py`、`tests/ui/test_theme.py` |
| 改名确认、历史标题和路径明细 | `tests/ui/test_confirmations.py`、`tests/ui/test_rename_history_page.py` |
| 指定批次撤销、重新应用与目录身份 | `tests/ui/test_history_actions.py`、`tests/services/test_history_actions.py`、`tests/services/test_rename_identity.py` |
| 查询、复制与导航 | `tests/ui/test_lookup_page.py`、`tests/ui/test_name_copy.py` |
| 语言版本、特典搜索 | `tests/ui/test_translation_lookup.py`、`tests/ui/test_bonus_lookup.py` |
| 扫描与文件夹改名 | `tests/services/test_folder_scanner.py`、`tests/services/test_rename_executor.py` |
| 特典匹配、范围和续查 | `tests/services/test_bonus_search.py` |
| 元数据读写 | `tests/persistence`、`tests/services/test_lookup.py` |
| 右键菜单、实例与队列 | `tests/app` 和 [原生助手](../native/shell_helper/README.md) |

```powershell
& $py -m pytest tests/ui/test_settings_page.py -q
& $py -m pytest tests/services -k "undo or rename" -q
```

涉及字号、间距或自绘控件时，用实际窗口核对中文和日文的长标题、焦点、最小窗口与系统缩放。也可以临时设置 `QT_SCALE_FACTOR=1.5` 复查布局。UI 测试默认使用 Qt 离屏平台。启动尺寸测试在独立进程里使用 Windows 原生窗口，检查隐藏的另一种模式在处理首轮系统消息后是否仍保留预期尺寸。

### 完整离线检查

```powershell
& .\.venv\Scripts\ruff.exe check .
& .\.venv\Scripts\pyright.exe
& $py -m pip check
& $py -m pytest -q --durations=10
```

`pyproject.toml` 默认排除访问真实服务的 `integration` 用例。查看跳过原因时注意区分以下环境条件。

- **缺少原生客户端**　先按[构建说明](../native/shell_helper/README.md)生成 `build/native/shell_helper/bin/shell_helper_interop_client.exe`。使用单独的打包目录时，将环境变量 `DLSITE_NATIVE_INTEROP_CLIENT` 指向其中的 `native-build/bin/shell_helper_interop_client.exe`。
- **Windows 错误 1314**　部分用例要实际创建符号链接。需要完整覆盖时，请在具有创建符号链接权限的环境中运行这些用例。目录联接和符号链接各有测试，无法彼此替代。

## 比较性能

在同一台机器上使用相同参数，比较多轮中位数。各脚本使用本地样本，耗时不含真实网络请求。

```powershell
& $py tools/benchmark_cached_preview.py --works 10000 --folders 20
& $py tools/benchmark_organizer_append.py
& $py tools/benchmark_organizer_rename.py
& $py tools/benchmark_organizer_preview.py
```

第一个脚本还会输出 SQL 语句数量。最后一个脚本分别计时预览呈现、单行勾选、全选和多选时切换当前行。加上 `--interactive 5000` 可打开含 5,000 行的窗口，手动体验查找、滚动和勾选。
