# Akuma Max · 求生之路 2 工具箱

Akuma Max 是面向 Windows 的《求生之路 2》（Left 4 Dead 2）社区工具，提供服务器查询、Steam 创意工坊浏览、本地模组分类和章节预览图管理。程序启动时不需要登录，不连接网络，也不扫描游戏目录。

**正式版：v0.2.1**　·　**平台：** Windows x64　·　**作者：树枝哥A（B站）**

想直接使用，请下载 Windows 便携包；想修改或自行打包，请从 [v0.2.1 源码](https://github.com/shuzhiaa/akuma-max-l4d2/tree/v0.2.1) 开始。两者对应同一版独立工程，不含个人配置、游戏或模组。

[一键下载 Windows 版（解压即用）](https://github.com/shuzhiaa/akuma-max-l4d2/releases/download/v0.2.1/AkumaMax-0.2.1-Windows-x64.zip) · [版本记录](https://github.com/shuzhiaa/akuma-max-l4d2/releases)

![Akuma Max 主界面](docs/workspace.png)

## 运行便携版

1. 下载 `AkumaMax-0.2.1-Windows-x64.zip`，将它**完整解压**到可写目录。
2. 保留 `AkumaMax.exe` 同级的 `_internal` 目录及许可文件，双击 `AkumaMax.exe` 启动。无需另行安装 Python。
3. 首次启动时请阅读使用须知。关闭后，可在侧栏「关于与使用须知」中重新查看。

点击下载不会自动安装或运行。浏览器下载完成后，可用 [v0.2.1 校验清单 SHA256SUMS.txt](https://github.com/shuzhiaa/akuma-max-l4d2/releases/download/v0.2.1/SHA256SUMS.txt) 核对 ZIP。SHA-256 用于确认文件与本次发行一致，不等同于发布者签名。

## 功能说明

### 联机大厅

「载入房间」从 [srcdslist 社区目录](https://srcdslist.com/api) 读取服务器快照。可按人数筛选，并用屏蔽词匹配服务器名称、地图及标签。该筛选可排除符合规则的 RPG 房间，但不能识别全部 RPG 服务器。

输入和点按先在本机反馈；网络查询在后台运行，重复请求可识别，已取消或被新选择取代的结果不会覆盖当前视图。可选「有空位」只保留近期已响应、人数/容量已知、明确无需密码且有余位的观测；它不是入服保证。RPG 标记只说明名称或标签出现已知线索。

在大厅点「查看 Steam 好友动态」会将[官方 Steam 好友与聊天](https://steamcommunity.com/chat/)交给浏览器。程序不读取联系人或密码，也不声称能在应用内看到所有好友正在玩的游戏；可见范围由 Steam 登录和好友的隐私设置决定。此独立工程没有房间守卫、自动监控或防火墙模块。

该目录并非 Valve 官方的完整服务器列表，快照通常约五分钟更新一次；服务器报告的人数可能包含机器人。「查询所选」测量本机至所选查询端口的往返时间，不代表持续的游戏内延迟。查询端口可能与连接端口不同；Steam「同 IP」查询仅适用于指定的公网 IPv4 地址。

### 创意工坊与中文内容

[Steam 创意工坊](https://steamcommunity.com/workshop/browse/?appid=550) 支持关键词、标签和排序浏览。0.2.1 对应本次核实的 **6 个官方分组、50 个可筛选标签**。先选中文分组，再选显示中文与 Steam 英文原值的标签。例如在「武器」组选择「霰弹枪（Shotgun）」，发给 Steam 的是 `Shotgun`；不会自行细分成社区枪械绰号。分组名只用于导航；如果想按整个武器类别检索，可在「游戏内容」组明确选择「武器（Weapons）」。可跨组选多个标签，展开「已选标签」可移除一项，也能一键清空。合集的标签不视为各成员的标签。应用内关键词搜索需要用户自行配置 `STEAM_WEB_API_KEY`；按物品 ID 或官方链接读取公开物品、可访问的合集，无需密钥。订阅、下载和安装由 Steam 客户端处理。

作品详情始终保留原文，并分别注明中文内容的来源：

| 来源 | 显示或使用条件 |
| --- | --- |
| Steam 简体中文 | 仅在 Steam 明确标注简体中文、且相应字段与原文不同时并列显示。 |
| 本地术语提示 | 从离线词表检索相关词条，不提供整段翻译。 |
| 可选 DeepL 翻译 | 仅限 Steam 明确标为公开的本游戏作品。每次请求前显示接收方、字段和字符数，经确认后才发送该条目的原始标题和说明。译文仅保留在当前会话。不发送仅凭链接可见、可见性未知的条目或本地模组内容。 |

![创意工坊的标签、排序和作品列表](docs/workshop.png)

### 本地模组与关卡图片

- **模组分类：** 选择游戏安装目录或其 `left4dead2` 内容目录，执行「只读扫描」。程序依据 VPK 索引或文件夹形式附加包的实际资源路径分类；单个包可同时归入角色、声音等多个类别。在「分类依据与原路径」中可查看命中路径。未匹配、内容损坏或读取不完整时，界面会注明状态，不依据包名推断。筛选仅作用于本次扫描结果。
- **启用与停用：** 文件夹形式的附加包只读。对于 VPK，只有找到唯一且可安全写入的启用记录时才允许切换。
- **章节预览图：** 可查看受支持的现有章节图，并使用有权使用的 256 × 128 像素、8 位 RGB/RGBA 非交错 PNG 生成独立的替换 VPK。该操作不覆盖游戏原包；附加包加载顺序可能影响实际显示。

**修改或还原前请退出游戏，核对确认框中的目标，并保留本次操作的备份清单。** 还原时在对应页面选择本工具生成的清单。清单可能包含本机路径，请勿公开上传。

### 更新、队列与外观

| 页面 | 功能与限制 |
| --- | --- |
| 更新与连接 | 手动检查本仓库的稳定发行版，检测 GitHub 发布页、API 及可用下载端点；没有对应附件时标记为未测试。选择保存目录并确认后，程序依据 GitHub 提供的 SHA-256 或同版校验清单核验 ZIP。缺少可信校验值或校验失败时，不保存为成品；不覆盖同名文件，不自动解压、安装或运行。 |
| 操作队列 | 显示当前会话的查询、扫描、修改任务和失败原因。尚未开始的任务可取消，更新操作可停止。已提交的本地修改不能强行中断；Steam 客户端的下载不在此队列中。 |
| 外观设置 | 默认背景为深灰色。可预览本机 PNG，保存为自定义背景或恢复纯色。图片不会被复制或上传。 |

![更新检查与连接诊断](docs/updates.png)

## 实用资源

以下 6 个项目在 **2026-12-23** 核查时均有近六个月内的发布或维护记录。「实用资源」仅提供用途、许可信息及上游链接，不捆绑第三方优化包，不自动下载配置、执行脚本或拉取容器镜像。

| 项目 | 用途与适用范围 | 维护记录 | 上游许可 |
| --- | --- | --- | --- |
| Ultimate Config for L4D2 | 游戏配置参考；套用配置可能覆盖键位，请先备份。不保证提高帧率。 | [07-23 键位修正](https://github.com/theletterjwithadot/Ultimate-Config-for-L4D2/commit/4c4d7770f554d51dcc82bce501087bb2eca733d6) | CC0-1.0 |
| Intel PresentMon | 在 Windows 上测量和比较帧时间，不修改游戏配置。 | [12-04 发布 v2.6.1](https://github.com/GameTechDev/PresentMon/releases/tag/v2.6.1) | MIT |
| VPKEdit | 供模组作者查看有权使用的 VPK 副本。 | [09-15 目录树改进](https://github.com/craftablescience/VPKEdit/commit/23967889a0e53290262e6e12637dcc099f83ed84) | MIT |
| LinuxGSM | 管理 Linux 专用服务器，不适用于 Windows 客户端性能优化。 | [11-08 发布 v26.6.0](https://github.com/GameServerManagers/LinuxGSM/releases/tag/v26.6.0) | 项目代码 MIT；部分美术资源 CC BY-SA |
| GameDig | 查询已知且获准管理的游戏服务器状态。 | [11-16 依赖维护](https://github.com/gamedig/node-gamedig/commit/22e455f393583c44e977e07d4a1d368bf50d3413) | MIT |
| L4D2 Server Docker Compose | 供具备 Docker 使用经验的服主部署合作模式专用服务器。 | [11-14 发布 v1.5.1](https://github.com/heyvaldemar/l4d2-server-docker-compose/releases/tag/v1.5.1) | 项目文件 MIT；不涵盖镜像中的所有软件 |

![第三方资源目录及许可信息](docs/resources.png)

## 配置与数据

- **密钥：** 除应用内工坊关键词搜索和在线翻译外，无需配置服务密钥。可选 [DeepL API](https://developers.deepl.com/docs/getting-started/auth) 使用当前进程的 `DEEPL_AUTH_KEY`，按密钥类型选择官方 Free 或 Pro 接口；`AKUMA_DEEPL_ENDPOINT` 只接受这两种官方端点。请求计入用户自己的服务额度，可能产生费用。请勿向项目维护者提供密钥。
- **本地存储：** 设置和备份默认位于程序旁的 `user-data/`，可通过 `--data-dir <目录>` 指定其他位置。关闭使用须知时仅记录须知修订版本，不覆盖一般设置。从 0.2.0 升级到 0.2.1 不会仅因补丁版本更新就要求再次确认未变的须知。
- **网络访问：** 启动时不检查更新。程序不会上传游戏文件、背景图片、备份或本地路径，不内置第三方代理或下载镜像。外部服务是否可用，取决于服务状态与用户网络环境。

![关于与使用须知](docs/first-run.png)

## 从源码运行与验证

本版在 Windows x64、CPython 3.12.10 和 Tk 8.6 环境下验证。应用运行不依赖 PyPI 包。在源码目录双击 `start.cmd`，或执行：

```powershell
python -B -m akuma_max
```

运行自动化测试和八个页面的离线启动检查：

```powershell
python -B -m unittest discover -s tests -v
python -B -m akuma_max --smoke-test
```

章节图替换与还原使用模拟游戏目录验证，未在真实游戏中验证最终画面；在线翻译测试使用模拟响应，未使用真实账户或付费密钥。构建步骤、验证范围与数据流详见 [Windows 构建与核验方法](docs/WINDOWS-BUILD.md) 和 [模块、接口与数据流](docs/ARCHITECTURE.md)。

## 许可与项目关系

© 2026 树枝哥A（shuzhiaa）。本仓库原创程序、测试与文档采用 [MIT 许可证](LICENSE)。便携版所含 Python、Tcl/Tk 和 Windows 运行库等组件保留各自许可，详见[运行时许可说明](docs/RUNTIME-NOTICES.md)。本项目的 MIT 许可不适用于游戏、创意工坊作品或上述第三方项目的代码及美术资源。 可按 MIT 条款修改、构建、再分发本工程原创部分，须保留版权和许可声明；这不是对第三方内容的独占权。

Akuma Max 为独立开发的非官方工具，与 Valve、GitHub、DeepL 及所列第三方项目无隶属或合作关系。

## 下载 Akuma Max v0.2.1

[v0.2.1 发布页](https://github.com/shuzhiaa/akuma-max-l4d2/releases/tag/v0.2.1) 提供 Windows 便携包、校验清单和对应版本的源码入口。

[一键下载 Windows 版（解压即用）](https://github.com/shuzhiaa/akuma-max-l4d2/releases/download/v0.2.1/AkumaMax-0.2.1-Windows-x64.zip)
