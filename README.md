# Akuma Max · 求生之路 2 工具箱

**作者：树枝哥A（B站）**。一个给《求生之路 2》玩家和模组作者用的独立 Windows 工具。想挑房间，就按人数和屏蔽词过滤；想整理本地模组，就看它实际包含哪些资源。**创意工坊用 Steam 的标签，本地分类看包内证据**，两者不会混用。首次启动不扫描游戏目录、不发网络请求、不需要账号。

Windows 便携版请**完整解压 ZIP** 到可写目录，保留 `_internal` 和许可文件，再双击 `AkumaMax.exe`；只复制 EXE 不能运行。下面的蓝字直达本版 [GitHub Releases](https://github.com/shuzhiaa/akuma-max-l4d2/releases) 资产。它是浏览器下载，不是静默安装；已安装的用户也可从「更新与连接」下载并校验。

[一键下载 Windows 版（解压即用）](https://github.com/shuzhiaa/akuma-max-l4d2/releases/download/v0.2.0/AkumaMax-0.2.0-Windows-x64.zip)

![全新配置启动时的真实界面，无示例房间](docs/workspace.png)

## 工坊、本地分类与中文辅助

- **创意工坊**：可在 [Steam 官方工坊](https://steamcommunity.com/workshop/browse/?appid=550) 按关键字、标签和排序浏览。应用只列十个已经核实可用的 Steam 筛选：Campaigns、Survivors、Weapons、Items、Sounds、Scripts、UI、Miscellaneous、Models、Textures。它们是官方筛选的一个子集，并不代表全部。合集不假设其成员也符合某标签。应用内关键字搜索需要自己的 `STEAM_WEB_API_KEY`，按 ID 或官方链接读公开物品/可访问合集不需要密钥。订阅、安装和 Workshop 下载由官方 Steam 客户端完成。
- **中文辅助**：详情始终保留原文。若 Steam 回包明确标作简体中文、且与原字段不同，就并列展示；否则明确说明未提供。本机术语提示只查离线词表，不冒充完整翻译。可选 DeepL 只接受 Steam 明确标记为**公开**的本游戏条目。每次都先列出接收方、字段和字符数；确认后才发该条目的原始标题和说明。链接可见、未知可见性和本地模组不会发送。译文留在本次会话，不会覆盖原文。
- **本地模组**：选安装根目录或其 `left4dead2` 内容目录，再点「只读扫描」。工具识别 VPK 目录索引和松散附加包中的实际路径：一个包可以同时包含「角色 · 尼克」「声音 · 音乐」等资源。打开「分类依据与原路径」查看每类的证据；目录损坏、未完整读取或未命中时会注明，不按标题猜。筛选只使用本次扫描结果。文件夹只读，VPK 也仅在存在唯一、可安全写入的启用记录时允许切换。

![创意工坊：官方标签与排序，空列表不会填充虚构作品](docs/workshop.png)

## 其余页面

| 页面 | 用途和边界 |
| --- | --- |
| **服务器** | 「载入房间」读取 [srcdslist 社区目录](https://srcdslist.com/api) 的有限快照，不是 Valve 官方或全量列表。人数、屏蔽词可在本机筛选；关键词匹配名称、地图和标签，不保证找出所有 RPG 房。点击「查询所选」才测该服的往返延迟；查询端口与入服端口可能不同，连接前会说明。Steam 的「同 IP」只查指定公网 IPv4。 |
| **关卡图片** | 识别实际存在且支持的 256 × 128 章节预览，对比自己的 RGB/RGBA 非交错 PNG；确认后独立生成可还原的 VPK，不覆盖游戏原包。 |
| **实用资源** | 按玩家配置参考、帧时间测量、模组制作、专服管理分别收录近期活跃项目。可查看适用场景、许可证、核查日期与具体维护证据，再前往原项目；不下载配置、不执行脚本、不拉取镜像。 |
| **操作队列** | 查看本次会话所发起的查询、扫描、修改及失败原因。等待任务可取消；更新操作支持停止。已经提交的本地修改不能强行中断；Steam 自己的下载不在这里。 |
| **更新与连接** | 手动检查**本仓库**稳定版，或者诊断 GitHub 的官方发布页、API、可用下载端点（若未发布则显示未测试）。选择保存目录并确认后，将 ZIP 与 GitHub 提供的 SHA-256 或同版校验清单核对。没有可信摘要、内容不符或文件重名不交付；不自动解压、安装或运行。 |
| **外观设置** | 默认深灰纯色；可预览本机 PNG，再决定保存或恢复纯色。图片不上传、不复制。 |

目录快照通常约五分钟更新，社区口径与游戏服自报人数（可能含机器人）不同；实测延迟不是游戏内持续延迟。**修改模组或章节图之前请退出游戏**，核对确认框的目标和备份清单。附加包加载顺序可能影响游戏内显示；若需还原，在对应页面选本工具的备份清单。

![更新与连接：检查、诊断和下载分别由用户发起](docs/updates.png)

### 收录了哪些近期资源？

截至 **2026-12-23**，下列项目在过去六个月有可核实的发布或维护提交；不是根据一次星数截图推断增长。这里的许可仅描述上游，不会因为被收录而改为本项目的 MIT。以下链接是上游活动证据，不会由应用自动打开。

| 项目 | 适用对象 | 近期证据 · 许可 |
| --- | --- | --- |
| Ultimate Config for L4D2 | 玩家比对配置；直接套用可能覆盖键位，先备份，不保证提帧 | [07-23 键位修正](https://github.com/theletterjwithadot/Ultimate-Config-for-L4D2/commit/4c4d7770f554d51dcc82bce501087bb2eca733d6) · CC0-1.0 |
| Intel PresentMon | Windows 玩家测量同一场景的帧时间；不是优化包 | [12-04 · v2.6.1](https://github.com/GameTechDev/PresentMon/releases/tag/v2.6.1) · MIT |
| VPKEdit | 模组作者查看自己有权使用的 VPK 副本 | [09-15 目录树改进](https://github.com/craftablescience/VPKEdit/commit/23967889a0e53290262e6e12637dcc099f83ed84) · MIT |
| LinuxGSM | Linux 服主管理 L4D2 专服，不提升 Windows 客户端帧率 | [11-08 · v26.6.0](https://github.com/GameServerManagers/LinuxGSM/releases/tag/v26.6.0) · 自身代码 MIT；部分美术 CC BY-SA |
| GameDig | 服主读取已知、获准管理的游戏服状态 | [11-16 依赖维护](https://github.com/gamedig/node-gamedig/commit/22e455f393583c44e977e07d4a1d368bf50d3413) · MIT |
| L4D2 Server Docker Compose | 有 Docker 经验的合作专服服主 | [11-14 · v1.5.1](https://github.com/heyvaldemar/l4d2-server-docker-compose/releases/tag/v1.5.1) · 项目文件 MIT，不代表镜像中所有软件 |

![离线显示的资源目录：用途、许可证与活动证据](docs/resources.png)

## 运行、设置与首次使用须知

- **源码运行**：本版验证环境是 Windows x64、CPython 3.12.10 与 Tk 8.6。双击 `start.cmd`，或运行 `python -B -m akuma_max`，没有应用运行时 PyPI 依赖。自检：`python -B -m unittest discover -s tests -v`；`python -B -m akuma_max --smoke-test` 离线构造八个真实页面。[Windows 构建与核验方法](docs/WINDOWS-BUILD.md)。
- **可选账户配置**：不用 Steam Web API 或在线翻译就无需密钥。可选 [DeepL API](https://developers.deepl.com/docs/getting-started/auth) 使用当前进程中的 `DEEPL_AUTH_KEY`；按密钥类型选择其官方 Free/Pro 接口。`AKUMA_DEEPL_ENDPOINT` 只能指定这两种官方翻译端点。使用会消耗自己的额度，可能计费；不要向维护者提供密钥。
- **个人数据**：偏好和备份默认在程序旁的 `user-data/`，可用 `--data-dir <本机目录>` 改位置。启动不会扫描模组或检查更新。首次提示打开不写配置，关闭时只单独记录须知修订版本，不覆盖一般设置；从侧栏「关于与使用须知」可随时再看。0.2.0 因新增可选翻译接收方和软件更新说明，会显示一次新版提示。不上传游戏文件、壁纸、备份或本地路径。备份清单可能包含个人路径，请勿分享。
- **边界**：不内置镜像、第三方代理、私密凭据或绕过访问限制的手段，不保证 Steam、GitHub 或第三方服务在所有网络环境可用。软件与既有工具独立实现，并不承诺功能或视觉等价。章节图替换/还原使用合成安装测试，未用真实游戏安装验证实际画面；外部翻译用模拟接口测试，不使用玩家账户或收费密钥冒充实测。[模块、接口与数据流](docs/ARCHITECTURE.md)。

![作者与首次使用须知](docs/first-run.png)

## 许可与关系

本仓库原创程序、测试和文档采用 [MIT](LICENSE)，© 2026 树枝哥A（shuzhiaa）。这是非官方工具，与 Valve、GitHub、DeepL 和所列外部项目没有隶属或合作关系。发行包中的 Python、Tcl/Tk、Windows 运行库等保留各自许可。游戏、工坊内容及外部项目的代码和美术不随本仓库获得再分发许可。

## 下载本版

[一键下载 Windows 版（解压即用）](https://github.com/shuzhiaa/akuma-max-l4d2/releases/download/v0.2.0/AkumaMax-0.2.0-Windows-x64.zip)
