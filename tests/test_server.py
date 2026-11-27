"""Integration tests for the local companion HTTP server using isolated temp directories."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from organizer.config import WEB_DIR
from organizer.server import AppState, create_server


class CompanionServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.ccc_dir = root / "CCC"
        self.pic_dir = root / "Pictures"
        self.out_dir = root / "output"
        self.thumbs_dir = self.out_dir / "thumbs"
        self.ccc_dir.mkdir(parents=True)
        self.pic_dir.mkdir(parents=True)
        self.thumbs_dir.mkdir(parents=True)

        # Existing folder in Pictures
        (self.pic_dir / "Raven DC").mkdir()

        # Sample files in CCC
        (self.ccc_dir / "raven1.jpg").write_bytes(b"fake-raven-image")
        (self.ccc_dir / "kula1.jpg").write_bytes(b"fake-kula-image")
        (self.ccc_dir / "batch1.jpg").write_bytes(b"fake-batch-1")
        (self.ccc_dir / "batch2.jpg").write_bytes(b"fake-batch-2")

        plan_payload = {
            "generated_at": "2026-11-26T20:00:00",
            "metadata": {"wd14_provider": "Test", "siglip_provider": "Test"},
            "summary": {"total_files": 4, "counts": {}, "proposed_new_folders": []},
            "existing_folders": ["Raven DC"],
            "items": [
                {
                    "rel_path": "raven1.jpg",
                    "file_size": 16,
                    "is_video": False,
                    "thumb_rel": "",
                    "bucket": "auto_existing",
                    "action": "move",
                    "approved": True,
                    "target_folder": "Raven DC",
                    "is_new_folder": False,
                    "confidence": 0.99,
                    "reason": "test",
                    "female_score": 0.99,
                    "wd14_characters": [["raven_(dc)", 0.99]],
                    "wd14_general": [],
                    "siglip_top3": [],
                    "siglip_margin": 0.0,
                    "filename_hint": None,
                    "duplicate_of": None,
                },
                {
                    "rel_path": "kula1.jpg",
                    "file_size": 15,
                    "is_video": False,
                    "thumb_rel": "",
                    "bucket": "propose_new_folder",
                    "action": "move",
                    "approved": True,
                    "target_folder": "Kula Diamond",
                    "is_new_folder": True,
                    "confidence": 0.98,
                    "reason": "test",
                    "female_score": 0.99,
                    "wd14_characters": [["kula_diamond", 0.98]],
                    "wd14_general": [],
                    "siglip_top3": [],
                    "siglip_margin": 0.0,
                    "filename_hint": None,
                    "duplicate_of": None,
                },
                {
                    "rel_path": "batch1.jpg",
                    "file_size": 12,
                    "is_video": False,
                    "thumb_rel": "",
                    "bucket": "review_needed",
                    "action": "review",
                    "approved": False,
                    "target_folder": "Raven DC",
                    "is_new_folder": False,
                    "confidence": 0.60,
                    "reason": "test",
                    "female_score": 0.95,
                    "wd14_characters": [],
                    "wd14_general": [],
                    "siglip_top3": [],
                    "siglip_margin": 0.0,
                    "filename_hint": None,
                    "duplicate_of": None,
                },
                {
                    "rel_path": "batch2.jpg",
                    "file_size": 12,
                    "is_video": False,
                    "thumb_rel": "",
                    "bucket": "review_needed",
                    "action": "review",
                    "approved": False,
                    "target_folder": "Custom Folder",
                    "is_new_folder": True,
                    "confidence": 0.60,
                    "reason": "test",
                    "female_score": 0.95,
                    "wd14_characters": [],
                    "wd14_general": [],
                    "siglip_top3": [],
                    "siglip_margin": 0.0,
                    "filename_hint": None,
                    "duplicate_of": None,
                },
            ],
        }
        (self.out_dir / "plan.json").write_text(json.dumps(plan_payload), encoding="utf-8")

        state = AppState(
            ccc_dir=self.ccc_dir,
            pictures_dir=self.pic_dir,
            output_dir=self.out_dir,
            thumbs_dir=self.thumbs_dir,
            web_dir=WEB_DIR,
            host="127.0.0.1",
            port=0,
        )
        self.server = create_server(state)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()

    def _request(self, method: str, path: str, body: dict | None = None, headers: dict | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = Request(f"{self.base_url}{path}", data=data, method=method)
        if body is not None:
            req.add_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        with urlopen(req) as resp:
            return resp.status, dict(resp.headers), resp.read()

    def test_static_and_cors_preflight(self) -> None:
        code, _, raw = self._request("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"Character Sort App", raw)

        for asset in ("/app.js", "/styles.css", "/manifest.json", "/icon.svg"):
            c, _, _ = self._request("GET", asset)
            self.assertEqual(c, 200)

        code, hdrs, _ = self._request(
            "OPTIONS",
            "/api/move",
            headers={"Origin": "https://organizer.vercel.app"},
        )
        self.assertEqual(code, 204)
        self.assertEqual(hdrs.get("Access-Control-Allow-Origin"), "https://organizer.vercel.app")
        self.assertEqual(hdrs.get("Access-Control-Allow-Private-Network"), "true")

    def test_move_new_folder_undo_and_traversal_block(self) -> None:
        _, _, raw = self._request("GET", "/api/plan")
        plan = json.loads(raw)
        self.assertEqual(plan["summary"]["total_files"], 4)

        # Move into existing folder
        code, _, raw = self._request(
            "POST", "/api/move", {"rel_path": "raven1.jpg", "target_folder": "Raven DC"}
        )
        self.assertEqual(code, 200)
        res = json.loads(raw)
        self.assertTrue(res["ok"])
        self.assertFalse(res["created_folder"])
        self.assertFalse((self.ccc_dir / "raven1.jpg").exists())
        self.assertTrue((self.pic_dir / "Raven DC" / "raven1.jpg").is_file())

        # Move into brand-new folder
        code, _, raw = self._request(
            "POST", "/api/move", {"rel_path": "kula1.jpg", "target_folder": "Kula Diamond"}
        )
        self.assertEqual(code, 200)
        res = json.loads(raw)
        self.assertTrue(res["created_folder"])
        self.assertTrue((self.pic_dir / "Kula Diamond" / "kula1.jpg").is_file())

        # Verify plan updated to 2 remaining items
        _, _, raw = self._request("GET", "/api/plan")
        plan_after = json.loads(raw)
        self.assertEqual(plan_after["summary"]["total_files"], 2)
        self.assertEqual(plan_after["undo_count"], 2)

        # Undo last move (Kula Diamond) -> restores kula1.jpg and removes empty Kula Diamond folder
        code, _, raw = self._request("POST", "/api/undo", {})
        self.assertEqual(code, 200)
        undo_res = json.loads(raw)
        self.assertEqual(undo_res["rel_path"], "kula1.jpg")
        self.assertTrue((self.ccc_dir / "kula1.jpg").is_file())
        self.assertFalse((self.pic_dir / "Kula Diamond").exists())

        _, _, raw = self._request("GET", "/api/plan")
        self.assertEqual(json.loads(raw)["summary"]["total_files"], 3)

        # Reject path traversal in target_folder
        with self.assertRaises(HTTPError) as ctx:
            self._request("POST", "/api/move", {"rel_path": "batch1.jpg", "target_folder": "../escape"})
        self.assertEqual(ctx.exception.code, 400)

    def test_move_batch(self) -> None:
        code, _, raw = self._request(
            "POST",
            "/api/move-batch",
            {
                "moves": [
                    {"rel_path": "batch1.jpg", "target_folder": "Raven DC"},
                    {"rel_path": "batch2.jpg", "target_folder": "Custom Folder"},
                ]
            },
        )
        self.assertEqual(code, 200)
        res = json.loads(raw)
        self.assertEqual(len(res["moved"]), 2)
        self.assertTrue((self.pic_dir / "Raven DC" / "batch1.jpg").is_file())
        self.assertTrue((self.pic_dir / "Custom Folder" / "batch2.jpg").is_file())

    def test_browse_and_scan_validation(self) -> None:
        # Empty path returns drives + shortcuts
        code, _, raw = self._request("GET", "/api/browse?path=")
        self.assertEqual(code, 200)
        root_browse = json.loads(raw)
        self.assertTrue(root_browse["ok"])
        self.assertGreaterEqual(len(root_browse["dirs"]), 1)

        # Specific directory returns subfolders and media count
        code, _, raw = self._request("GET", f"/api/browse?path={self.tmp.name}")
        self.assertEqual(code, 200)
        sub_browse = json.loads(raw)
        names = [d["name"] for d in sub_browse["dirs"]]
        self.assertIn("CCC", names)
        self.assertIn("Pictures", names)

        # Idle scan status
        code, _, raw = self._request("GET", "/api/scan-status")
        self.assertEqual(code, 200)
        self.assertFalse(json.loads(raw)["running"])

        # Reject nonexistent source dir
        with self.assertRaises(HTTPError) as ctx:
            self._request(
                "POST",
                "/api/scan",
                {"source_dir": str(Path(self.tmp.name) / "missing"), "pictures_dir": str(self.pic_dir)},
            )
        self.assertEqual(ctx.exception.code, 400)

        # Reject source == pictures
        with self.assertRaises(HTTPError) as ctx2:
            self._request(
                "POST",
                "/api/scan",
                {"source_dir": str(self.pic_dir), "pictures_dir": str(self.pic_dir)},
            )
        self.assertEqual(ctx2.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
