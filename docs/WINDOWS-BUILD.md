# Windows 构建与启动

本说明对应独立工程 **v0.2.1**。可从 [此次发布](https://github.com/shuzhiaa/akuma-max-l4d2/releases/tag/v0.2.1) 获取 Windows x64 便携包及 `SHA256SUMS.txt`，也可从同名 Git 标签自行构建。

## 使用成品

把 `AkumaMax-0.2.1-Windows-x64.zip` 全部解压，再打开 `AkumaMax\AkumaMax.exe`。第一次正常启动会显示作者与使用须知，关闭后仍可从主界面重新打开。不要只复制 exe：同级 `_internal` 提供 Python 与 Tcl/Tk。无需另装 Python，也不用管理员权限。此版没有代码签名；SHA-256 可核对下载是否与所选发布包一致，不等同于发布者签名。不要为运行本项目关闭 Windows 安全防护。

## 从源码启动

需要 **Python 3.11 或更新版本，含 tkinter 和 Tcl/Tk**。从 [v0.2.1 标签](https://github.com/shuzhiaa/akuma-max-l4d2/tree/v0.2.1) 下载源码并解压，或解压构建脚本单独生成的 `AkumaMax-0.2.1-source.zip`。进入有 `start.cmd` 的目录，双击该文件。也可以在项目根目录运行：

```powershell
py -3 -m akuma_max
py -3 -m unittest discover -s tests -v
```

源码包不含 CPython、Tcl/Tk 或第三方打包工具。它包含应用模块、自动化测试、构建脚本及明确列入的文档；不会通过递归压缩整个工作目录来收集文件。

## 离线构建

目标系统是 Windows 10/11 x64。在本项目根目录使用安装了 Tcl/Tk、HTML 文档和下列打包工具的 Windows x64 Python。脚本**不联网、不调用 pip 安装任何东西**。在本机验证使用的是 python.org CPython 3.12.10 x64，PyInstaller 6.22.3、pyinstaller-hooks-contrib 2026.11、altgraph 0.17.5、packaging 26.3、pefile 2024.8.26、pywin32-ctypes 0.2.3、setuptools 78.1.0。这里列出的是此次构建环境，不是要求将日常 Python 降级。冻结版要求上述 CPython 小版本（UCD 15.0 / OpenSSL 3.0.16），因为额外许可声明与它匹配；升级 Python 时须一并审阅许可清单。不同工具版本或架构不能假定有相同的哈希值。

```powershell
# 构建、在独立临时设置目录中做离屏启动检查、再从头构建一次并逐文件比较：
py -3.12 -I -B tools\build_windows.py --verify-rebuild

# 只输出源码，不需 PyInstaller：
py -3 -I -B tools\build_windows.py --source-only

# 验证但不输出成品，例如检查开发中的快照：
py -3.12 -I -B tools\build_windows.py --check-only
```

如果缺少工具或对应许可文件，优先使用源码启动，不要把未验证的 exe 当作可分发成品。可在自己选择、信任的构建环境中单独准备依赖；本脚本只使用已安装的发行包记录和匹配的 CPython 组件。它不会寻找、调用或复制任何旧版应用。

### 输出及验证

默认写入由应用版本决定的目录（此版为 `dist\v0.2.1\`）：

- `AkumaMax\AkumaMax.exe`：本地即可启动的程序，必须保留整个文件夹。
- `AkumaMax-0.2.1-Windows-x64.zip`：与上面文件夹内容相同的便携包。
- `AkumaMax-0.2.1-source.zip`：独立源码与测试，带 `start.cmd`。
- `SHA256SUMS.txt`：供官方更新功能使用，只列出 Windows 便携 ZIP（小写 SHA-256、两个半角空格、精确文件名）。源码 ZIP 另有同名 `.sha256` 校验文件。应用文件夹的 `FILES.sha256` 包含 exe 及其他随包文件的摘要。

```powershell
Get-FileHash .\dist\v0.2.1\AkumaMax-0.2.1-Windows-x64.zip -Algorithm SHA256
Get-FileHash .\dist\v0.2.1\AkumaMax\AkumaMax.exe -Algorithm SHA256
Get-Content .\dist\v0.2.1\SHA256SUMS.txt
```

上述构建命令只生成本地文件，不创建或修改 GitHub Release。GitHub 会从 v0.2.1 标签生成源码下载，它与本工具单独生成的源码 ZIP 不是同一个归档，不要拿两者的哈希值互比。更新页只按用户操作检查版本或保存通过校验的 ZIP；不会自动解压、运行安装器或覆盖正在使用的程序。手动更新时先将新包完整解压到新的文件夹，保留旧版和自己的 `user-data`，确认新版本可用后再决定是否迁移。

默认不会覆盖现有的不同内容。需保留上一版并输出新版时，加 `--label v2` 写入 `dist\v2\`。生产发布前请在目标 Windows 版本和最小权限账户上另行验证；本机离屏验证不能代替异机、真实游戏或真实联网验收。

### 隔离、可重复性和许可

- 输入只取新项目的 Python 模块、测试和指定文档。个人设置、日志、缓存、游戏/Steam 数据、API 密钥、Git 历史、`build/` 和 `dist/` 不作为打包输入。
- 临时 venv 不带系统 site-packages，仅从安装记录拷入上述七个构建工具。构建进程使用临时 HOME/APPDATA/TEMP、限定 PATH、固定哈希顺序和固定的归档时间戳。不执行旧项目，不收集用户目录。
- PyInstaller 使用 **onedir、windowed、无 UPX**；Windows 自带的 API-set/UCRT 转发 DLL 不随项目重复分发。冻结后通过真正的 exe 运行 `--smoke-test --data-dir ... --smoke-report ...`：在临时资料目录中创建隐藏的 Tk 窗口、装入服务器、工坊、模组、素材、资源、任务、更新、外观页面，检查版本、报告和退出码；启动时不得自动联网或启动游戏。ZIP 还会在生成后对比每个条目的来源、字节和 CRC。
- `--verify-rebuild` 使用不同的构建目录做两次干净的冻结并逐文件对照（包括 exe）；再对两份独立生成的 Windows ZIP 比对哈希。ZIP 的条目顺序、时间及权限固定。只对实际验证的同一来源/工具链作可重复性承诺，不保证不同 CPython 构建、Windows 版本或压缩器的二进制相同。
- `AKUMA-MAX-BUILD.json` 记录应用版本、来源摘要、工具版本及实际 native 文件清单。`RUNTIME-NOTICES.md` 说明第三方组件，Windows 包自带对应的许可文件。本项目原创新代码按根目录 `LICENSE` 中的 MIT 许可；这不改变任何第三方运行时自身的条款。