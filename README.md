# DLsite Organizer

<img align="right" src="assets/branding/app_icon.png" width="96" height="96" alt="抱着文件夹的仓鼠「收仓」" title="收仓 · DLsite Organizer 吉祥物">

在 Windows 上用 RJ、BJ 或 VJ 编号查询作品，把本地文件夹整理成喜欢的名字。

**`RJ01234567` → `[RJ01234567][雨音レコード]海辺の図書室`**

[下载 Windows x64 便携版](https://github.com/TIMEpings/dlsite-organizer/releases/latest) · [从旧版升级](docs/settings.md#从旧版升级) · [使用指南](docs/guide.md) · [命名与设置](docs/settings.md) · [更新记录](CHANGELOG.md)

![在整理页按标题定位作品，并对照当前名称与目标名称](docs/images/organizer.png)

*DLsite Organizer v1.6.0，截图中的作品信息与封面均为虚构示例。*

## 开始使用

下载 **`dlsite-organizer-1.6.0-windows-x64.zip`**，完整解压后运行 `dlsite-organizer.exe`。首次启动进入轻量模式。想先看效果，点击右下角的**完整模式**。

| 想做什么 | 怎么做 |
| --- | --- |
| 先预览一批文件夹 | 在“整理”页选择存放作品的目录，核对目标名称，勾选后执行重命名 |
| 直接改名 | 把作品文件夹拖到轻量窗口，**松手即执行**。一次最多 32 个，须位于同一父目录 |
| 只查作品 | 在“查询”页粘贴编号、DLsite 作品链接或文件夹名，点击生成的名称即可复制 |
| 撤销最近一次重命名 | 在整理页或轻量窗口按 `Ctrl+Z`，核对后恢复原名 |
| 查找、撤销或重新应用某次改名 | 在完整模式按 `Ctrl+3`，按原文件夹名找到批次，点击**撤销本批**或**重新应用** |

程序只更改作品文件夹的名字。扫描只看所选目录的下一层，遇到同名目标会保留原文件夹。

## 让名称符合自己的习惯

在**设置 → 命名规则**中修改模板，即时对照示例作品或最近查询的结果。默认模板是 `[{workno}][{maker_name}]{title}`。

| 模板 | 示例 |
| --- | --- |
| `[{workno}]{title}` | `[RJ01234567]海辺の図書室` |
| `[{release_date}][{maker_name}]{title}` | `[2026-08-31][雨音レコード]海辺の図書室` |

还可加入系列、CV、语言和标签。[查看所有字段与示例](docs/settings.md)

## 数据与网络

配置、作品缓存、重命名历史和日志默认存放在 `%LOCALAPPDATA%\dlsite-organizer`。从**设置 → 本地数据**可以打开所在目录。

查询未缓存的作品、刷新、获取封面和在线查找特典会访问 DLsite。历史记录、撤销和已有可用缓存的名称生成可以离线使用。应用没有遥测。手动点击“检查更新”才会访问 GitHub Releases。

## 更多

- [拖放、右键菜单、期限特典与撤销](docs/guide.md)
- [源码运行、测试与打包](docs/development.md) · [架构](docs/architecture.md) · [文档目录](docs/README.md)
- 由 TIMEpings 开发与维护，采用 [MIT 许可](LICENSE)。[第三方组件与许可](THIRD_PARTY_NOTICES.md)
