import os
import tempfile
import unittest

from sync_phi_data import write_phi_data


VALID_NICKLIST = "Song.Author:\n  - 别名A\n  - 别名B\n".encode("utf-8")
VALID_INFOLIST = b'{"Introduction": {"bpm": "138", "chapter": "--"}}'


class SyncPhiDataTests(unittest.TestCase):
    def test_writes_validated_files_and_headers(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = os.path.join(tmp, "dist")

            def fake_fetch(filename):
                return {"nicklist.yaml": VALID_NICKLIST, "infolist.json": VALID_INFOLIST}[filename]

            filenames = write_phi_data(dist_dir=dist, fetch=fake_fetch)

            self.assertEqual(filenames, ["nicklist.yaml", "infolist.json"])
            with open(os.path.join(dist, "nicklist.yaml"), "rb") as f:
                self.assertEqual(f.read(), VALID_NICKLIST)
            with open(os.path.join(dist, "infolist.json"), "rb") as f:
                self.assertEqual(f.read(), VALID_INFOLIST)
            with open(os.path.join(dist, "_headers"), encoding="utf-8") as f:
                headers = f.read()
            self.assertIn("Access-Control-Allow-Origin: *", headers)
            self.assertIn("Cache-Control: public", headers)

    def test_invalid_infolist_aborts_before_writing_any_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = os.path.join(tmp, "dist")

            def fake_fetch(filename):
                if filename == "infolist.json":
                    return b"<html>rate limited</html>"
                return VALID_NICKLIST

            with self.assertRaises(ValueError):
                write_phi_data(dist_dir=dist, fetch=fake_fetch)

            self.assertFalse(os.path.exists(dist))

    def test_invalid_nicklist_html_aborts_before_writing_any_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = os.path.join(tmp, "dist")

            def fake_fetch(filename):
                if filename == "nicklist.yaml":
                    return b"<!DOCTYPE html><html></html>"
                return VALID_INFOLIST

            with self.assertRaises(ValueError):
                write_phi_data(dist_dir=dist, fetch=fake_fetch)

            self.assertFalse(os.path.exists(dist))

    def test_malformed_json_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = os.path.join(tmp, "dist")

            def fake_fetch(filename):
                if filename == "infolist.json":
                    return b"{not json"
                return VALID_NICKLIST

            with self.assertRaises(ValueError):
                write_phi_data(dist_dir=dist, fetch=fake_fetch)

            self.assertFalse(os.path.exists(dist))

    def test_empty_nicklist_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = os.path.join(tmp, "dist")

            def fake_fetch(filename):
                if filename == "nicklist.yaml":
                    return b"  \n"
                return VALID_INFOLIST

            with self.assertRaises(ValueError):
                write_phi_data(dist_dir=dist, fetch=fake_fetch)

            self.assertFalse(os.path.exists(dist))


if __name__ == "__main__":
    unittest.main()
