"""Run from source, or forward main() from the native Windows launcher."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from . import PUBLIC_VERSION, __version__


def smoke(data_root):
    """Build the actual view tree; never open browser windows or send network requests."""
    import tkinter as tk
    from unittest.mock import patch
    from . import assets, mods, servers, workshop, translation, updates
    from .ui import PAGES, Workspace
    bindings = {
        servers: ("normalize_address","query_server","filter_servers","parse_addresses","discover_servers","discover_server_rows","community_servers","normalize_public_ipv4","rpg_evidence"),
        workshop: ("get_item","get_collection","browse_url","search_items","steam_client_url","chinese_item_url"),
        translation: ("annotate_terms","provider_host","public_item_texts","translate_public_item"),
        updates: ("check_update","probe_nodes","download_update"),
        mods: ("list_mods","set_mod_enabled","restore_mod_backup"),
        assets: ("list_assets","preview_asset","preview_source","plan_replacement","apply_replacement","restore_backup"),
    }
    for module, names in bindings.items():
        for name in names:
            if not callable(getattr(module, name, None)):
                raise RuntimeError(f"Missing service: {module.__name__}.{name}")
    root = tk.Tk()
    root.withdraw()
    app = None
    try:
        from unittest.mock import Mock
        unexpected = Mock(side_effect=AssertionError("Unexpected network call in offline smoke test"))
        with patch("socket.getaddrinfo", unexpected), patch("socket.socket", unexpected), patch("webbrowser.open", unexpected):
            app = Workspace(root, data_root)
            for key, *_ in PAGES:
                app.show(key)
                root.update_idletasks()
                if app.current != key or app.views[key].frame.winfo_manager() != "pack":
                    raise RuntimeError(f"View failed: {key}")
            if len(workshop.STEAM_TAG_GROUPS) != 6 or len(workshop.STEAM_TAGS) != 50:
                raise RuntimeError("Unexpected Workshop facet inventory")
            if app.work.records() or unexpected.call_count:
                raise RuntimeError("Unexpected operation during startup")
            return {"ok": True, "version": __version__, "pages": [p[0] for p in PAGES], "network_requests": unexpected.call_count, "public_download_version": PUBLIC_VERSION, "steam_tag_groups": len(workshop.STEAM_TAG_GROUPS), "steam_tags": len(workshop.STEAM_TAGS)}
    finally:
        if app is not None:
            app.close()
        else:
            root.destroy()


def main(argv=None):
    p = argparse.ArgumentParser(prog="AkumaMax", description="Akuma Max · 求生之路 2 本地工具箱")
    p.add_argument("--version", action="version", version=f"Akuma Max {__version__}")
    p.add_argument("--data-dir", type=Path, help="替换默认的便携数据目录")
    p.add_argument("--smoke-test", action="store_true", help="离线、隐藏窗口验证真实界面与模块")
    p.add_argument("--smoke-report", type=Path, help="将离线自检结果写为 UTF-8 JSON（须配合 --smoke-test）")
    args = p.parse_args(argv)
    if args.smoke_report and not args.smoke_test:
        p.error("--smoke-report requires --smoke-test")
    if args.smoke_test:
        try:
            if args.data_dir:
                result = smoke(args.data_dir)
            else:
                with tempfile.TemporaryDirectory(prefix="akuma-smoke-") as tmp:
                    result = smoke(Path(tmp))
        except Exception as exc:
            result = {"ok": False, "version":__version__, "error":f"{type(exc).__name__}: {exc}"}
        encoded = json.dumps(result, ensure_ascii=False, indent=2)
        if args.smoke_report:
            args.smoke_report.parent.mkdir(parents=True, exist_ok=True)
            args.smoke_report.write_text(encoded+"\n", encoding="utf-8")
        if sys.stdout is not None:
            print(encoded)
        return 0 if result["ok"] else 1
    import tkinter as tk
    from .ui import Workspace
    from .state import data_dir
    root = tk.Tk()
    app = Workspace(root, args.data_dir or data_dir())
    app.arm_first_run_notice()
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
