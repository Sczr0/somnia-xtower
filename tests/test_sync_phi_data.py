import hashlib
import os
import tempfile
import unittest

from types import SimpleNamespace

from sync_phi_data import (
    SYNC_COMMIT_MESSAGE,
    build_redirects_from_manifest,
    compute_asset_hash,
    fetch_offload_redirects,
    prepare_output,
    sync_phi_data,
    update_checksums,
)


VALID_NICKLIST = "Song.Author:\n  - 别名A\n  - 别名B\n".encode("utf-8")
VALID_INFOLIST = b'{"Introduction": {"bpm": "138", "chapter": "--"}}'


class FakeClient:
    def __init__(self, deployment):
        self.deployment = deployment
        self.missing = []
        self.uploaded = []
        self.upserted = None
        self.created = None

    def latest_production_deployment(self):
        return self.deployment

    def get_upload_token(self):
        return "test-jwt"

    def check_missing(self, hashes, jwt):
        self.missing = list(hashes)
        return list(hashes)

    def upload_assets(self, files, jwt):
        self.uploaded.extend(files)

    def upsert_hashes(self, hashes, jwt):
        self.upserted = list(hashes)

    def create_deployment(self, manifest, headers_content, redirects_content, **kwargs):
        self.created = {
            "manifest": manifest,
            "headers": headers_content,
            "redirects": redirects_content,
            "kwargs": kwargs,
        }
        return {"environment": kwargs.get("branch") == "main" and "production" or "preview"}


class ComputeAssetHashTests(unittest.TestCase):
    def test_matches_cloudflare_pages_asset_hash(self):
        self.assertEqual(
            compute_asset_hash("infolist.json", b"{}"),
            "ec47da64e7da6749028b38bc647d8a22",
        )
        self.assertEqual(
            compute_asset_hash("nicklist.yaml", b"a: b"),
            "06f3354ebe9c1e386d45b108a9527428",
        )


class RedirectsTests(unittest.TestCase):
    def test_builds_illustration_redirects_from_manifest(self):
        manifest = {
            "/index.html": "a",
            "/files.json": "b",
            "/checksums.sha256": "c",
            "/illustration/A.png": "d",
            "/illustration/B.png": "e",
            "/chart/A.0/at.json": "f",
        }

        content = build_redirects_from_manifest(manifest)

        self.assertIn("# === Auto-generated illustration redirects (2 png files, 2 groups) ===", content)
        targets = {
            line.split(" ", 2)[1]
            for line in content.splitlines()
            if line.startswith("/ill/")
        }
        self.assertEqual(targets, {"/illustration/A.png", "/illustration/B.png"})

    def test_appends_offload_redirects_block(self):
        content = build_redirects_from_manifest(
            {"/illustration/A.png": "d"},
            ["/chart/A.json https://aurora.xtower.site/chart/A.json 302"],
        )

        self.assertIn("# === Auto-generated illustration redirects", content)
        self.assertIn("# === Auto-generated R2 offload redirects ===", content)
        self.assertIn(
            "/chart/A.json https://aurora.xtower.site/chart/A.json 302",
            content,
        )
        self.assertIn("# === End Auto-generated R2 offload redirects ===", content)

    def test_update_checksums_replaces_and_sorts_entries(self):
        content = "\n".join([
            "aa  files.json",
            "bb  info/infolist.json",
            "cc  music/a.ogg",
        ])

        updated = update_checksums(content, {
            "info/infolist.json": "dd",
            "info/nicklist.yaml": "ee",
        })

        self.assertEqual(
            updated.splitlines(),
            [
                "aa  files.json",
                "dd  info/infolist.json",
                "ee  info/nicklist.yaml",
                "cc  music/a.ogg",
            ],
        )


class FetchOffloadRedirectsTests(unittest.TestCase):
    def test_reads_rules_from_cf_output(self):
        def fake_run(cmd, **kwargs):
            self.assertIn("r2", cmd)
            self.assertIn("_meta/offload-redirects.json", cmd)
            return SimpleNamespace(stdout='["/chart/A.json https://example/A.json 302"]')

        self.assertEqual(
            fetch_offload_redirects(runner=fake_run),
            ["/chart/A.json https://example/A.json 302"],
        )

    def test_rejects_non_string_rules(self):
        def fake_run(cmd, **kwargs):
            return SimpleNamespace(stdout='[{"path": "/chart/A.json"}]')

        with self.assertRaises(ValueError):
            fetch_offload_redirects(runner=fake_run)


class PrepareOutputTests(unittest.TestCase):
    def test_writes_validated_files_to_output_info(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "output")

            def fake_fetch(filename):
                return {"nicklist.yaml": VALID_NICKLIST, "infolist.json": VALID_INFOLIST}[filename]

            prepare_output(output, fetch=fake_fetch)

            with open(os.path.join(output, "info", "nicklist.yaml"), "rb") as f:
                self.assertEqual(f.read(), VALID_NICKLIST)
            with open(os.path.join(output, "info", "infolist.json"), "rb") as f:
                self.assertEqual(f.read(), VALID_INFOLIST)

    def test_invalid_infolist_aborts_before_writing_any_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "output")

            def fake_fetch(filename):
                if filename == "infolist.json":
                    return b"<html>rate limited</html>"
                return VALID_NICKLIST

            with self.assertRaises(ValueError):
                prepare_output(output, fetch=fake_fetch)

            self.assertFalse(os.path.exists(output))

    def test_invalid_nicklist_html_aborts_before_writing_any_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "output")

            def fake_fetch(filename):
                if filename == "nicklist.yaml":
                    return b"<!DOCTYPE html><html></html>"
                return VALID_INFOLIST

            with self.assertRaises(ValueError):
                prepare_output(output, fetch=fake_fetch)

            self.assertFalse(os.path.exists(output))

    def test_malformed_json_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "output")

            def fake_fetch(filename):
                if filename == "infolist.json":
                    return b"{not json"
                return VALID_NICKLIST

            with self.assertRaises(ValueError):
                prepare_output(output, fetch=fake_fetch)

            self.assertFalse(os.path.exists(output))

    def test_empty_nicklist_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "output")

            def fake_fetch(filename):
                if filename == "nicklist.yaml":
                    return b"  \n"
                return VALID_INFOLIST

            with self.assertRaises(ValueError):
                prepare_output(output, fetch=fake_fetch)

            self.assertFalse(os.path.exists(output))


class SyncPhiDataTests(unittest.TestCase):
    def _deployment(self):
        return {
            "environment": "production",
            "url": "https://deployment.somnia-asset.pages.dev",
            "files": {
                "/index.html": "11111111111111111111111111111111",
                "/files.json": "22222222222222222222222222222222",
                "/checksums.sha256": "33333333333333333333333333333333",
                "/info/nicklist.yaml": "44444444444444444444444444444444",
                "/info/infolist.json": "55555555555555555555555555555555",
                "/illustration/A.png": "66666666666666666666666666666666",
            },
        }

    def test_updates_manifest_checksums_and_creates_deployment(self):
        client = FakeClient(self._deployment())

        def fake_fetch(filename):
            return {"nicklist.yaml": VALID_NICKLIST, "infolist.json": VALID_INFOLIST}[filename]

        deployment, changed = sync_phi_data(
            client,
            fetch=fake_fetch,
            fetch_headers=lambda: b"\n/*\n  Cache-Control: no-cache\n",
            checksums_reader=lambda _deployment: "aa  files.json\n",
            offload_rules_reader=lambda: [
                "/chart/A.json https://aurora.xtower.site/chart/A.json 302"
            ],
            commit_hash="abc123",
        )

        self.assertTrue(changed)
        self.assertEqual(deployment["environment"], "production")
        created = client.created
        self.assertIsNotNone(created)
        self.assertEqual(created["kwargs"]["branch"], "main")
        self.assertEqual(created["kwargs"]["commit_hash"], "abc123")
        self.assertEqual(created["headers"], b"\n/*\n  Cache-Control: no-cache\n")
        self.assertIn("# === Auto-generated illustration redirects", created["redirects"])
        self.assertIn("# === Auto-generated R2 offload redirects ===", created["redirects"])
        self.assertIn("/chart/A.json https://aurora.xtower.site/chart/A.json 302", created["redirects"])

        manifest = created["manifest"]
        nick_hash = compute_asset_hash("nicklist.yaml", VALID_NICKLIST)
        info_hash = compute_asset_hash("infolist.json", VALID_INFOLIST)
        self.assertEqual(manifest["/info/nicklist.yaml"], nick_hash)
        self.assertEqual(manifest["/info/infolist.json"], info_hash)

        expected_checksums = update_checksums(
            "aa  files.json\n",
            {
                "info/nicklist.yaml": hashlib.sha256(VALID_NICKLIST).hexdigest(),
                "info/infolist.json": hashlib.sha256(VALID_INFOLIST).hexdigest(),
            },
        )
        self.assertEqual(
            manifest["/checksums.sha256"],
            compute_asset_hash("checksums.sha256", expected_checksums.encode("utf-8")),
        )
        uploaded_keys = {asset_hash for asset_hash, _, _ in client.uploaded}
        self.assertIn(nick_hash, uploaded_keys)
        self.assertIn(info_hash, uploaded_keys)
        self.assertIn(manifest["/checksums.sha256"], uploaded_keys)
        self.assertEqual(set(client.upserted), uploaded_keys)

    def test_skips_deployment_when_files_unchanged(self):
        downloaded = {
            "nicklist.yaml": VALID_NICKLIST,
            "infolist.json": VALID_INFOLIST,
        }
        checksums = update_checksums(
            "aa  files.json\n",
            {
                "info/nicklist.yaml": hashlib.sha256(VALID_NICKLIST).hexdigest(),
                "info/infolist.json": hashlib.sha256(VALID_INFOLIST).hexdigest(),
            },
        )
        deployment = self._deployment()
        deployment["deployment_trigger"] = {"metadata": {"commit_message": SYNC_COMMIT_MESSAGE}}
        deployment["files"]["/info/nicklist.yaml"] = compute_asset_hash(
            "nicklist.yaml", VALID_NICKLIST
        )
        deployment["files"]["/info/infolist.json"] = compute_asset_hash(
            "infolist.json", VALID_INFOLIST
        )
        deployment["files"]["/checksums.sha256"] = compute_asset_hash(
            "checksums.sha256", checksums.encode("utf-8")
        )
        client = FakeClient(deployment)

        _, changed = sync_phi_data(
            client,
            fetch=lambda filename: downloaded[filename],
            fetch_headers=lambda: b"headers",
            checksums_reader=lambda _deployment: "aa  files.json\n",
            offload_rules_reader=lambda: [],
        )

        self.assertFalse(changed)
        self.assertIsNone(client.created)

    def test_deploys_when_unchanged_but_previous_sync_version(self):
        downloaded = {
            "nicklist.yaml": VALID_NICKLIST,
            "infolist.json": VALID_INFOLIST,
        }
        checksums = update_checksums(
            "aa  files.json\n",
            {
                "info/nicklist.yaml": hashlib.sha256(VALID_NICKLIST).hexdigest(),
                "info/infolist.json": hashlib.sha256(VALID_INFOLIST).hexdigest(),
            },
        )
        deployment = self._deployment()
        deployment["deployment_trigger"] = {"metadata": {"commit_message": "旧同步版本"}}
        deployment["files"]["/info/nicklist.yaml"] = compute_asset_hash(
            "nicklist.yaml", VALID_NICKLIST
        )
        deployment["files"]["/info/infolist.json"] = compute_asset_hash(
            "infolist.json", VALID_INFOLIST
        )
        deployment["files"]["/checksums.sha256"] = compute_asset_hash(
            "checksums.sha256", checksums.encode("utf-8")
        )
        client = FakeClient(deployment)

        _, changed = sync_phi_data(
            client,
            fetch=lambda filename: downloaded[filename],
            fetch_headers=lambda: b"headers",
            checksums_reader=lambda _deployment: "aa  files.json\n",
            offload_rules_reader=lambda: [
                "/chart/A.json https://aurora.xtower.site/chart/A.json 302"
            ],
        )

        self.assertTrue(changed)
        self.assertIsNotNone(client.created)
        self.assertIn("/chart/A.json https://aurora.xtower.site/chart/A.json 302", client.created["redirects"])


if __name__ == "__main__":
    unittest.main()
