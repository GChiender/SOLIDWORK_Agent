# SOLIDWORK Agent · Windows 环境检查与回传

Windows 上的 Agent 运行一次命令，即可检查 SSH、Codex 和 CAD 的本机状态，并将八项结果提交到本仓库。两台电脑能分别访问 GitHub 时，回传不依赖它们之间的 SSH 连接。

## 查看结果

| 文件 | 含义 |
| --- | --- |
| [results/linux.json](results/linux.json) | Linux 发起 SSH 连接时的记录。超时表示未能验证 Windows 端，不能据此判断 CAD 是否安装。 |
| `results/windows.json` | Windows 端实际运行后生成。若文件不存在，说明仓库尚未收到这份报告。相同内容不会重复提交。 |

## 让 Windows Agent 回传

将以下指令交给目标 Windows 桌面上的 Codex。需要 Git for Windows 以及有权写入本仓库的 GitHub HTTPS 登录。首次登录请在本机完成，勿将凭据发给 Agent。

> 打开或克隆 https://github.com/GChiender/SOLIDWORK_Agent.git 到独立工作目录。在 Windows 上按 AGENTS.md 检查环境并回传结果。回读 main，告诉我报告链接、提交号和未通过的项目。

在仓库根目录执行以下命令。第一条仅预览，第二条重新检查并自动提交报告。

```powershell
powershell.exe -NoProfile -File .\publish.ps1 -CheckOnly
powershell.exe -NoProfile -File .\publish.ps1
```

要一起检验 Windows 到 Linux 的连通性，在命令末尾加 `-Peer <Linux局域网地址>`。仅向指定地址发一次 ICMP 请求，报告只记录结果。未提供地址时记为 `unknown`。

## 如何看报告

| 字段 | 判定依据 |
| --- | --- |
| `sshd_installed`、`sshd_running` | Windows 是否有 sshd 服务，服务是否正在运行 |
| `ssh_listening` | 该服务进程是否监听 TCP 22。本机监听无法证明外部主机能访问。 |
| `codex_cli`、`codex_logged_in` | 是否找到 Codex 命令，登录状态检查是否成功。检查失败或超时保留 `unknown`。 |
| `solidworks_registered`、`autocad_registered` | 是否查到对应 COM 注册信息。实际启动、授权和模型操作需另行验证。 |
| `linux_reachable` | 指定 Linux 地址是否响应 ICMP。无响应也可能源于网络策略。 |

此仓库公开。脚本只回传上述字段，每项限 `yes`、`no` 或 `unknown`。不会上传 IP、主机名、账户名、命令输出、设计文件或密钥。脚本不会安装服务、修改防火墙、启动 CAD 或设置定时任务。

`published` 后跟已核对的远端提交号，`unchanged` 表示远端内容一致。若推送被拒或回执不明，先查看远端 main 的报告，再决定是否重跑。不要强推。

## 验证

在装有 Python 3、Git 和 PowerShell 7 的环境运行 `python -B test_publish.py -v`。测试使用临时本地 Git 仓库，禁用网络传输。用环境变量 `PWSH` 指定其他 PowerShell 可执行文件。真实 Windows 预览测试在其他平台会跳过。
