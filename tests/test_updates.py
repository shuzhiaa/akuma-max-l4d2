"""Hermetic release fixtures. Never contact GitHub or execute an archive."""
from dataclasses import replace
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import ssl
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

from akuma_max import updates as u


def zip_bytes():
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w") as f:
        f.writestr("AkumaMax/readme.txt", "Synthetic archive for integrity tests.")
    return bio.getvalue()


TAG = "v1.2.10"
NAME = "AkumaMax-1.2.10-Windows-x64.zip"
DATA = zip_bytes()
HASH = sha256(DATA).hexdigest()
WEB = u._asset_url(TAG, NAME)
API = u._API + "/assets/10"
CDN = "https://release-assets.githubusercontent.com/github-production-release-asset/42/example?sig=test-only"
SUMS = u._asset_url(TAG, "SHA256SUMS.txt")
BASE = {"draft": False, "prerelease": False, "tag_name": TAG, "html_url": u._release_page(TAG), "assets": []}


def asset(name=NAME, size=len(DATA), digest="sha256:" + HASH, ident=10):
    return {"id": ident, "url": f"{u._API}/assets/{ident}", "name": name, "size": size,
            "state": "uploaded", "digest": digest, "browser_download_url": u._asset_url(TAG, name)}


def release(*files):
    return {**BASE, "assets": list(files)}


class Response:
    def __init__(self, body=b"", status=200, mime="application/octet-stream", headers=None):
        self.body = io.BytesIO(body)
        self.status = status
        self.headers = {"Content-Type": mime, **(headers or {})}
        self.closed = False

    def read(self, n):
        return self.body.read(n)

    def read1(self, n):
        return self.read(n)

    def getheaders(self):
        return list(self.headers.items())

    def getheader(self, key):
        return self.headers.get(key)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True


def J(data, status=200):
    return Response(json.dumps(data).encode(), status, "application/json")


class Net:
    def __init__(self, routes):
        self.routes = {k: list(v) if isinstance(v, list) else [v] for k, v in routes.items()}
        self.calls = []
        self.tls = []

    def __call__(self, host, timeout, context):
        net = self
        self.tls.append((host, timeout, context.verify_mode, context.check_hostname))
        class Connection:
            def request(self, method, path, headers):
                self.url = "https://" + host + path
                net.calls.append((self.url, method, headers.copy()))

            def getresponse(self):
                resp = net.routes[self.url].pop(0)
                if isinstance(resp, BaseException):
                    raise resp
                return resp

            def close(self):
                pass
        return Connection()


class Updates(unittest.TestCase):
    def setUp(self):
        self.pause = patch.object(u, "_pause_until", 0.)
        self.pause.start()
        self.addCleanup(self.pause.stop)

    def network(self, routes):
        net = Net(routes)
        p = patch.object(u.http.client, "HTTPSConnection", net)
        p.start()
        self.addCleanup(p.stop)
        return net

    def error(self, code, fn, *args):
        with self.assertRaises(u.UpdateError) as cm:
            fn(*args)
        self.assertEqual(cm.exception.code, code, str(cm.exception))
        return str(cm.exception)

    def current(self):
        return u.CheckResult("newer", TAG, u._release_page(TAG),
                             u.Asset(NAME, len(DATA), WEB, HASH, "GitHub API", API), "", 1)

    def test_semver_precedence_and_numeric_ids(self):
        seq = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta",
               "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-rc.1", "v1.0.0", "1.0.10", "1.1.0", "2.0.0"]
        self.assertTrue(all(u.compare_versions(a, b) < 0 for a, b in zip(seq, seq[1:])))
        self.assertEqual(u.compare_versions("1.0.0+build.01", "v1.0.0+2"), 0)
        for invalid in ("01.0.0", "1.0", "1.0.1-a.01", "v1.0.1\n", "../1.0.0", "1.0.0+xyz/a", "１.0.0", None):
            with self.subTest(invalid=invalid):
                self.error("version", u.compare_versions, invalid, "0.2.0")

    def test_status_and_exact_portable(self):
        net = self.network({u._LATEST: [J(release(asset("source.zip"), asset(), asset("x86.zip"))) for _ in range(3)]})
        new, same, ahead = [u.check_update(v) for v in ("1.2.2", "1.2.10", "1.2.11")]
        self.assertEqual([new.state, same.state, ahead.state], ["newer", "current", "ahead"])
        self.assertEqual((new.tag, new.release_url, new.asset.name, new.asset.sha256), (TAG, BASE["html_url"], NAME, HASH))
        self.assertIsNone(ahead.asset)
        self.assertTrue(all(verify == ssl.CERT_REQUIRED and check for _, _, verify, check in net.tls))
        self.assertTrue(all("Authorization" not in hdr and "Cookie" not in hdr for _, _, hdr in net.calls))

    def test_no_release_only_after_repo_release_list_success(self):
        net = self.network({u._LATEST: [J({}, 404), J({}, 404)], u._LIST: [J([]), J({}, 404)]})
        result = u.check_update("0.2.0")
        self.assertEqual((result.state, result.tag, result.asset, result.release_url), ("no_release", "", None, u.RELEASES_URL))
        self.error("not_found", u.check_update, "0.2.0")
        self.assertEqual(len(net.calls), 4)

    def test_no_stable_release_but_list_exists(self):
        self.network({u._LATEST: J({}, 404), u._LIST: J([{"prerelease": True}])})
        self.assertIn("latest", u.check_update("0.2.0").detail)

    def test_skip_prerelease_draft_nonsemver_and_foreign_release_page(self):
        bad = [dict(BASE, draft=True), dict(BASE, prerelease=True),
               dict(BASE, tag_name="v2.0.0-rc.1"), dict(BASE, tag_name="nightly"),
               dict(BASE, html_url="https://github.com/different/project/releases/tag/v1.2.10")]
        self.network({u._LATEST: [J(row) for row in bad]})
        for code in ("metadata", "metadata", "metadata", "version", "location"):
            self.error(code, u.check_update, "0.2.0")

    def test_wrong_assets_never_downloaded(self):
        mutations = [
            [asset("archive.zip")], [asset("AkumaMax-1.2.9-Windows-x64.zip")],
            [asset(), asset()], [dict(asset(), state="new")], [asset(size=u.MAX_ZIP + 1)],
            [asset(size=True)], [asset(id) for id in ("../" + NAME, NAME + ".exe")],
            [dict(asset(), browser_download_url=WEB.replace("shuzhiaa", "somebody"))],
            [dict(asset(), browser_download_url=WEB + "?redirect=https://elsewhere")],
            [dict(asset(), url="https://api.github.com/repos/somebody/other/releases/assets/10")],
            [asset(digest="md5:" + "0"*32)], [asset(digest=None)],
        ]
        self.network({u._LATEST: [J(release(*items)) for items in mutations]})
        for i in range(len(mutations)):
            with self.subTest(mutation=i):
                self.assertIsNone(u.check_update("0.1.1").asset)

    def test_checksum_fallback_matches_exact_filename_and_manifest_digest(self):
        data = (HASH.upper() + " *" + NAME + "\n" + "a"*64 + "  AkumaMax/AkumaMax.exe\n").encode()
        manifest = asset("SHA256SUMS.txt", len(data), "sha256:" + sha256(data).hexdigest(), 11)
        self.network({u._LATEST: J(release(asset(digest=None), manifest)), SUMS: Response(data)})
        result = u.check_update("0.1.1")
        self.assertEqual((result.asset.sha256, result.asset.digest_source), (HASH, "SHA256SUMS.txt"))

    def test_manifest_conflict_path_short_and_bad_own_hash(self):
        invalid = [(HASH + "  sub/" + NAME + "\n").encode(), (HASH + "  ../" + NAME).encode(),
                   ((HASH + " *" + NAME + "\n")*2).encode(), ("a"*63 + "  " + NAME).encode(), b"\xff"]
        for body in invalid:
            with self.subTest(body=body[:16]):
                self.error("digest", u._manifest_digest, body, NAME)
        body = (HASH + "  " + NAME + "\n").encode()
        self.network({u._LATEST: J(release(asset(digest=None), asset("SHA256SUMS.txt", len(body), "sha256:"+"0"*64, 11))),
                      SUMS: Response(body)})
        self.assertIsNone(u.check_update("0.2.0").asset)

    def test_rate_limit_honors_cooldown_and_distinguishes_forbidden(self):
        net = self.network({u._LATEST: [Response(status=403), Response(status=403, headers={
            "X-RateLimit-Remaining":"0", "Retry-After":"90"})]})
        self.error("forbidden", u.check_update, "0.2.0")
        self.assertIn("90", self.error("rate_limit", u.check_update, "0.2.0"))
        self.error("rate_limit", u.check_update, "0.2.0")
        self.assertEqual(len(net.calls), 2)
        self.assertEqual(u._http_error(429, {}, "github.com").code, "rate_limit")

    def test_metadata_rejects_false_html_redirect_or_bogus_length(self):
        self.network({u._LATEST: [Response(b"{}", mime="text/html"),
                                  Response(status=302, headers={"Location":CDN}),
                                  Response(b"{}", mime="application/json", headers={"Content-Length":"-1"}),
                                  Response(b"{}", mime="application/json", headers={"Content-Length":str(u._META_LIMIT+1)}),
                                  Response(b"["*1200, mime="application/json")]})
        for code in ("content", "location", "size", "size", "metadata"):
            self.error(code, u.check_update, "1.0.0")

    def test_probe_page_api_and_download_do_not_conflate(self):
        net = self.network({u.RELEASES_URL: Response(mime="text/html"), u._LATEST: J(release(asset())),
                            WEB: Response(status=302, headers={"Location":CDN}),
                            CDN: Response(b"P",206, headers={"Content-Range":f"bytes 0-0/{len(DATA)}", "Content-Length":"1"})})
        nodes = u.probe_nodes()
        self.assertEqual([n.ok for n in nodes], [True, True, True])
        self.assertIn("首字节", nodes[2].detail)
        self.assertEqual(net.calls[0][1], "HEAD")
        self.assertEqual(net.calls[-1][2]["Range"], "bytes=0-0")
        self.assertNotIn("Authorization", net.calls[-1][2])
        self.assertNotIn("X-GitHub-Api-Version", net.calls[-1][2])

    def test_probe_full_response_only_consumes_one_byte(self):
        resp = Response(DATA, headers={"Content-Length":str(len(DATA))})
        self.network({u.RELEASES_URL: Response(status=404), u._LATEST: J(release(asset())), WEB:resp})
        nodes = u.probe_nodes()
        self.assertEqual([n.ok for n in nodes], [False, True, True])
        self.assertEqual(resp.body.tell(), 1)

    def test_probe_no_asset_is_untested_not_failure_or_success(self):
        self.network({u.RELEASES_URL: Response(mime="text/html"), u._LATEST: J({},404), u._LIST:J([])})
        n = u.probe_nodes()[2]
        self.assertFalse(n.ok)
        self.assertIsNone(n.latency_ms)
        self.assertIn("未测试", n.detail)

    def test_sample_rejects_html_wrong_range_and_empty_bytes(self):
        variants = [Response(b"P",206,headers={"Content-Range":"bytes 0-3/20"}),
                    Response(b"P", mime="text/html"), Response(b""), Response(b"<")]
        self.network({u.RELEASES_URL:[Response(mime="text/html") for _ in variants],
                      u._LATEST:[J(release(asset())) for _ in variants], WEB:variants})
        for _ in variants:
            self.assertFalse(u.probe_nodes()[2].ok)

    def test_redirect_host_scheme_credentials_port_traversal(self):
        bad = ["http://release-assets.githubusercontent.com/a", "https://release-assets.githubusercontent.com.evil/a",
               "https://release-assets.githubusercontent.com@elsewhere.example/a",
               "https://x@release-assets.githubusercontent.com/a", "https://release-assets.githubusercontent.com:443/a",
               "https://raw.githubusercontent.com/any/file", WEB, "file:///tmp/file",
               CDN.replace("/42/", "/%2E%2E/"), CDN + "#fragment", CDN + "\r\n", "//release-assets.githubusercontent.com/a"]
        for url in bad:
            with self.subTest(url=url):
                self.error("location", u._redirect, url, "zip")
        self.assertEqual(u._redirect(CDN, "zip"), CDN)
        self.error("location", u._initial, CDN, "zip")
        self.error("location", u._initial, "https://api.github.com/rate_limit", "json")

    def test_redirect_loop_is_bounded_and_url_is_redacted(self):
        net = self.network({WEB: Response(status=302,headers={"Location":CDN}),
                            CDN:[Response(status=302,headers={"Location":CDN}) for _ in range(3)]})
        with tempfile.TemporaryDirectory() as d:
            msg = self.error("location", u.download_update, self.current(), d)
            self.assertNotIn("sig=", msg)
            self.assertFalse(list(Path(d).iterdir()))
        self.assertEqual(len(net.calls), 4)

    def test_verified_download_real_zip_no_exec_and_no_overwrite(self):
        updates = []
        net = self.network({WEB:Response(status=302,headers={"Location":CDN}), CDN: Response(DATA)})
        with tempfile.TemporaryDirectory() as d:
            result = u.download_update(self.current(), d, progress=lambda a,b: updates.append((a,b)))
            self.assertEqual(result, Path(d).resolve() / NAME)
            self.assertEqual(result.read_bytes(), DATA)
            self.assertEqual(updates[-1], (len(DATA),len(DATA)))
            self.assertEqual(list(Path(d).iterdir()), [result])
            self.error("exists", u.download_update, self.current(), d)
        self.assertEqual(len(net.calls), 2)

    def test_official_asset_api_fallback_only_after_transport_failure(self):
        net = self.network({WEB:Response(status=503), API:Response(status=302,headers={"Location":CDN}), CDN:Response(DATA)})
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(u.download_update(self.current(), d).read_bytes(), DATA)
        self.assertEqual([c[0] for c in net.calls], [WEB, API, CDN])
        self.assertEqual(net.calls[1][2]["Accept"], "application/octet-stream")

    def test_never_fallback_after_false_content_hash_tls_or_disallowed_redirect(self):
        net = self.network({WEB:[Response(b"X"*len(DATA)), ssl.SSLError("bad cert"),
                                 Response(status=302,headers={"Location":"https://evil.test/?token=SECRET"}),
                                 Response(DATA, mime="text/html"), Response(status=429)]})
        with tempfile.TemporaryDirectory() as d:
            for code in ("digest", "tls", "location", "content", "rate_limit"):
                msg = self.error(code, u.download_update, self.current(), d)
                self.assertNotIn("SECRET", msg)
                self.assertFalse(list(Path(d).iterdir()))
        self.assertTrue(all(c[0] == WEB for c in net.calls))

    def test_oversize_truncated_and_non_zip_leave_no_file(self):
        net = self.network({WEB:[Response(DATA+b"X"), Response(DATA[:-2]), Response(b"X"*len(DATA))],
                            API: Response(DATA[:2])})
        with tempfile.TemporaryDirectory() as d:
            for code in ("size", "truncated"):
                self.error(code, u.download_update, self.current(), d)
                self.assertFalse(list(Path(d).iterdir()))
            bad = replace(self.current(), asset=replace(self.current().asset, sha256=sha256(b"X"*len(DATA)).hexdigest()))
            self.error("content", u.download_update, bad, d)
            self.assertFalse(list(Path(d).iterdir()))
        self.assertEqual(len(net.calls), 4)

    def test_racing_destination_is_not_replaced(self):
        self.network({WEB:Response(DATA)})
        with tempfile.TemporaryDirectory() as d:
            target = Path(d)/NAME
            def race(_, __):
                target.write_bytes(b"keep me")
            self.error("exists", u.download_update, self.current(), d, None, race)
            self.assertEqual(target.read_bytes(), b"keep me")
            self.assertEqual(set(Path(d).iterdir()), {target})

    def test_forged_name_url_hostname_hash_size_or_version_rejected(self):
        net = self.network({})
        r = self.current()
        with tempfile.TemporaryDirectory() as d:
            for changes in ({"name":"../" + NAME}, {"url":"https://evil.invalid/a"},
                            {"api_url":u._API + "/assets/10?token=x"}, {"size":0}, {"size":True},
                            {"sha256":"0"*63},{"digest_source":"user"}):
                self.error("asset", u.download_update, replace(r,asset=replace(r.asset,**changes)), d)
            self.error("asset", u.download_update, replace(r,state="ahead"), d)
            self.error("asset", u.download_update, replace(r,release_url=CDN), d)
            self.assertFalse(list(Path(d).iterdir()))
        self.assertFalse(net.calls)

    def test_empty_relative_or_unc_destination_rejected_before_io(self):
        net = self.network({})
        for path in ("", ".", "../elsewhere", r"\\example.invalid\share\file"):
            self.error("directory", u.download_update, self.current(), path)
        self.assertFalse(net.calls)

    def test_cancel_before_and_during_transfer(self):
        stopped = threading.Event()
        stopped.set()
        net = self.network({WEB:Response(DATA)})
        self.error("cancelled", u.check_update, "0.2.0", stopped)
        with tempfile.TemporaryDirectory() as d:
            self.error("cancelled", u.download_update, self.current(), d, stopped)
            self.assertFalse(net.calls)
            stopped.clear()
            self.error("cancelled", u.download_update, self.current(), d, stopped, lambda *_:stopped.set())
            self.assertFalse(list(Path(d).iterdir()))

    def test_cancel_stalled_worker_no_late_disk_write(self):
        entered, resume, closed = threading.Event(), threading.Event(), threading.Event()
        class Slow(Response):
            def read1(self, size):
                entered.set()
                resume.wait(3)
                return super().read1(size)
            def __exit__(self,*args):
                super().__exit__(*args)
                closed.set()
        self.network({WEB:Slow(DATA)})
        stopped, answers = threading.Event(), []
        with tempfile.TemporaryDirectory() as d:
            def run():
                try:
                    u.download_update(self.current(), d, stopped)
                except u.UpdateError as exc:
                    answers.append(exc.code)
            t = threading.Thread(target=run)
            t.start()
            try:
                self.assertTrue(entered.wait(2))
                stopped.set()
                t.join(1)
                self.assertFalse(t.is_alive())
                self.assertEqual(answers, ["cancelled"])
                self.assertFalse(list(Path(d).iterdir()))
            finally:
                resume.set()
                t.join(2)
            self.assertTrue(closed.wait(2))
            self.assertFalse(list(Path(d).iterdir()))


    def test_reject_mapped_drive_before_touching_any_folder(self):
        net = self.network({})
        with tempfile.TemporaryDirectory() as d:
            with patch.object(u, "_local_volume", return_value=False) as mapped:
                with patch.object(Path, "lstat", side_effect=AssertionError("must not stat network drive")):
                    self.error("directory", u.download_update, self.current(), d)
                mapped.assert_called_once()
        self.assertFalse(net.calls)

    def test_ancestor_reparse_rejected_before_looking_at_child(self):
        from types import SimpleNamespace
        import stat
        with tempfile.TemporaryDirectory() as d:
            base, child = Path(d), Path(d)/"hypothetical"
            touched, real_lstat = [], Path.lstat
            def synthetic(path):
                touched.append(path)
                if path == base:
                    return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
                if path == child:
                    self.fail("must not stat a junction child")
                return real_lstat(path)
            with patch.object(Path, "lstat", synthetic):
                self.error("directory", u._directory, child)
            self.assertNotIn(child,touched)

    def test_actual_saved_bytes_rehashed_if_modified_after_transport(self):
        self.network({WEB:Response(DATA)})
        real = u._saved_digest
        def tamper(path, identity, asset, budget):
            # Same inode and size, still a ZIP syntactically, different contents.
            raw = bytearray(path.read_bytes())
            raw[40] ^= 1
            with path.open("r+b") as f:
                f.write(raw)
            return real(path,identity,asset,budget)
        with tempfile.TemporaryDirectory() as d, patch.object(u, "_saved_digest", tamper):
            self.error("digest", u.download_update, self.current(), d)
            self.assertFalse(list(Path(d).iterdir()))

    def test_replaced_staged_object_never_published_or_unlinked(self):
        self.network({WEB:Response(DATA)})
        real = u._saved_digest
        def swap(path, identity, asset, budget):
            replacement = path.parent/"replacement.tmp"
            replacement.write_bytes(b"belonging to someone else")
            os.replace(replacement,path)
            return real(path,identity,asset,budget)
        with tempfile.TemporaryDirectory() as d, patch.object(u, "_saved_digest", swap):
            self.error("changed", u.download_update, self.current(), d)
            left = list(Path(d).iterdir())
            self.assertEqual(len(left), 1)
            self.assertEqual(left[0].suffix, ".part")
            self.assertEqual(left[0].read_bytes(), b"belonging to someone else")

    def test_secondary_rate_limit_403_without_quota_headers(self):
        message = {"message":"You have exceeded a secondary rate limit. secret-body-never-echoed"}
        net = self.network({u._LATEST: J(message,403)})
        err = self.error("rate_limit", u.check_update, "0.2.0")
        self.assertNotIn("secret-body", err)
        self.error("rate_limit", u.check_update, "0.2.0")
        self.assertEqual(len(net.calls), 1)


if __name__ == "__main__":
    unittest.main()
