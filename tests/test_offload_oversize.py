import os
import tempfile
import unittest

from offload_oversize import (
    build_redirect_rule,
    find_oversize_files,
    offload_oversize_assets,
    remove_offload_redirects,
    write_redirects,
)


class OffloadOversizeTests(unittest.TestCase):
    def test_find_oversize_files_filters_and_sorts(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "chart"))
            small = os.path.join(tmp, "chart", "small.json")
            big = os.path.join(tmp, "chart", "big.json")
            with open(small, "wb") as f:
                f.write(b"x" * 5)
            with open(big, "wb") as f:
                f.write(b"x" * 200)

            files = find_oversize_files(tmp, max_size=10)

            self.assertEqual(files, ["chart/big.json"])

    def test_build_redirect_rule_percent_encodes_unicode(self):
        rule = build_redirect_rule(
            "chart/NeverSayGoodbye.黒魔.0/AT.json",
            public_base="https://aurora.xtower.site/",
        )

        self.assertEqual(
            rule,
            "/chart/NeverSayGoodbye.黒魔.0/AT.json "
            "https://aurora.xtower.site/chart/NeverSayGoodbye."
            "%E9%BB%92%E9%AD%94.0/AT.json 302",
        )

    def test_offload_uploads_removes_and_appends_redirect(self):
        uploads = []
        manifest_content = []

        def fake_upload(web_path, full_path, bucket):
            if web_path == "_meta/offload-redirects.json":
                with open(full_path, encoding="utf-8") as f:
                    manifest_content.append(f.read())
                return
            uploads.append((web_path, bucket, os.path.getsize(full_path)))

        with tempfile.TemporaryDirectory() as tmp:
            chart_dir = os.path.join(tmp, "chart", "Song.Author.0")
            os.makedirs(chart_dir)
            big = os.path.join(chart_dir, "AT.json")
            small = os.path.join(chart_dir, "IN.json")
            with open(big, "wb") as f:
                f.write(b"x" * 200)
            with open(small, "wb") as f:
                f.write(b"x" * 5)
            with open(os.path.join(tmp, "_redirects"), "w", encoding="utf-8") as f:
                f.write("/manual/path /target 200")

            rules = offload_oversize_assets(
                output_dir=tmp,
                bucket="somnia-oversize",
                public_base="https://aurora.xtower.site",
                max_size=100,
                upload=fake_upload,
            )

            self.assertEqual(
                uploads,
                [("chart/Song.Author.0/AT.json", "somnia-oversize", 200)],
            )
            self.assertFalse(os.path.exists(big))
            self.assertTrue(os.path.exists(small))
            self.assertEqual(
                rules,
                [
                    "/chart/Song.Author.0/AT.json "
                    "https://aurora.xtower.site/chart/Song.Author.0/AT.json 302"
                ],
            )
            with open(os.path.join(tmp, "_redirects"), encoding="utf-8") as f:
                content = f.read()
            self.assertIn("/manual/path /target 200", content)
            self.assertIn("Auto-generated R2 offload redirects", content)
            self.assertIn("https://aurora.xtower.site/", content)
            self.assertEqual(len(manifest_content), 1)
            self.assertIn("/chart/Song.Author.0/AT.json", manifest_content[0])

    def test_repeated_offload_does_not_duplicate_and_stale_rules_are_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            chart_dir = os.path.join(tmp, "chart")
            os.makedirs(chart_dir)
            big = os.path.join(chart_dir, "AT.json")
            with open(big, "wb") as f:
                f.write(b"x" * 200)

            def fake_upload(web_path, full_path, bucket):
                pass

            for _ in range(2):
                with open(big, "wb") as f:
                    f.write(b"x" * 200)
                offload_oversize_assets(
                    output_dir=tmp,
                    public_base="https://aurora.xtower.site",
                    max_size=100,
                    upload=fake_upload,
                )

            with open(os.path.join(tmp, "_redirects"), encoding="utf-8") as f:
                content = f.read()
            rule_lines = [
                line for line in content.splitlines()
                if line.startswith("/chart/AT.json ")
            ]
            self.assertEqual(len(rule_lines), 1)

            uploaded_manifests = []

            def recording_upload(web_path, full_path, bucket):
                if web_path == "_meta/offload-redirects.json":
                    with open(full_path, encoding="utf-8") as f:
                        uploaded_manifests.append(f.read())

            offload_oversize_assets(
                output_dir=tmp,
                public_base="https://aurora.xtower.site",
                max_size=100,
                upload=recording_upload,
            )
            self.assertFalse(os.path.exists(os.path.join(tmp, "_redirects")))
            self.assertEqual(uploaded_manifests, ["[]"])

    def test_upload_failure_keeps_local_file_and_redirects_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            big = os.path.join(tmp, "AT.json")
            with open(big, "wb") as f:
                f.write(b"x" * 200)
            with open(os.path.join(tmp, "_redirects"), "w", encoding="utf-8") as f:
                f.write("/manual/path /target 200")

            def failing_upload(web_path, full_path, bucket):
                raise RuntimeError("upload failed")

            with self.assertRaises(RuntimeError):
                offload_oversize_assets(
                    output_dir=tmp,
                    public_base="https://aurora.xtower.site",
                    max_size=100,
                    upload=failing_upload,
                )

            self.assertTrue(os.path.exists(big))
            with open(os.path.join(tmp, "_redirects"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "/manual/path /target 200")

    def test_remove_offload_redirects_only_removes_generated_block(self):
        content = "\n".join([
            "/info/infolist.json https://aurora.xtower.site/phi-data/infolist.json 302",
            "/manual/path /target 200",
            "# === Auto-generated R2 offload redirects ===",
            "/chart/a.json https://aurora.xtower.site/chart/a.json 302",
            "# === End Auto-generated R2 offload redirects ===",
            "/chart/b.json /chart/b.json 200",
        ])

        cleaned = remove_offload_redirects(content, "https://aurora.xtower.site")

        self.assertIn("/info/infolist.json https://aurora.xtower.site/phi-data/infolist.json 302", cleaned)
        self.assertIn("/manual/path /target 200", cleaned)
        self.assertIn("/chart/b.json /chart/b.json 200", cleaned)
        self.assertNotIn("/chart/a.json", cleaned)
        self.assertNotIn("Auto-generated R2 offload redirects", cleaned)
        self.assertNotIn("End Auto-generated R2 offload redirects", cleaned)

    def test_write_redirects_creates_file_when_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_redirects(
                tmp,
                ["/chart/a.json https://aurora.xtower.site/chart/a.json 302"],
                "https://aurora.xtower.site",
            )
            with open(os.path.join(tmp, "_redirects"), encoding="utf-8") as f:
                content = f.read()
            self.assertIn("Auto-generated R2 offload redirects", content)
            self.assertIn("End Auto-generated R2 offload redirects", content)
            self.assertIn("https://aurora.xtower.site/chart/a.json", content)


if __name__ == "__main__":
    unittest.main()
