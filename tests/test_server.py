"""Integration tests for the local companion HTTP server using isolated temp directories."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np

from organizer.cli import run_scan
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
                    "subject_score": 0.99,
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
                    "subject_score": 0.99,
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
                    "subject_score": 0.95,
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
                    "subject_score": 0.95,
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

    def test_incremental_scan_skips_models_when_unchanged(self) -> None:
        root = Path(self.tmp.name) / "inc"
        src = root / "src"
        lib = root / "lib"
        out = root / "out"
        cache = root / "cache"
        src.mkdir(parents=True)
        (lib / "Raven DC").mkdir(parents=True)
        out.mkdir(parents=True)
        cache.mkdir(parents=True)

        img_src = src / "a.jpg"
        img_src.write_bytes(b"img-a")
        img_ref = lib / "Raven DC" / "ref.jpg"
        img_ref.write_bytes(b"ref-1")

        st_src = img_src.stat()
        st_ref = img_ref.stat()
        full_key = str(img_src.resolve())

        # Pre-seed caches & matching plan.json
        (cache / "ccc_wd14_results.json").write_text(
            json.dumps({
                full_key: {
                    "size": st_src.st_size,
                    "mtime_ns": st_src.st_mtime_ns,
                    "result": {"characters": [["raven_(dc)", 0.99]], "general": [], "subject_score": 0.99, "male_score": 0.0, "no_humans_score": 0.0},
                }
            }),
            encoding="utf-8",
        )
        np.savez_compressed(cache / "ccc_siglip2_embeddings.npz", embeddings=np.ones((1, 4), dtype=np.float32))
        (cache / "ccc_siglip2_meta.json").write_text(
            json.dumps({"records": [{"rel_path": full_key, "size": st_src.st_size, "mtime_ns": st_src.st_mtime_ns}]}),
            encoding="utf-8",
        )
        np.savez_compressed(cache / "pictures_siglip2_index.npz", embeddings=np.ones((1, 4), dtype=np.float32))
        (cache / "pictures_siglip2_meta.json").write_text(
            json.dumps({"records": [{"rel_path": "Raven DC\\ref.jpg", "folder": "Raven DC", "size": st_ref.st_size, "mtime_ns": st_ref.st_mtime_ns}]}),
            encoding="utf-8",
        )
        (out / "plan.json").write_text(
            json.dumps({
                "generated_at": "2026-11-27T00:00:00",
                "metadata": {"ccc_dir": str(src), "pictures_dir": str(lib)},
                "summary": {"total_files": 2, "counts": {"auto_existing": 2}, "proposed_new_folders": []},
                "existing_folders": ["Raven DC"],
                "items": [
                    {"rel_path": "a.jpg", "file_size": st_src.st_size, "bucket": "auto_existing", "target_folder": "Raven DC"},
                    {"rel_path": "deleted.jpg", "file_size": 10, "bucket": "auto_existing", "target_folder": "Raven DC"},
                ],
            }),
            encoding="utf-8",
        )

        progress_msgs: list[str] = []
        with (
            patch("organizer.cli.CACHE_DIR", cache),
            patch("organizer.cli.load_wd14_cache", side_effect=lambda: json.loads((cache / "ccc_wd14_results.json").read_text(encoding="utf-8"))),
            patch("organizer.cli.load_ccc_siglip_cache", side_effect=lambda: {full_key: (st_src.st_size, st_src.st_mtime_ns, np.ones(4, dtype=np.float32))}),
            patch("organizer.cli.WD14Tagger", side_effect=AssertionError("WD14 should not load")),
            patch("organizer.cli.SigLIP2Embedder", side_effect=AssertionError("SigLIP2 should not load")),
        ):
            run_scan(
                pictures_dir=lib,
                ccc_dir=src,
                max_ref_per_folder=8,
                limit=None,
                progress_cb=lambda info: progress_msgs.append(info["message"]),
                output_dir=out,
                force_full=False,
            )

        updated = json.loads((out / "plan.json").read_text(encoding="utf-8"))
        self.assertEqual([it["rel_path"] for it in updated["items"]], ["a.jpg"])
        self.assertTrue(any("skipped AI models" in m for m in progress_msgs))

    def test_move_elsewhere_and_undo(self) -> None:
        outside_parent = Path(self.tmp.name) / "Outside"
        outside_parent.mkdir()
        new_sub = outside_parent / "Misc Memes"

        # Move batch1.jpg to a new leaf directory outside Pictures
        code, _, raw = self._request(
            "POST",
            "/api/move",
            {"rel_path": "batch1.jpg", "dest_dir": str(new_sub)},
        )
        self.assertEqual(code, 200)
        res = json.loads(raw)
        self.assertTrue(res["ok"])
        self.assertTrue(res["created_folder"])
        self.assertTrue((new_sub / "batch1.jpg").is_file())
        self.assertFalse((self.ccc_dir / "batch1.jpg").exists())
        self.assertTrue(any(r["path"] == str(new_sub.resolve()) for r in res["recent_elsewhere"]))

        # Verify plan now reflects 3 remaining items and recent_elsewhere
        _, _, plan_raw = self._request("GET", "/api/plan")
        plan_data = json.loads(plan_raw)
        self.assertEqual(plan_data["summary"]["total_files"], 3)
        self.assertTrue(any(r["path"] == str(new_sub.resolve()) for r in plan_data["recent_elsewhere"]))

        # Undo restores batch1.jpg and removes empty newly created outside directory
        code, _, undo_raw = self._request("POST", "/api/undo", {})
        self.assertEqual(code, 200)
        self.assertTrue((self.ccc_dir / "batch1.jpg").is_file())
        self.assertFalse(new_sub.exists())

        # Reject moving into the same source directory
        with self.assertRaises(HTTPError) as ctx:
            self._request("POST", "/api/move", {"rel_path": "batch1.jpg", "dest_dir": str(self.ccc_dir)})
        self.assertEqual(ctx.exception.code, 400)

    def test_secondary_library_config_move_and_undo(self) -> None:
        secondary_dir = Path(self.tmp.name) / "SecondaryLibrary"
        secondary_dir.mkdir()
        (secondary_dir / "Existing Alt").mkdir()

        # Configure secondary library via /api/config
        code, _, cfg_raw = self._request(
            "POST",
            "/api/config",
            {
                "source_dir": str(self.ccc_dir),
                "pictures_dir": str(self.pic_dir),
                "secondary_dir": str(secondary_dir),
            },
        )
        self.assertEqual(code, 200)
        cfg = json.loads(cfg_raw)
        self.assertTrue(cfg["ok"])
        self.assertEqual(Path(cfg["secondary_dir"]).resolve(), secondary_dir.resolve())
        self.assertIn("Existing Alt", cfg["secondary_folders"])

        # Move batch1.jpg into a new subfolder inside SecondaryLibrary
        code, _, mv_raw = self._request(
            "POST",
            "/api/move",
            {"rel_path": "batch1.jpg", "target_folder": "Brand New Alt", "target_root": "secondary"},
        )
        self.assertEqual(code, 200)
        mv = json.loads(mv_raw)
        self.assertTrue(mv["created_folder"])
        self.assertEqual(mv["target_root"], "secondary")
        self.assertTrue((secondary_dir / "Brand New Alt" / "batch1.jpg").is_file())
        self.assertFalse((self.ccc_dir / "batch1.jpg").exists())
        self.assertIn("Brand New Alt", mv["secondary_folders"])

        # Undo restores file and cleans empty new subfolder inside SecondaryLibrary
        code, _, undo_raw = self._request("POST", "/api/undo", {})
        self.assertEqual(code, 200)
        undo_data = json.loads(undo_raw)
        self.assertTrue((self.ccc_dir / "batch1.jpg").is_file())
        self.assertFalse((secondary_dir / "Brand New Alt").exists())
        self.assertNotIn("Brand New Alt", undo_data["secondary_folders"])

        # Batch move into secondary library
        code, _, batch_raw = self._request(
            "POST",
            "/api/move-batch",
            {
                "moves": [
                    {"rel_path": "batch1.jpg", "target_folder": "Existing Alt", "target_root": "secondary"},
                    {"rel_path": "batch2.jpg", "target_folder": "Existing Alt", "target_root": "secondary"},
                ]
            },
        )
        self.assertEqual(code, 200)
        batch_data = json.loads(batch_raw)
        self.assertEqual(len(batch_data["moved"]), 2)
        self.assertTrue((secondary_dir / "Existing Alt" / "batch1.jpg").is_file())
        self.assertTrue((secondary_dir / "Existing Alt" / "batch2.jpg").is_file())

    def test_fast_move_caching_headers_and_persistence_flush(self) -> None:
        from organizer.server import _flush_dirty

        # Media route returns Cache-Control and ETag, supporting 304 Not Modified
        code, hdrs, _ = self._request("GET", "/api/media/raven1.jpg")
        self.assertEqual(code, 200)
        self.assertIn("max-age=", hdrs.get("Cache-Control", ""))
        etag = hdrs.get("ETag", "")
        self.assertTrue(etag)

        with self.assertRaises(HTTPError) as ctx304:
            self._request("GET", "/api/media/raven1.jpg", headers={"If-None-Match": etag})
        self.assertEqual(ctx304.exception.code, 304)

        # /api/plan stays non-cached
        _, plan_hdrs, _ = self._request("GET", "/api/plan")
        self.assertEqual(plan_hdrs.get("Cache-Control"), "no-store")

        # Rapid back-to-back moves track folders_changed and debounce persistence
        _, _, m1_raw = self._request(
            "POST", "/api/move", {"rel_path": "raven1.jpg", "target_folder": "Raven DC"}
        )
        m1 = json.loads(m1_raw)
        self.assertFalse(m1["folders_changed"])

        _, _, m2_raw = self._request(
            "POST", "/api/move", {"rel_path": "kula1.jpg", "target_folder": "Kula Diamond"}
        )
        m2 = json.loads(m2_raw)
        self.assertTrue(m2["folders_changed"])

        _, _, m3_raw = self._request(
            "POST", "/api/move", {"rel_path": "batch1.jpg", "target_folder": "Raven DC"}
        )
        m3 = json.loads(m3_raw)
        self.assertEqual(m3["undo_count"], 3)

        # Undo restores last move accurately from in-memory stack
        _, _, u_raw = self._request("POST", "/api/undo", {})
        u_data = json.loads(u_raw)
        self.assertEqual(u_data["rel_path"], "batch1.jpg")
        self.assertEqual(u_data["undo_count"], 2)
        self.assertTrue((self.ccc_dir / "batch1.jpg").is_file())

        # Flushing persists compact updated plan.json and undo_live.json cleanly to disk
        _flush_dirty(self.server.app_state)
        persisted_plan = json.loads((self.out_dir / "plan.json").read_text(encoding="utf-8"))
        persisted_undo = json.loads((self.out_dir / "undo_live.json").read_text(encoding="utf-8"))
        self.assertEqual(len(persisted_plan["items"]), 2)
        self.assertEqual(len(persisted_undo), 2)


if __name__ == "__main__":
    unittest.main()
