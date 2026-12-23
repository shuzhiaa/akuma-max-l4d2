# 随包运行时与第三方声明

此文仅说明 Windows 成品中随附的第三方运行时。本项目原创新代码使用根目录 `LICENSE` 中的 MIT 许可；此选择不改变第三方运行时条款，也不代表与 Valve、Steam、Python、Tcl/Tk、Microsoft 或 PyInstaller 存在隶属或认可关系。独立源码包不包含下列第三方运行时的副本。

Windows 便携包内：

| 组件 | 所附来源或声明 |
| --- | --- |
| CPython 解释器、标准库和来自该 Windows 发行版的扩展 | `THIRD-PARTY-LICENSES/CPython-Windows-LICENSE.txt` 是构建用 CPython Windows 安装所附原始条款，含 PSF 及先前发行协议、该 Windows 构建的附加条款和随附组件声明。 |
| 标准库及其引入的代码 | `CPython-incorporated-software.txt` 来自同一解释器安装的官方许可文档。它同时列出若干未必进入这个小型应用的标准库组件。以 `AKUMA-MAX-BUILD.json` 的实际原生文件清单为准。 |
| Tcl/Tk 和 Tk 脚本 | Tcl/Tk 来自所选 CPython，而非旧应用；原始声明在 CPython Windows 许可文件和 `Tk-license.terms.txt`。如果所用 Tcl 目录本身提供许可文件亦会一同复制。Tcl/Tk 脚本中已有的版权声明保持原样。 |
| PyInstaller 引导程序和运行时钩子 | `PyInstaller-COPYING.txt` 保留当前安装包的完整条款：引导程序与相关文件使用 GPL-2.0-or-later 及 bootloader 例外；运行时钩子及相关的额外运行时模块使用 Apache-2.0。打包时没有修改引导程序。例外并非对项目应用代码选择 GPL 的声明。 |
| 随 CPython 带入的本地库和 Microsoft C/C++ 运行时代码 | 对照清单中的文件名与 `Native-file-copyrights.json` 中保留的 Windows 版本资源（若文件提供），以及 CPython Windows 条款；底层库并非本项目原创。对于随附的 OpenSSL 3 组件，Apache-2.0 文本也包含在随包原始条款中。 |

补充来源与版本：

- 这个 CPython 的 `unicodedata.unidata_version` 是 **15.0.0**。`Unicode-2022-data-notice.txt` 保留发布时期由 Unicode 发布的通用数据/软件许可段（[Unicode 官方 2022 许可](https://github.com/unicode-org/icu/blob/release-72-1/icu4c/LICENSE) 的首段，并不表示包含 ICU）；另附 [Unicode 当前通用数据许可 v3](https://www.unicode.org/license.txt) 及其 [适用范围](https://www.unicode.org/copyright.html)。原发布中任何专有声明仍应保留。
- `OpenSSL-3.0.16-LICENSE.txt` 是与运行时匹配的 [OpenSSL 3.0.16 官方许可](https://github.com/openssl/openssl/blob/openssl-3.0.16/LICENSE.txt)。
- CPython 自带的 HACL* 生成代码：`CPython-HACL-generated-C-notice.txt` 保留 [CPython 3.12.10 对应文件](https://github.com/python/cpython/blob/v3.12.10/Modules/_hacl/Hacl_Hash_SHA2.c) 开头的许可声明（仅许可，未复制代码）。[项目说明](https://github.com/hacl-star/hacl-star#license) 区分项目许可及生成 C 代码的 MIT 选项。

以上所列的完整许可文件位于 Windows 包的 `THIRD-PARTY-LICENSES/`。仅用于构建的 PyInstaller、hooks、pefile 等开发工具不作为应用依赖分发；进入最终程序的 PyInstaller 运行时部分另按其随附声明处理。新版若引入其他外部库、数据、图标或游戏素材，应先更新清单和所需许可，再分发。本版本不会把游戏的 VPK、地图、贴图、Steam 文件或用户配置拿来装入运行时。