# 架构、接口与数据流

本说明对应 [v0.2.1 正式版](https://github.com/shuzhiaa/akuma-max-l4d2/releases/tag/v0.2.1)；程序内的便携包下载链接和 README 均指向该版 Windows x64 ZIP。这是从需求出发独立实现的源码树。没有提取、翻译或改名其他工具的代码、资产或二进制。运行时只用 Python 标准库及 Tcl/Tk；Windows 打包和原始许可说明见 [WINDOWS-BUILD.md](WINDOWS-BUILD.md)。

## 模块边界

| 模块 | 职责 |
| --- | --- |
| `__main__.py`、`ui.py`、`widgets.py`、`notice.py` | 源码和 EXE 共用入口、八页工作区、原生表格、只读详情框、统一署名和可重新打开的提示。Smoke 构造真实控件并阻止网络/外部浏览器调用。 |
| `online_ui.py`、`local_ui.py`、`updates_ui.py` | 将人明确点按的操作转换成后台工作。在主线程更新显示；保留原字段，查询不冒充下载，元数据不冒充现场实测。 |
| `jobs.py`、`state.py` | 单后台队列及会话历史；配置原子替换。配置、须知和壁纸仅使用可识别的本机路径，不经符号链接或目录联接。须知的修订标记独立于设置；跳过无法读取的设置，不回写默认值。 |
| `servers.py` | 手动载入社区快照、同 IP 的 Valve 条目、L4D2 单服直接信息与本机往返时间；不向目录结果逐台发包。 |
| `workshop.py`、`translation.py` | Valve 官方标签/排序、物品/合集、原始与 Steam 简中字段；离线词表与可选 DeepL 请求。适配层保留来源 ID、游戏和可见性，不接收本地模组翻译。 |
| `mods.py`、`classification.py`、`assets.py` | 只读盘点、基于包内路径的细分标签，以及可验证的本地 VPK/章节材质编辑、备份与恢复。限制路径、大小和读取工作量，不向磁盘批量解包，不执行模组脚本，不修改游戏可执行文件。 |
| `updates.py`、`resources.py` | 固定本项目官方 GitHub 发行、连接检测与有可信摘要的手动下载；后者是日期固定的离线上游资源名录，不附带或自动获取任何上游软件。 |
| `tests/` | 合成的协议、格式及文件系统夹具，真实 Tk 控件接模拟服务；包括确认、取消、可见性、错误状态、备份与恢复。 |

## 什么会离开本机？

启动或切页不会查询任何服务、发送遥测、自动扫描游戏或预加载在线图片。这不代表 Steam、操作系统或浏览器也没有自己的网络活动。打开外部链接时，目的站会看到浏览器自己提供的正常访问信息。

1. **服务器**：「载入房间」访问 [srcdslist 社区 API](https://srcdslist.com/api) 的指定 L4D2 模式，只读有限条目，不取玩家资料或缩略图；它不是 Valve 官方目录。手动单服查询目标是所选服务器的查询端口；选用「同 IP」只向 [Valve GetServersAtAddress](https://partner.steamgames.com/doc/webapi/ISteamApps#GetServersAtAddress) 提交指定的公网 IPv4。要求出版商密钥和安全服务端的 [GetServerList](https://partner.steamgames.com/doc/webapi/ISteamApps#GetServerList) 不在桌面端调用。
2. **创意工坊**：无密钥 [GetPublishedFileDetails / GetCollectionDetails](https://partner.steamgames.com/doc/webapi/ISteamRemoteStorage#GetPublishedFileDetails) 读取物品元数据和合集的直接成员，不递归下载。可选 [QueryFiles](https://partner.steamgames.com/doc/webapi/IPublishedFileService#QueryFiles) 使用进程内的 Steam Web API 用户密钥，按标签、关键词与排序获取首批结果，并按物品 ID 配对简中字段。仅当 Steam 回包的语言标记明确为简中（6）且文字有别于原字段时，才另列对应内容。标签值依据[本游戏官方工坊](https://steamcommunity.com/workshop/browse/?appid=550)，不是把本地分类当成查询词。0.2.1 映射核实到的 6 个分组和 50 个筛选值；中文只用于显示，发出的仅是所选叶标签的 Steam 英文原值，不会把组名、中文枪名或文件名当成过滤值。Steam 返回的物品标签按来源保留；平台今后可能调整可用选项。适用 [Steam Web API 条款](https://steamcommunity.com/dev/apiterms)。打开 Steam 物品页不会自动订阅。
3. **翻译**：本机术语提示是静态词表，不是机器翻译。线上操作要求字段来自 app 550 且 Steam 明确给出公开可见性；未知、仅凭链接可见、其他游戏及不存在真实来源文字的记录不提交。每次显示接收方、字段和字符数；确认后仅提交这条原始标题/说明至 [DeepL 官方翻译端点](https://developers.deepl.com/api-reference/translate/request-translation)，不提交 ID、个人路径、本地文件名、配置或游戏文件。同一记录的原文始终保留；输出及密钥均不写盘。按[官方鉴权说明](https://developers.deepl.com/docs/getting-started/auth)，Free/Pro 使用自己的进程环境密钥和官方 HTTPS 接口；不向镜像/重定向发送凭据，不因超时自动重复可能计费的请求。
**Steam 好友页**：不读取好友列表、玩家 Steam ID、状态或凭据。只有单击按钮时才将固定的[Steam 官方好友与聊天页](https://steamcommunity.com/chat/)交给系统浏览器。大厅没有房间守卫/防火墙后台服务。

4. **软件更新**：只查询 [本项目最新稳定 Release](https://docs.github.com/en/rest/releases/releases#get-the-latest-release)，忽略草稿和预发布，不需要个人账户或令牌。诊断只检查本项目发布页、官方 API 和实际存在的对应 Windows 便携包；没有可测试的包不等于下载节点故障。下载只能选择固定仓库、对应版本/架构的已发布 ZIP；允许的两条传输路径均为 [GitHub Release Assets](https://docs.github.com/en/rest/releases/assets#get-a-release-asset) 的官方地址及其受限官方内容节点，不接入第三方代理。获取 GitHub 的 sha256 摘要或同一发行的 `SHA256SUMS.txt` 精确条目；下载时检查大小及 SHA-256，失败/取消只清理临时文件，目标同名则不覆盖。校验值来自与发行文件相同的 GitHub 信任来源，不是独立作者签名；不验证 GitHub 外获取的文件。下载不升级当前进程、不解压、不自动运行。README/须知的直达链接交给浏览器时，本应用无法代浏览器进行校验。
5. **第三方实用资源**：所列资料均为静态；来源、近期实质维护记录、核查日期、适用对象和各自许可见[首页](../README.md)。选择某一条只在本机读说明；手动点「原项目/发布/证据」才将对应的准确 HTTPS 地址交予浏览器。不会拉取 CFG、镜像、二进制、脚本或遥测，不会把第三方自动纳入 MIT。

## 本地储存和操作模型

- 用户主动保存的游戏路径、筛选条件、收藏和壁纸绝对路径在 `user-data/settings.json`；`notice-version.txt` 只存须知内容修订号。未识别的有效配置键在普通保存时保留；损坏/过大时使用临时默认值而不覆盖原文件。不要将配置、日志、备份或个人路径发布到 GitHub。
- 服务器/工坊结果、中文辅助、连通性记录与任务队列只在当前进程内存中存在。工坊、翻译和 GitHub 均有有界请求、数据大小及超时。调用方不会把账户凭据或原文打印到日志。
- 本地筛选不重新读盘。分类基于 VPK 可验证的目录索引或不跟随链接的松散目录内的文件路径；每类保存一个相对路径例证。一个包可以属于多类，未知/预算耗尽/内容不可读与成功识别分别标明。标签不是对功能、完整性、游戏兼容性或游戏内效果的承诺。
- 修改/恢复模组或图片前应退出游戏，确认目标与备份清单；默认值等同只读发现。写入前检查目标与旧状态，用独立备份与写入锁降低冲突风险。不覆盖原版游戏归档；发现内容后来变化时拒绝恢复。备份清单可能含个人本机路径，且是撤销所必需的，不应上传或丢弃。

## 验证范围

离线单元/交互测试使用合成 Source 信息包、Steam/GitHub/DeepL 响应、VPK/VMT/VTF/PNG 和临时游戏目录；使用启动脚本和便携版分别构造真实八个页面，自检报告包含版本、页面和网络调用计数。未使用真实用户游戏数据、收费翻译密钥或账号证明端到端运行；公开服务、网络、Steam 工坊作者的本地化及不同模组加载顺序都不由本项目保证。
