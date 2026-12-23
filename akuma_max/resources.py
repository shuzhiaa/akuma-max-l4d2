"""Locally shipped, link-only recommendations, verified 2026-12-23 against project sources.

Included on evidence of recent releases or maintenance since 2026-06-23. A current star
count alone does not establish growth. No third-party programs, CFGs, assets or scripts
from these projects are copied, fetched on import or installed by Akuma Max.
"""
from __future__ import annotations

CHECKED = "2026-12-23"
WINDOW_START = "2026-06-23"

RESOURCES = (
    {"name":"Ultimate Config for L4D2","kind":"配置参考","scenario":"Windows 玩家 · 对照游戏选项",
     "purpose":"用于了解 L4D2 的画面与客户端配置取舍，不是通用提帧保证。建议先备份原配置，仅比较你理解的选项；直接套用可能重置设置或键位。",
     "license":"CC0-1.0（项目配置）","updated":"2026-07-23","checked":CHECKED,
     "evidence":"维护提交修正了 ALT 键绑定；维护者同时说明维护频率已降低。此条依据实际提交，不代表仍持续更新或涨星。",
     "url":"https://github.com/theletterjwithadot/Ultimate-Config-for-L4D2","release_url":"",
     "evidence_url":"https://github.com/theletterjwithadot/Ultimate-Config-for-L4D2/commit/4c4d7770f554d51dcc82bce501087bb2eca733d6"},
    {"name":"Intel PresentMon","kind":"性能测量","scenario":"Windows 玩家 · 比较帧时间",
     "purpose":"在同一场景比较设置调整前后的帧时间，帮助区分平均帧率和卡顿。它是通用 Windows 测量工具，不会替游戏优化性能。",
     "license":"MIT","updated":"2026-12-04","checked":CHECKED,
     "evidence":"Intel 在原项目发布稳定版 v2.6.1。本工具只打开原始说明或发布页，不安装驱动和采集服务。",
     "url":"https://github.com/GameTechDev/PresentMon","release_url":"https://github.com/GameTechDev/PresentMon/releases/tag/v2.6.1",
     "evidence_url":"https://github.com/GameTechDev/PresentMon/releases/tag/v2.6.1"},
    {"name":"VPKEdit","kind":"模组制作","scenario":"作者 · 查看自己有权使用的 VPK",
     "purpose":"检查 VPK 中的目录和文件，适合了解自制附加包结构。建议打开作品副本；不要直接修改游戏自带包。工具自身的响应速度不等于游戏帧率。",
     "license":"MIT","updated":"2026-09-15","checked":CHECKED,
     "evidence":"维护提交改善 Windows 上档案目录树的响应；据此入选，不把该日期写成程序发布日。",
     "url":"https://github.com/craftablescience/VPKEdit","release_url":"https://github.com/craftablescience/VPKEdit/releases",
     "evidence_url":"https://github.com/craftablescience/VPKEdit/commit/23967889a0e53290262e6e12637dcc099f83ed84"},
    {"name":"LinuxGSM","kind":"专服维护","scenario":"Linux 服主 · 维护 L4D2 专用服务器",
     "purpose":"原项目提供 L4D2 专服的管理、监控、备份与更新说明；不适用于给 Windows 游戏客户端提帧。应先备份服务端，核对发行版支持。",
     "license":"自身代码 MIT；部分美术 CC BY-SA","updated":"2026-11-08","checked":CHECKED,
     "evidence":"官方发布 v26.6.0；项目的 l4d2server 页面明确列出本游戏。不同组件的许可不能都算作 MIT。",
     "url":"https://linuxgsm.com/servers/l4d2server/","release_url":"https://github.com/GameServerManagers/LinuxGSM/releases/tag/v26.6.0",
     "evidence_url":"https://github.com/GameServerManagers/LinuxGSM/releases/tag/v26.6.0","license_url":"https://github.com/GameServerManagers/LinuxGSM/blob/master/LICENSE.md"},
    {"name":"GameDig","kind":"专服诊断","scenario":"服主 · 检查已知服务器状态",
     "purpose":"项目支持列表明确列出 l4d2，可用于核对自己或获准管理的已知游戏服是否响应状态查询。它不是全网房间目录，也不是玩家客户端加速器。",
     "license":"MIT","updated":"2026-11-16","checked":CHECKED,
     "evidence":"原项目更新生产依赖；支持游戏表可用于核对 L4D2 适配范围。",
     "url":"https://github.com/gamedig/node-gamedig","release_url":"",
     "support_url":"https://github.com/gamedig/node-gamedig/blob/master/GAMES_LIST.md",
     "evidence_url":"https://github.com/gamedig/node-gamedig/commit/22e455f393583c44e977e07d4a1d368bf50d3413"},
    {"name":"L4D2 Server Docker Compose","kind":"专服部署","scenario":"服主 · Docker 环境的合作模式专服",
     "purpose":"给已有 Docker 经验的服主对照合作模式专服的维护方式。它会影响托管环境、存档与服务器行为，不适合用来优化 Windows 客户端，也不会从本工具拉取镜像或运行脚本。",
     "license":"MIT（此项目文件，非镜像中所有软件）","updated":"2026-11-14","checked":CHECKED,
     "evidence":"原项目发布 v1.5.1，改进了服务器进程终止时的诊断。采用发布记录作为近期活动证据。",
     "url":"https://github.com/heyvaldemar/l4d2-server-docker-compose","release_url":"https://github.com/heyvaldemar/l4d2-server-docker-compose/releases/tag/v1.5.1",
     "evidence_url":"https://github.com/heyvaldemar/l4d2-server-docker-compose/releases/tag/v1.5.1"},
)
