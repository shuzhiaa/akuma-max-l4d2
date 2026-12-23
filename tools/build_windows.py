"""Build a source ZIP and a self-contained Windows/Tk folder without downloading anything."""
from __future__ import annotations

import argparse
import ast
from hashlib import sha256
from html.parser import HTMLParser
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import venv
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
APP = "AkumaMax"
DISTS = ("PyInstaller", "pyinstaller-hooks-contrib", "altgraph", "packaging",
         "pefile", "pywin32-ctypes", "setuptools")
REFERENCE = dict(zip(DISTS, ("6.22.3", "2026.11", "0.17.5", "26.3",
                             "2024.8.26", "0.2.3", "78.1.0")))
NOTICE_HASHES = {
    "Unicode-2022-data-notice.txt": "68f5b9f5ea36881a0942ba02f558e9e1faf76cc09cb165ad801744c61b738844",
    "Unicode-v3.txt": "e7a93b009565cfce55919a381437ac4db883e9da2126fa28b91d12732bc53d96",
    "OpenSSL-3.0.16-LICENSE.txt": "657443fd2340ed2d45d44ceb57df718bc810abcc060a9032f93759c4afab9fa2",
    "CPython-HACL-generated-C-notice.txt": "998ce04fb8ad9dedb0bc1b44938f8c3dcf1089780fa105ce1c8c30fb5554d78c",
}
FIXED_DATE = (2000, 1, 1, 0, 0, 0)
EPOCH = "946684800"
TAG = "AKUMA-MAX-BUILD.json"
# Explicit application requirements: no database / LZMA / packaging services.
# Do not ship unused optional development or compression backends.
SKIP = ("lzma", "_lzma", "sqlite3", "_sqlite3", "pip", "setuptools", "pkg_resources",
        "IPython", "numpy", "PIL", "pytest", "idlelib")
SOURCE_ROOT_FILES = ("README.md", "start.cmd", "pyproject.toml", ".gitignore",
                     "LICENSE", "LICENSE.txt", "LICENSE.md", "NOTICE", "NOTICE.md")
SOURCE_DOCS = ("WINDOWS-BUILD.md", "RUNTIME-NOTICES.md", "ACCEPTANCE.md",
               "ACCEPTANCE-TESTS.md", "ARCHITECTURE.md", "FEATURES.md", "CLEANROOM.md",
               "CLEAN-ROOM.md", "SOURCES.md", "PRIVACY.md", "TESTING.md", "LIMITATIONS.md",
               "workspace.png", "first-run.png", "workshop.png", "updates.png", "resources.png")
REQUIRED_PAGES = frozenset(("servers", "workshop", "mods", "assets", "resources", "jobs", "updates", "appearance"))


def stop(msg: str):
    raise RuntimeError(msg)


def is_link(path: Path) -> bool:
    return path.is_symlink() or bool(
        getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def child(path: Path, parent: Path) -> Path:
    """Reject symlink, junction and outside destinations before traversing/writing."""
    par = parent.resolve(strict=True)
    rel = path.absolute().relative_to(par)
    cur = par
    for part in rel.parts:
        if part in (".", ".."):
            stop(f"Unsafe component: {part}")
        cur = cur / part
        if os.path.lexists(cur) and is_link(cur):
            stop(f"Link or reparse point is not a build input/output: {cur}")
    if cur.resolve() != path.absolute() or not cur.is_relative_to(par):
        stop(f"Path left requested work area: {path}")
    return cur


def files(folder: Path):
    """Enumerate regular files of an owned, already-validated subtree, never links."""
    for p in sorted(folder.iterdir(), key=lambda item: item.name):
        if is_link(p):
            stop(f"Unexpected link: {p}")
        if p.is_dir():
            yield from files(p)
        elif p.is_file():
            yield p


def sources():
    selected: dict[str, Path] = {}
    def add(p: Path):
        p = child(p, ROOT)
        if p.is_file():
            selected[p.relative_to(ROOT).as_posix()] = p

    for name in SOURCE_ROOT_FILES:
        add(ROOT / name)
    for name in SOURCE_DOCS:
        add(ROOT / "docs" / name)
    add(ROOT / "tools" / "build_windows.py")
    for name in NOTICE_HASHES:
        add(ROOT / "docs" / "runtime-licenses" / name)

    def add_code_dir(p: Path):
        for f in sorted(p.iterdir()):
            if f.name.startswith(".") or f.name == "__pycache__":
                continue
            if is_link(f):
                stop(f"Linked file/folder in source package: {f}")
            if f.is_file() and f.suffix == ".py" and f.stem.isidentifier():
                add(f)
            elif f.is_dir() and f.name.isidentifier():
                add_code_dir(f)
    for top in ("akuma_max", "tests"):
        src = child(ROOT / top, ROOT)
        if src.is_dir():
            add_code_dir(src)
    required = ("akuma_max/__init__.py", "akuma_max/__main__.py", "start.cmd",
                "docs/WINDOWS-BUILD.md", "docs/RUNTIME-NOTICES.md")
    for name in required:
        if name not in selected:
            stop(f"Missing required source file: {name}")
    return dict(sorted(selected.items()))


def digest(path: Path) -> str:
    with path.open("rb") as fh:
        return sha256(fh.read()).hexdigest()


def write_text(path: Path, data: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding="utf-8", newline="\n")


def write_json(path: Path, obj):
    write_text(path, json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n")


def treehash(folder: Path) -> dict[str, str]:
    return {f.relative_to(folder).as_posix(): digest(f) for f in files(folder)}


def sumtext(hashes: dict[str, str]) -> str:
    return "".join(f"{hashes[name]}  {name}\n" for name in sorted(hashes))


def archive(folder: Path, name: str, target: Path):
    with ZipFile(target, "x", compression=ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted(files(folder), key=lambda p: p.relative_to(folder).as_posix()):
            zi = ZipInfo(f"{name}/{f.relative_to(folder).as_posix()}", FIXED_DATE)
            zi.create_system = 3
            zi.external_attr = 0o100644 << 16
            z.writestr(zi, f.read_bytes(), compress_type=ZIP_DEFLATED, compresslevel=9)
    # Test CRCs, exact path inventory, and content against the staged tree.
    with ZipFile(target) as z:
        if z.testzip() or set(z.namelist()) != {f"{name}/{p}" for p in treehash(folder)}:
            stop(f"Bad ZIP or changed entries: {target.name}")
        for rel, h in treehash(folder).items():
            if sha256(z.read(f"{name}/{rel}")).hexdigest() != h:
                stop(f"Archive verification failed at {rel}")


def snapshot(stage: Path):
    dest = stage / "source"
    dest.mkdir()
    for rel, f in sources().items():
        new = dest / rel
        new.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, new)
    hashes = treehash(dest)
    write_text(dest / "SOURCE-FILES.sha256", sumtext(hashes))
    return dest, hashes


def appversion(src: Path) -> str:
    module = ast.parse((src / "akuma_max" / "__init__.py").read_text(encoding="utf-8-sig"))
    for stmt in module.body:
        if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__version__"
                                                for t in stmt.targets):
            val = ast.literal_eval(stmt.value)
            if isinstance(val, str) and re.fullmatch(r"[0-9][0-9A-Za-z.+_-]{0,50}", val):
                return val
    stop("Can't read a literal __version__ from akuma_max/__init__.py")


def setup_tools(stage: Path):
    if sys.platform != "win32" or platform.machine().upper() not in ("AMD64", "X86_64") or sys.maxsize <= 2**32:
        stop("Frozen target is 64-bit Windows x64 only; --source-only works on other hosts.")
    versions = {d: metadata.version(d) for d in DISTS}
    import ssl, unicodedata
    if (sys.version_info[:3] != (3, 12, 10) or unicodedata.unidata_version != "15.0.0"
            or ssl.OPENSSL_VERSION.split()[1] != "3.0.16"):
        stop("Frozen runtime notices target CPython 3.12.10 (UCD 15.0.0/OpenSSL 3.0.16). "
             "Use --source-only or review/update the toolchain and notices before another binary build.")
    if versions != REFERENCE:
        print("Build tools differ from the reference. Compare the recorded versions in the output.")
    envdir = child(stage / "venv", stage)
    venv.EnvBuilder(with_pip=False, symlinks=False).create(envdir)
    site = envdir / "Lib" / "site-packages"
    for name in DISTS:
        dist = metadata.distribution(name)
        installed = Path(dist.locate_file("")).resolve()
        if not any(installed.is_relative_to(Path(p).resolve()) for p in (sys.prefix, sys.base_prefix)):
            stop(f"{name} isn't in the selected Python installation")
        if dist.files is None:
            stop(f"{name} has no installed file record")
        for path in dist.files:
            if (path.is_absolute() or ".." in path.parts or "__pycache__" in path.parts
                    or path.suffix.lower() in (".pyc", ".pyo")):
                continue
            orig = child(Path(dist.locate_file(path)), installed)
            if not orig.is_file():
                continue
            new = child(site / path, site)
            new.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(orig, new)
    return envdir, versions


def clean_env(stage: Path, envdir: Path) -> dict[str, str]:
    # Pass no profile locations, credentials, Python paths or arbitrary PATH entries through.
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "ComSpec", "PATHEXT", "OS",
                                     "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS")
           if k in os.environ}
    home = stage / "isolated-home"
    tmp = home / "temp"
    for d in (tmp, home / "roaming", home / "local", home / "programdata", home / "pyi"):
        d.mkdir(parents=True, exist_ok=True)
    base = Path(sys.base_prefix)
    win = Path(os.environ["SystemRoot"])
    env.update(PATH=os.pathsep.join(map(str, (envdir / "Scripts", base, base / "DLLs",
                                               win / "System32", win))),
               HOME=str(home), USERPROFILE=str(home), APPDATA=str(home / "roaming"),
               LOCALAPPDATA=str(home / "local"), PROGRAMDATA=str(home / "programdata"),
               TEMP=str(tmp), TMP=str(tmp), PYINSTALLER_CONFIG_DIR=str(home / "pyi"),
               PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0",
               PYTHONSAFEPATH="1", PYTHONUTF8="1", SOURCE_DATE_EPOCH=EPOCH)
    return env


def run(cmd, cwd, env, timeout):
    result = subprocess.run(list(map(str, cmd)), cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout,
                            text=True, encoding="utf-8", errors="replace",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        stop(f"{Path(cmd[0]).name} exited {result.returncode}:\n{result.stdout[-5000:]}")
    return result.stdout


def audit(tocfile: Path, work: Path, src: Path, envdir: Path):
    """A reference to user-site, non-tool packages, or unrelated native DLLs fails the build."""
    records = ast.literal_eval(tocfile.read_text(encoding="utf-8"))
    pybase = Path(sys.base_prefix).resolve()
    # The original Python install, not its global site-packages, is a runtime source.
    globsite = pybase / "Lib" / "site-packages"
    packager = (envdir / "Lib" / "site-packages" / "PyInstaller").resolve()
    windir = Path(os.environ["SystemRoot"]).resolve() / "System32"
    os_contracts = set()
    def walk(obj):
        if isinstance(obj, (tuple, list)):
            if (len(obj) == 3 and all(isinstance(i, str) for i in obj)
                    and (obj[2] in ("BINARY", "EXTENSION", "DATA", "PYSOURCE", "PYMODULE", "EXECUTABLE")
                         or obj[2].startswith(("PYSOURCE-", "PYMODULE-")))):
                f = Path(obj[1])
                if f.is_absolute():
                    p = f.resolve()
                    if p.is_relative_to(globsite):
                        stop(f"Unexpected global package in runtime: {obj[0]}")
                    if (p.parent == windir and obj[2] == "BINARY" and Path(obj[0]).name == obj[0]
                            and p.name.casefold() == obj[0].casefold()
                            and re.fullmatch(r"(?:api-ms-win-(?:core|crt)-[a-z0-9-]+|ucrtbase)\.dll", p.name, re.I)):
                        # These interface forwarders/CRT are provided by Windows 10/11 itself.
                        os_contracts.add(obj[0])
                    elif p.parent == windir and re.fullmatch(r"(?:msvcp|vcruntime|concrt)[\w.-]+\.dll", p.name, re.I):
                        supplied = pybase / p.name
                        if not supplied.is_file() or digest(supplied) != digest(p):
                            stop(f"System runtime is not identical to CPython's redistributable: {p.name}")
                    elif not (p.is_relative_to(src) or p.is_relative_to(work) or p.is_relative_to(packager)
                              or any(p.is_relative_to(pybase / area) for area in ("Lib", "DLLs", "tcl"))
                              or (p.parent == pybase and re.fullmatch(
                                  r"(?:python[0-9]+|vcruntime[0-9_]+)\.dll", p.name, re.I))):
                        stop(f"Unreviewed runtime origin for {obj[0]}: {p}")
            else:
                for item in obj:
                    walk(item)
        elif isinstance(obj, dict):
            for item in obj.values():
                walk(item)
    walk(records)
    return os_contracts


class LicenseText(HTMLParser):
    """Extract the installed CPython incorporated-software notices as local text."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.text = []
    def handle_starttag(self, tag, attrs):
        if tag == "section":
            if self.depth or dict(attrs).get("id") == "licenses-and-acknowledgements-for-incorporated-software":
                self.depth += 1
        if self.depth and tag in ("p", "pre", "li", "h2", "h3"):
            self.text.append("\n")
    def handle_endtag(self, tag):
        if self.depth:
            if tag in ("p", "pre", "li", "h2", "h3"):
                self.text.append("\n")
            if tag == "section":
                self.depth -= 1
    def handle_data(self, data):
        if self.depth and data != "\N{PILCROW SIGN}":
            self.text.append(data)


def notices(bundle: Path, src: Path):
    d = bundle / "THIRD-PARTY-LICENSES"
    d.mkdir()
    base = Path(sys.base_prefix)
    shutil.copyfile(base / "LICENSE.txt", d / "CPython-Windows-LICENSE.txt")
    page = base / "Doc" / "html" / "license.html"
    if not page.is_file():
        stop("CPython's matching installed HTML documentation is needed for binary notices.")
    parser = LicenseText()
    parser.feed(page.read_text(encoding="utf-8"))
    body = "".join(parser.text).strip()
    if not all(x in body.lower() for x in ("expat", "openssl", "zlib")):
        stop("Incomplete installed CPython third-party notice page.")
    write_text(d / "CPython-incorporated-software.txt", body + "\n")
    import tkinter
    interp = tkinter.Tcl()  # Tcl only, no window
    tc = Path(interp.eval("info library")).resolve()
    tk = tc.parent / ("tk" + str(tkinter.TkVersion))
    tklicense = child(tk / "license.terms", base)
    shutil.copyfile(tklicense, d / "Tk-license.terms.txt")
    if (tc / "license.terms").is_file():
        shutil.copyfile(child(tc / "license.terms", base), d / "Tcl-license.terms.txt")
    # On python.org Windows builds the complete Tcl and Tk grants are also in LICENSE.txt.
    if "regents of the university of" not in (base / "LICENSE.txt").read_text(encoding="utf-8").lower():
        stop("Installed CPython license lacks the Tcl/Tk notices; verify the runtime before release.")
    dist = metadata.distribution("PyInstaller")
    items = [f for f in (dist.files or []) if f.name == "COPYING.txt"]
    if len(items) != 1:
        stop("Missing/ambiguous PyInstaller licensing record.")
    shutil.copyfile(dist.locate_file(items[0]), d / "PyInstaller-COPYING.txt")
    for name, expected in NOTICE_HASHES.items():
        license_file = src / "docs" / "runtime-licenses" / name
        # Git may use CRLF on Windows; compare the normalized, original notice text.
        data = license_file.read_text(encoding="utf-8").replace("\r\n", "\n").encode("utf-8")
        if sha256(data).hexdigest() != expected:
            stop(f"Reviewed supplementary license missing/changed: {name}")
        (d / name).write_bytes(data)
    shutil.copyfile(src / "docs" / "RUNTIME-NOTICES.md", bundle / "RUNTIME-NOTICES.md")
    return {"tcl_patchlevel": interp.eval("info patchlevel"), "tk_abi": str(tkinter.TkVersion)}


def first_party_modules(src: Path) -> set[str]:
    # src is our reviewed, link-free snapshot, never a user profile or third-party plugin tree.
    names = set()
    for f in (src / "akuma_max").rglob("*.py"):
        parts = list(f.relative_to(src).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        names.add(".".join(parts))
    return names


def audit_frozen_modules(executable: Path, src: Path) -> list[str]:
    """Only read this newly built archive. Confirm its app modules and non-private code paths."""
    from types import CodeType
    from PyInstaller.archive.readers import CArchiveReader
    outer = CArchiveReader(str(executable))
    slots = [n for n in outer.toc if n.lower().endswith(".pyz")]
    if len(slots) != 1:
        stop("Unexpected frozen Python archive layout.")
    inner = outer.open_embedded_archive(slots[0])
    found = sorted(name for name in inner.toc if name == "akuma_max" or name.startswith("akuma_max."))
    want = first_party_modules(src)
    if set(found) != want:
        stop(f"Missing or unexpected frozen app modules: {sorted(set(found) ^ want)}")
    def inspect_code(co: CodeType):
        name = co.co_filename.replace("\\", "/")
        if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
            stop(f"Build-machine path in a frozen application module: {name}")
        for item in co.co_consts:
            if isinstance(item, CodeType):
                inspect_code(item)
    for name in found:
        co = inner.extract(name)
        if not isinstance(co, CodeType):
            stop(f"Missing code in frozen application module: {name}")
        inspect_code(co)
    return found


def native_info(path: Path) -> dict[str, str]:
    """Preserve embedded company/version/copyright strings from redistributed Windows files."""
    import ctypes as C
    from ctypes import wintypes as W
    lib = C.WinDLL("version", use_last_error=True)
    sizefn = lib.GetFileVersionInfoSizeW
    sizefn.argtypes = [W.LPCWSTR, C.POINTER(W.DWORD)]
    sizefn.restype = W.DWORD
    get = lib.GetFileVersionInfoW
    get.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p]
    get.restype = W.BOOL
    query = lib.VerQueryValueW
    query.argtypes = [C.c_void_p, W.LPCWSTR, C.POINTER(C.c_void_p), C.POINTER(W.UINT)]
    query.restype = W.BOOL
    size = sizefn(str(path), None)
    if not size:
        return {}
    blob, address, length = C.create_string_buffer(size), C.c_void_p(), W.UINT()
    if not get(str(path), 0, size, blob):
        return {}
    translations = []
    if query(blob, r"\VarFileInfo\Translation", C.byref(address), C.byref(length)):
        a = C.cast(address, C.POINTER(W.WORD))
        translations = [f"{a[i]:04x}{a[i+1]:04x}" for i in range(0, length.value // 2 - 1, 2)]
    result = {}
    for key in ("CompanyName", "ProductName", "ProductVersion", "FileVersion", "LegalCopyright"):
        for tr in translations + ["040904b0", "000004b0", "040904e4"]:
            if query(blob, f"\\StringFileInfo\\{tr}\\{key}", C.byref(address), C.byref(length)) and length.value:
                text = C.wstring_at(address.value, length.value).rstrip("\0").strip()
                if text:
                    result[key] = text
                    break
    return result


def freeze(stage: Path, src: Path, envdir: Path, versions, hashes):
    stage.mkdir()
    launch = stage / "akuma_launcher.py"
    write_text(launch, "from akuma_max.__main__ import main\n\nif __name__ == '__main__':\n    raise SystemExit(main())\n")
    exe = envdir / "Scripts" / "python.exe"
    env = clean_env(stage, envdir)
    cmd = [exe, "-s", "-B", "-m", "PyInstaller", "--onedir", "--windowed", "--noupx",
           "--icon", "NONE", "--log-level", "WARN", "--name", APP, "--paths", src,
           "--distpath", stage / "out", "--workpath", stage / "work", "--specpath", stage]
    for name in sorted(first_party_modules(src)):
        cmd += ["--hidden-import", name]
    for name in SKIP:
        cmd += ["--exclude-module", name]
    run(cmd + [launch], stage, env, 360)
    contracts = audit(stage / "work" / APP / "Analysis-00.toc", stage, src, envdir)
    bundle = stage / "out" / APP
    # Only remove freshly generated private build copies, never the source or System32.
    for name in sorted(contracts):
        copy = child(bundle / "_internal" / name, bundle)
        if copy.is_file():
            copy.unlink()
    if not (bundle / (APP + ".exe")).is_file():
        stop("No Windows executable produced.")
    modules = audit_frozen_modules(bundle / (APP + ".exe"), src)
    ui = notices(bundle, src)
    if (src / "LICENSE").is_file():
        shutil.copyfile(src / "LICENSE", bundle / "LICENSE")
    native = sorted(p.relative_to(bundle).as_posix() for p in files(bundle)
                    if p.suffix.lower() in (".dll", ".pyd", ".exe"))
    write_json(bundle / "THIRD-PARTY-LICENSES" / "Native-file-copyrights.json",
               {name: native_info(bundle / name) for name in native})
    author = None
    metadata_tree = ast.parse((src / "akuma_max" / "__init__.py").read_text(encoding="utf-8-sig"))
    for stmt in metadata_tree.body:
        if (isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__author__" for t in stmt.targets)):
            author = ast.literal_eval(stmt.value)
    if not isinstance(author, str) or not author.strip() or "\n" in author:
        stop("Missing author metadata in the release.")
    write_text(bundle / "START-HERE.txt",
               f"Akuma Max {appversion(src)} | Windows x64\n作者：{author}\n\n"
               "先完整解压整个文件夹，然后双击 AkumaMax.exe。不要单独移动 exe；请保留同级 _internal 文件夹。\n"
               "本包不需要另装 Python。无需管理员权限。首次启动不会自动连接服务器或订阅工坊内容。\n"
               "Extract the whole folder and open AkumaMax.exe. Keep _internal beside it. "
               "No separate Python installation is required.\n"
               "RUNTIME-NOTICES.md and THIRD-PARTY-LICENSES/ cover the bundled runtime. "
               "FILES.sha256 lists checksums, not publisher signatures.\n")
    write_json(bundle / TAG, {
        "application": APP, "version": appversion(src), "author": author, "target": "Windows 10/11 x64",
        "python": platform.python_version(), "tools": versions, **ui,
        "source_tree_sha256": sha256(sumtext(hashes).encode("utf-8")).hexdigest(),
        "native_runtime_files": native, "first_party_frozen_modules": modules, "source_date_epoch": int(EPOCH),
        "bundle_type": "PyInstaller onedir, windowed, no UPX, unsigned",
    })
    write_text(bundle / "FILES.sha256", sumtext(treehash(bundle)))
    return bundle


def smoke(bundle: Path, stage: Path, envdir: Path):
    stage.mkdir()
    profile, report = stage / "synthetic-data", stage / "report.json"
    run([bundle / (APP + ".exe"), "--smoke-test", "--data-dir", profile,
         "--smoke-report", report], stage, clean_env(stage, envdir), 60)
    if not report.is_file():
        stop("The frozen entry point did not write its offscreen smoke report.")
    info = json.loads(report.read_text(encoding="utf-8-sig"))
    pages = info.get("pages")
    version = json.loads((bundle / TAG).read_text(encoding="utf-8"))["version"]
    if not (info.get("ok") is True and info.get("network_requests") == 0 and info.get("version") == version
            and isinstance(pages, list) and all(isinstance(x, str) for x in pages)
            and len(pages) == len(set(pages)) and REQUIRED_PAGES <= set(pages)):
        stop("Frozen smoke did not confirm the release, required pages, and zero startup network requests.")
    return info


def publish(staged: Path, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    planned = sorted(staged.iterdir())
    for f in planned:
        target = child(out / f.name, out)
        if target.exists():
            ok = ((f.is_file() and target.is_file() and digest(f) == digest(target))
                  or (f.is_dir() and target.is_dir() and (target / TAG).is_file()
                      and treehash(target) == treehash(f)))
            if not ok:
                stop(f"Not overwriting existing output: {target}. Use --label <new-name>.")
    for f in planned:
        target = child(out / f.name, out)
        if not target.exists():
            # Both paths are verified children of this project; temp and dist share a volume.
            child(f, staged)
            os.replace(f, target)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source-only", action="store_true", help="Write the source-only ZIP; no freezer needed")
    p.add_argument("--verify-rebuild", action="store_true", help="Rebuild separately and compare every bundled byte")
    p.add_argument("--check-only", action="store_true", help="Verify a staged snapshot and do not publish artifacts")
    p.add_argument("--label", metavar="NAME", help="Write under dist/NAME instead of dist/vVERSION; never overwrite different bytes")
    args = p.parse_args()
    if sys.version_info < (3, 11):
        stop("Python 3.11 or newer required.")
    if args.source_only and args.verify_rebuild:
        p.error("--verify-rebuild applies to the Windows binary build.")
    if args.label and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,48}", args.label):
        p.error("--label must be 1-49 ASCII letters, numbers, underscores or hyphens.")
    build = child(ROOT / "build", ROOT)
    version = appversion(ROOT)
    src_zip = f"{APP}-{version}-source.zip"
    win_zip = f"{APP}-{version}-Windows-x64.zip"
    out = child(ROOT / "dist" / (args.label or f"v{version}"), ROOT)
    build.mkdir(exist_ok=True)
    # Cleanup is confined to the new temp folder, never dist, snapshots from another run, or user data.
    with tempfile.TemporaryDirectory(prefix="win-", dir=build) as d:
        stage = child(Path(d), build)
        if stage.parent != build or not stage.name.startswith("win-"):
            stop("Unexpected scratch location.")
        src, hashes = snapshot(stage)
        if appversion(src) != version:
            stop("Application version changed while selecting the release; rerun.")
        release = stage / "release"
        release.mkdir()
        archive(src, APP + "-source", release / src_zip)
        write_text(release / (src_zip + ".sha256"), sumtext({src_zip: digest(release / src_zip)}))
        if not args.source_only:
            envdir, versions = setup_tools(stage)
            pack = freeze(stage / "first", src, envdir, versions, hashes)
            result = smoke(pack, stage / "check1", envdir)
            print("Frozen smoke OK:", json.dumps(result.get("pages"), ensure_ascii=True))
            if args.verify_rebuild:
                second = freeze(stage / "second", src, envdir, versions, hashes)
                a, b = treehash(pack), treehash(second)
                diff = [p for p in sorted(set(a) | set(b)) if a.get(p) != b.get(p)]
                if diff:
                    stop("Separate builds differed: " + ", ".join(diff[:12]))
                archive(second, APP, stage / "second.zip")
                print("Independent rebuild: identical bytes for every packaged file.")
            archive(pack, APP, release / win_zip)
            if args.verify_rebuild and digest(stage / "second.zip") != digest(release / win_zip):
                stop("Windows ZIP hashes differ between independent builds.")
            # This is the public release manifest consumed by the updater. Only the portable
            # ZIP is attached to Releases; the private source ZIP already has its own digest.
            write_text(release / "SHA256SUMS.txt", sumtext({win_zip: digest(release / win_zip)}))
            child(pack, stage)
            os.replace(pack, child(release / APP, stage))
        if args.check_only:
            print("Snapshot passed; no release files written.")
            return 0
        if hashes != {name: digest(f) for name, f in sources().items()}:
            stop("Working sources changed during the build; rerun on the final source.")
        publish(release, out)
    print("Verified output:", out)
    for f in (src_zip, win_zip):
        if (out / f).is_file():
            print(digest(out / f), f)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, metadata.PackageNotFoundError, subprocess.SubprocessError) as exc:
        print(f"Build stopped: {exc}", file=sys.stderr)
        raise SystemExit(1)
