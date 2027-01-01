# SOLIDWORK Agent

## 机械臂建模与复核 Agent

按机型、关节、孔号或错误现象检索 B601-RS 与 OpenArm 2.0 的学习记录。Agent 为建模和独立复核提供不同的任务上下文。启动和检索只需 Python 3.10 及以上版本的标准库，无需安装 SOLIDWORKS。

**[离线决策页](arm_agent/decisions.html)** · [案例表 CSV](arm_agent/cases.csv) · [决策树](arm_agent/library/decision-tree.json) · [检索索引](arm_agent/library/decision-index.json) · [案例库](arm_agent/library/cases.json) · [四份技能](arm_agent/library/skills)

下载或克隆本仓库后，用浏览器打开 `arm_agent/decisions.html`。输入 `J1_out_01 触底`、`DM8009P 同心孔` 或 `warn=32`，查看正确对照、错误原因、修复步骤和复测条件。

### 命令行

在仓库根目录运行。Windows 可将 `python3` 换成 `py.exe -3`。

```bash
python3 -I -X utf8 -B agent.py check
python3 -I -X utf8 -B agent.py context "从二维图重建 B601-RS" --mode build
python3 -I -X utf8 -B agent.py context "OpenArm 的 L4 电机接口最小间隙" --mode review
python3 -I -X utf8 -B agent.py find "触底" --case openarm --joint R4
python3 -I -X utf8 -B agent.py show b601.J1.out.01.bottom
```

`context -` 从标准输入接收任务，`--json` 输出结构化结果。建模时指定 `--mode build`，只返回用途、检查前提和适用技能。由调用方另外提供二维图纸和参数，保持一个 CAD 写入端。请将复盘数据与建模输入隔离。命令行的模式选择不能取代文件访问控制。此入口不会自行连接主机、操作 CAD 或上传文件。

### 从两次读数复核装配

在仓库根执行 `python3 -IB -m unittest discover -s tests -p test_quality_graph.py -v`。三个检查函数直接接收已解析的字典，输入结构见[合成样例](tests/test_quality_graph.py)。沿用现有命令行入口，调用函数无需 CAD 或图运行时。

| 检查函数 | 要提供的读数 | 典型漏检 |
| --- | --- | --- |
| `inspect_structure(row, data)` | 来源树、独立读回树、实例路径与零件定义。比位姿时提供装配坐标系下的三行四列矩阵，最后一列单位为毫米，分别给出位置和旋转精度 | 两个安装位置共用一个三实体零件时，定义数为一，安装实例数为二，展开后共有六个实体。仅比较实体总数看不出左右位置互换 |
| `inspect_bores(row, data)` | 同一部件坐标系下带轴名的中心、半径、孔段起止位置和独立面号。先在上游统一单位和数值精度，按毫米精确比较 | 两段同轴孔的直径都正确，台阶深度仍可能有误。不同孔段不能共用同一组证据面 |
| `inspect_sweep(row)` | 固定组与移动组的完整配对，端点、原位及采样角度用弧度，间隙用毫米，穿透体积用立方毫米 | 先用相切和穿透对照检查测量方法，再逐对查看每个采样姿态。汇总值为零也可能漏掉单个姿态的穿透 |

读数相符时返回 `None`，冲突时抛出 `Unavailable`。调用方需先验证来源、摘要、版本与字段完整性。检查结果只覆盖给定读数，未采样区间、真实运动、承载和制造可行性仍需另行验证。

### 按复核范围检查测量记录

在仓库根目录用 `python3 -IB -m unittest discover -s tests -v` 运行离线测试。下面的 Python 示例用[合成装配记录](tests/test_quality_graph.py)演示如何从多个工况中找出抗倾覆力矩余量最小的一项。

```python
import sys
sys.path.insert(0, "tests")
from test_quality_graph import agent, engineering_fixture

packet = engineering_fixture("assembly")
result = agent.inspect_measurements(packet, joints=["joint-A"])
print(result["checked"])
print(result["limiting_case"], result["min_edge_margin_nm"])
print(result["load_certified"])
```

自行提供记录时，用 `agent.read_measurements(text)` 解析 JSON，避免重复键覆盖读数或非有限数混入计算。填入 `model`、`revision` 和 `scope`，在 `source` 中注明同一模型、修订、来源类型、毫米单位和摘要。实例文件使用相对路径。关节名清单应独立提供，避免直接照抄待核记录。可选的 `known_sources` 将已核实的摘要映射到模型名，只能发现已收录来源的归属冲突。原件和读数的真实性仍需调用方核实。

| 范围 | 复核方法 |
| --- | --- |
| [图形点选](tests/test_graphic_claims.py) `graphics` | 首次点选和重新打开后都按实例核对实际选中编号。按申报层级另查局部包围盒或三角面摘要。面数相等仍可能选错零件。 |
| [装配树](tests/test_native_index.py) `structure`、`mount` | 另附原生文件清单时，将零件定义数和安装实例数分开比。复用同一文件时按安装位置展开。再用 `mount` 逐孔对比轴线和孔段，防止孔数相符但配对错误。 |
| [草图与关节](tests/test_quality_graph.py) `sketch`、`joint` | 草图核对闭合轮廓，区分盲切起点偏置和切除方向。关节复核逐项比较特征、截面、螺钉余量、重开后的配合和运动读数。 |
| [端面与工具坐标](tests/test_wrist_interface.py) `interface` | 核对坐标原点、各轴方向和端面孔口。工具坐标系无需实体。两实体公共体积为零时，仍需额外读数区分相切与分离。 |
| [绳路](tests/test_cable_route.py) `cable` | 逐段查走线和弯曲余量。静态记录只能说明给定姿态，运动采样另查。 |
| [整机工况](tests/test_loading.py) `assembly` | 先查驱动清单和装配读数，再逐工况复算水平支承面上的力矩和接触压力余量。绳驱按各股方向计算输出力矩，并与各自工作限值比较。 |

`checked` 仅列出本次覆盖的检查。记录冲突会抛出 `agent.Unavailable`，可按消息中的阶段查找缺项。以上函数不打开模型，文件清单本身不能证明已重开。示例中的 `load_certified` 始终为 `False`，这些算术检查无法证明真实承载能力、连续运动安全或制造可行性。

### 自动加载与恢复

每次启动都会校验并加载决策树、案例库、检索索引和四份技能。缺项从 [本地恢复包](arm_agent/seed.zip) 补齐。手动修改的文件会保留，程序改用校验通过的内存副本并报告冲突。在 `arm_agent/settings.json` 中配置 `{"disabled_skills":["sw-motion"]}` 可禁用指定技能。缺少可信来源或所需技能被禁用时，相关任务会停止。

| 技能 | 用途 |
| --- | --- |
| [sw-evidence](arm_agent/library/skills/sw-evidence/SKILL.md) | 核对部件用途、二维依据、版本和验收范围 |
| [sw-interfaces](arm_agent/library/skills/sw-interfaces/SKILL.md) | 检查螺孔、定位孔、法兰与盲孔配对 |
| [sw-motion](arm_agent/library/skills/sw-motion/SKILL.md) | 检查插拔间隙、装入顺序与运动干涉 |
| [sw-native-rebuild](arm_agent/library/skills/sw-native-rebuild/SKILL.md) | 指导原生重建、会话隔离和异目录重开核对 |

### 总装复核经验

[B601-RS R4F 双侧连杆装配与干涉复核](docs/b601-r4f/README.md)提供自由拖动和限幅操作说明、64 个角点的修正量、73 组碰撞前后对照，以及 78 条路线的 2,907 个采样帧统计。原生拖动曾越过名义限位，使用前请先看 14 个端点的对照结果。仓库仅收录说明和数据表。

[从实体碰撞查到插拔空间](docs/assembly-review.md)整理了机械臂复核中的两个漏项。支架修订后，2,560 个采样姿态的实体碰撞降为零，其中 518 个仍挡住直插路径。文中列出怎样在同一组姿态下核对插头、运动包络和重开后的引用。

### 公开数据范围

34 个决策节点共收录 688 条正确记录和 1,603 条错误或拦截情景。其中 1,496 条为离线逐孔注错，错误总数不能代表设备故障次数。数据包含尺寸、测量值和诊断摘要。原始证据路径、装配文件名及摘要用于标识来源，原始日志、三维模型和建模配方未随仓库发布。结果仅用于名义几何学习，未验证实物互换、制造、负载或连续多轴运动。

运行 `python3 -B -m unittest discover -s tests -v` 可在隔离的临时目录验证恢复、禁用、建模与复盘路由。

## Windows 环境检查与回传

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
