# Windows 资源管理器助手

`dlsite-shell-helper.exe` 是 x64 COM 本地服务器。它把一次右键选择作为一批交给主程序。文件夹检查、查询、改名和撤销由 Python 应用处理。

## 构建与调试

在仓库根目录使用 Visual Studio 的 x64 开发者命令提示符。需要 MSVC、Windows SDK、CMake 3.25 或更高版本与 Ninja。

```text
cmake -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=ON -S native/shell_helper -B build/native/shell_helper
cmake --build build/native/shell_helper --parallel
ctest --test-dir build/native/shell_helper --output-on-failure
.venv\Scripts\python.exe -m pytest tests/app/test_native_shell_helper_interop.py -q
```

| `bin/` 下的文件 | 用途 |
| --- | --- |
| `dlsite-shell-helper.exe` | 由 [Windows 打包脚本](../../packaging/build-windows.ps1)复制到主程序同目录 |
| `shell_helper_interop_client.exe` | 用临时数据目录验证 Python 与 Win32 的通信、发布顺序和锁 |
| `shell_helper_com_probe.exe` | 在已注册的测试环境下，通过 COM 传入真实 `IShellItemArray` |

助手静态链接 MSVC 运行库。构建脚本用 `dumpbin` 审核依赖，仅分发第一个程序。测试互操作时可以用 `DLSITE_NATIVE_INTEROP_CLIENT` 指定其他构建目录中的客户端。

## 注册和选择

[ExplorerIntegrationService](../../src/dlsite_organizer/services/explorer_integration.py) 管理当前用户的右键菜单。在完整模式的“设置 → 常规”中添加、更新或移除。COM 类标识固定为 `{031255AF-20D8-4EE9-AC4C-D8CE7D3E154B}`。

```text
HKCU\Software\Classes\Directory\shell\dlsite-organizer
  MultiSelectModel = Player
  command\DelegateExecute = {031255AF-20D8-4EE9-AC4C-D8CE7D3E154B}

HKCU\Software\Classes\CLSID\{031255AF-20D8-4EE9-AC4C-D8CE7D3E154B}\LocalServer32
  (Default) = "<package root>\dlsite-shell-helper.exe"
```

[ShellCommand](src/com_command.cpp) 实现 `IObjectWithSelection` 和 `IExecuteCommand`。助手接受 COM 的 `-Embedding` 参数，按选择顺序读取 1 至 32 个文件系统文件夹。重复项、非文件系统对象或无效路径会拒绝整次选择。每个命令对象最多发送一个批次。没有对象、活动调用或服务器锁时，助手在空闲 10 秒后退出。

## 通信与冷启动

1. 按 Python 相同的路径规范化规则计算数据目录标识。取 UTF-8 字节的 SHA-256 前 32 个十六进制字符，连接 `\\.\pipe\dlsite-organizer-<hash>`。
2. 发送协议 v1 的 `QUICK_RENAME` 请求，附带唯一请求 ID 和 `payload.paths`。帧头为 4 字节大端长度，帧体为 UTF-8 JSON。选择请求上限 192 KiB，通用请求上限 256 KiB，回执上限 4 KiB。
3. `ACCEPTED` 和 `DUPLICATE` 表示主实例已处理入队请求。`QUEUE_FULL` 由主实例暂存。拒绝或协议不匹配时结束本次调用。
4. 首次连接失败、回执不明确或主实例正在退出时，[LaunchCoordinator](src/launch_coordinator.cpp) 使用原请求 ID 在 `handoff/v1/prepared` 写入请求，再启动同目录的 `dlsite-organizer.exe --quick-rename-host --handoff-id <id>`。所选路径不经过命令行。
5. 启动成功后，[发布者](src/durable_handoff.cpp) 在跨进程锁内分配顺序并将请求移入 `pending`。启动失败时请求进入 `recoverable`。主实例按请求 ID 和内容检查重复，按发布序处理待领取的批次。

协议对端见 [single_instance.py](../../src/dlsite_organizer/app/single_instance.py) 和 [durable_handoff.py](../../src/dlsite_organizer/app/durable_handoff.py)。端到端验收还需用测试用户在资源管理器中多选文件夹，确认一次选择对应一个批次。参见[发布检查](../../docs/release-checklist.md)。
