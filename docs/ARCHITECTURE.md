# 架构、来源与数据流

功能边界来自公开需求，所有界面与服务在新的源码树内实现。没有从其他同名工具提取、翻译或改名旧模块，也没有分析既有程序的二进制。此说明描述本仓库行为，不对无关程序作授权或安全判断。

## 模块

- `akuma_max/__main__.py`：源码/便携版共用入口、版本和无网络的真实窗口自检。
- `notice.py`：从统一作者信息展示署名与使用须知。只记录提示内容版本，普通更新不重复提示；可从侧栏重开。
- `ui.py`、`widgets.py`：中文桌面外壳、导航、原生表格、主题和图片预览。
- `online_ui.py`、`local_ui.py`：把点按行为转换为明确的查询/修改、显示结果或确认目标；后台线程不接触 Tk 控件。
- `jobs.py`：单一后台队列。等候、执行、成功、失败和取消分别显示；同一任务不重复入队。仅保留本次会话的有限历史。
- `state.py`：便携偏好，UTF-8 JSON 临时写入/替换；读取和启动不创建配置目录。
- `servers.py`、`workshop.py`：独立网络适配层。没有后台轮询或自动对目录中的每台主机测量。
- `mods.py`、`assets.py`：本机严格限定的读取、检查、计划、备份、提交与还原。读取 VPK 的必要目录和指定材质，不向文件系统批量解包；不修改可执行文件。
- `tests/`：离线协议、格式、只读约束、错误处理、文件写入/还原，以及真实 Tk 界面的交互测试，使用原创的合成数据。
- `tools/build_windows.py`：参见[Windows 构建说明](WINDOWS-BUILD.md)。源码模式除 Python 及其标准库/Tk 组件外不依赖 PyPI 运行时包。

## 什么时候会访问网络

1. **载入社区房间**：只从 [srcdslist API](https://srcdslist.com/api) 读取所选 L4D2 模式的受限数量快照，来源会看到连接本身的 IP 和请求模式。目录由社区独立经营；不请求地图缩略图、玩家资料或账户信息。服务有请求限制，可能暂时不可用。
2. **实测服务器**：用户逐台发起 Source 服务器信息查询；只读取名称、地图和统计等必要信息。拒绝非目标游戏或无法解析的回复，设置长度/时间上限。显示本次往返时间。控制台端口、查询端口和游戏端口不会当成同一概念。
3. **同一公网地址的端口**：[Valve ISteamApps / GetServersAtAddress](https://partner.steamgames.com/doc/webapi/ISteamApps#GetServersAtAddress) 只接收输入的单个公网 IPv4；过滤游戏 ID 550。官方文档中的全局 [GetServerList](https://partner.steamgames.com/doc/webapi/ISteamApps#GetServerList) 要求出版商密钥和安全服务端，桌面程序不调用它。
4. **工坊公开元数据**：[GetPublishedFileDetails 与 GetCollectionDetails](https://partner.steamgames.com/doc/webapi/ISteamRemoteStorage#GetPublishedFileDetails) 按官方数字 ID 获取本游戏物品，合集只展开直接成员并过滤不可用内容；大型合集有读取上限。可选 [QueryFiles](https://partner.steamgames.com/doc/webapi/IPublishedFileService#QueryFiles) 仅用本机当前进程中的个人 Web API 用户密钥请求首批结果。默认选择[Steam 官方网页](https://steamcommunity.com/app/550/workshop/)搜索可免密钥。适用 [Steam Web API 条款](https://steamcommunity.com/dev/apiterms)；不要共享密钥。
5. **外部打开**：明确点击时将受限的 Steam 官方链接交给浏览器或 Steam。打开详情不是订阅成功；打开连接页也不是已成功加入游戏。

## 本机文件与隐私

本工具没有开发者遥测、云账户或中央数据库。界面显示的工坊/服务器结果和操作历史仅在内存中留于当前会话。首次须知的版本单独保存在 `user-data/notice-version.txt`，不会重写、清理或恢复设置；你选择保存的游戏目录、筛选条件、收藏和壁纸路径写入 `user-data/settings.json`。选中的壁纸、模组和章节预览仅供本机显示，不上传。使用者的文件和备份存储于其自行选择的设备位置/所在地，维护者不接收它们；Steam、浏览器及可选社区目录可能按其各自策略处理请求或留存网络日志。

备份目录按模组开关和章节图片分开。备份里的清单可能带有个人文件路径；其他使用者不应获得这些备份。应用内还原必须由用户选清单并确认；目标/内容与预期不一致时拒绝操作。不要删除自己仍需恢复的备份。

## 验证层次

离线测试使用合成协议包、HTTP 记录、VPK/VMT/VTF/PNG、模拟游戏目录和可重复的 Tk 操作；从源码/独立 EXE 运行的 smoke 检查确认页面构造且启动不联网。编译包审计与原始第三方许可另见构建说明。公开只读 API 的实连检查和在真实游戏内验证是不同层次；不使用用户的真实 Steam 账户、现有游戏目录或账号密钥来冒充端到端游戏验证。
