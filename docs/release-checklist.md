# Windows x64 发布检查

[开发环境与测试](development.md) · [更新记录](../CHANGELOG.md)

## 构建候选包

从准备发布的提交开始，核对 [version.py](../src/dlsite_organizer/version.py) 中的版本和更新记录。原生助手、Python 包和 ZIP 文件名都从这里取版本。

使用 PowerShell 7、x64 Python 虚拟环境和 Visual Studio 的 C++ x64 工作负载，包含 Windows SDK、CMake 3.25 或更高版本、Ninja 和 CTest。每次构建选一个新目录。

```powershell
$py = ".\.venv\Scripts\python.exe"
$out = "build/windows-$(git rev-parse --short HEAD)"
pwsh -NoProfile -File packaging/build-windows.ps1 -OutputRoot $out
```

脚本构建原生助手、运行 CTest，检查 DLL 依赖、x64 二进制文件、图标、证书与许可，再生成便携版并打印 SHA-256。已有同名 ZIP 时会停止。只想测试解包目录时可加 `-StagingOnly`。

## 核对候选包

```powershell
$env:DLSITE_NATIVE_INTEROP_CLIENT = (Resolve-Path "$out/native-build/bin/shell_helper_interop_client.exe").Path
& $py -m pytest tests/app/test_native_shell_helper_interop.py -q
$zip = Get-Item "$out/dist/dlsite-organizer-*-windows-x64.zip"
$digest = (Get-FileHash -LiteralPath $zip.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
"$digest  $($zip.Name)" | Set-Content -LiteralPath "$($zip.FullName).sha256" -Encoding ascii
Expand-Archive -LiteralPath $zip.FullName -DestinationPath "$out/extracted"
& $py tools/smoke_windows.py --dist "$out/extracted"
```

- [ ] [完整离线检查](development.md#完整离线检查)通过，核对测试报告中的跳过项。通过上面的路径，互操作测试会使用这一次编译的客户端。
- [ ] 解压后的程序分别从轻量和完整模式启动，中文、品牌资源、版本号和 SQLite 正常。等首个窗口显示后切到另一模式，核对初始尺寸，拖动标题栏时窗口大小应保持不变。
- [ ] 在临时目录试走预览、勾选、重命名和撤销。在历史中撤销较早的批次，重新应用后核对新旧记录。试用空目录、长标题和同名目标。
- [ ] 涉及右键集成时，在测试用户下添加菜单，分别试用应用已启动和未启动时的多选，最后从设置中移除菜单。
- [ ] 涉及升级时，用旧版配置与数据库副本检查已有记录、缓存和撤销入口。

## 发布

核对 Git 标签、提交、界面版本、ZIP 名称和摘要。将已验证的 ZIP 和同名 `.sha256` 上传到 GitHub Release 草稿，在说明里列出主要变化、系统要求、升级注意事项和 SHA-256。

正式发布后，从[最新版本](https://github.com/TIMEpings/dlsite-organizer/releases/latest)下载并复核摘要，确认旧版可以通过“检查更新”找到新版本。保留旧版下载。
