# Windows 检查结果回传

仅在用户要求检查并上传此项目的 Windows 环境状态时执行。日常浏览、代码修改或只读检查不会触发上传。

1. 在目标 Windows 主机的仓库目录执行 `powershell.exe -NoProfile -File .\publish.ps1`。用户指定本次的 Linux 地址时用 `-Peer` 传入。仅预览时加 `-CheckOnly`。
2. 只发布八项枚举状态到 `GChiender/SOLIDWORK_Agent` 的 `main` 分支 `results/windows.json`。不要上传原始诊断、凭据、网络地址或 CAD 文件。不要批量暂存工作区。
3. 核对脚本返回的提交号，读取远端报告，向用户返回链接和未通过或无法判断的项目。提交失败时先查远端是否已收到报告。认证不足时请用户在本机完成 GitHub 登录，不在聊天中收取密码或令牌。
4. 此任务不启动 CAD，不修改系统设置。Windows 不可达时保留实际故障，不用模拟数据生成正式报告。
