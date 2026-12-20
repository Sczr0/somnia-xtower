import unittest

from sync_phi_data import sync_phi_data


VALID_NICKLIST = "Song.Author:\n  - 别名A\n  - 别名B\n".encode("utf-8")
VALID_INFOLIST = b'{"Introduction": {"bpm": "138", "chapter": "--"}}'


class SyncPhiDataTests(unittest.TestCase):
    def test_sync_validates_then_uploads_all_sources(self):
        uploads = []

        def fake_fetch(filename):
            return {"nicklist.yaml": VALID_NICKLIST, "infolist.json": VALID_INFOLIST}[filename]

        def fake_upload(key, file_path, content_type, bucket):
            with open(file_path, "rb") as f:
                data = f.read()
            uploads.append((key, data, content_type, bucket))

        urls = sync_phi_data(
            fetch=fake_fetch,
            upload=fake_upload,
            bucket="somnia-oversize",
            public_base="https://aurora.xtower.site/",
        )

        self.assertEqual(
            uploads,
            [
                (
                    "phi-data/nicklist.yaml",
                    VALID_NICKLIST,
                    "text/yaml; charset=utf-8",
                    "somnia-oversize",
                ),
                (
                    "phi-data/infolist.json",
                    VALID_INFOLIST,
                    "application/json",
                    "somnia-oversize",
                ),
            ],
        )
        self.assertEqual(
            urls,
            [
                "https://aurora.xtower.site/phi-data/nicklist.yaml",
                "https://aurora.xtower.site/phi-data/infolist.json",
            ],
        )

    def test_invalid_infolist_aborts_before_any_upload(self):
        uploads = []

        def fake_fetch(filename):
            if filename == "infolist.json":
                return b"<html>rate limited</html>"
            return VALID_NICKLIST

        def fake_upload(key, file_path, content_type, bucket):
            uploads.append(key)

        with self.assertRaises(ValueError):
            sync_phi_data(fetch=fake_fetch, upload=fake_upload)

        self.assertEqual(uploads, [])

    def test_invalid_nicklist_html_aborts_before_any_upload(self):
        uploads = []

        def fake_fetch(filename):
            if filename == "nicklist.yaml":
                return b"<!DOCTYPE html><html></html>"
            return VALID_INFOLIST

        def fake_upload(key, file_path, content_type, bucket):
            uploads.append(key)

        with self.assertRaises(ValueError):
            sync_phi_data(fetch=fake_fetch, upload=fake_upload)

        self.assertEqual(uploads, [])

    def test_malformed_json_is_rejected(self):
        uploads = []

        def fake_fetch(filename):
            if filename == "infolist.json":
                return b"{not json"
            return VALID_NICKLIST

        def fake_upload(key, file_path, content_type, bucket):
            uploads.append(key)

        with self.assertRaises(ValueError):
            sync_phi_data(fetch=fake_fetch, upload=fake_upload)

        self.assertEqual(uploads, [])

    def test_empty_nicklist_is_rejected(self):
        uploads = []

        def fake_fetch(filename):
            if filename == "nicklist.yaml":
                return b"  \n"
            return VALID_INFOLIST

        def fake_upload(key, file_path, content_type, bucket):
            uploads.append(key)

        with self.assertRaises(ValueError):
            sync_phi_data(fetch=fake_fetch, upload=fake_upload)

        self.assertEqual(uploads, [])


if __name__ == "__main__":
    unittest.main()
