"""Synthetic image inputs and reviewer attestations, without a model or media upload."""

from __future__ import annotations

import hashlib
import io
import json
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runtime"))

import audit_bridge
import cli_ux
import mcp_server


def png(gray):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", 3, 2, 8, 0, 0, 0, 0)
    rows = (b"\0" + bytes([gray]) * 3) * 2
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"tEXt", b"note\0untrusted-metadata")
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class ImageAuditTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="00bot-image-")
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name) / "project"
        self.workspace.mkdir()
        (self.workspace / "scene.png").write_bytes(png(125))
        (self.workspace / "before.png").write_bytes(png(0))

    def audit(self, mode="image", target="scene.png", **options):
        return audit_bridge.run_image_audit(self.workspace, target, mode, **options)

    def cli(self, mode, *options, review=None):
        args = ["node", str(ROOT / "bin/00bot.js"), "audit", mode, "--workspace", str(self.workspace), "--json", *options]
        if review is not None:
            args.append("--review-stdin")
        result = subprocess.run(args, text=True, capture_output=True, input=json.dumps(review), timeout=15)
        return result.returncode, json.loads(result.stdout)

    def rpc(self, **arguments):
        return mcp_server.process_rpc_request({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "00bot_audit_image", "arguments": {"workspace": str(self.workspace), **arguments}},
        })["result"]

    def test_scopes_are_read_only_and_no_metadata_check_is_a_visual_pass(self):
        expected = {"image": 12, "anatomy": 5, "physics": 5, "image-text": 1, "image-compare": 14}
        self.assertEqual(set(audit_bridge.IMAGE_AUDITS), set(expected))
        before = {path: path.read_bytes() for path in self.workspace.iterdir()}
        with patch("subprocess.run", side_effect=AssertionError), patch("socket.socket", side_effect=AssertionError):
            for mode, count in expected.items():
                with self.subTest(mode=mode):
                    report = self.audit(mode, before="before.png" if mode == "image-compare" else None)
                    self.assertFalse(report["ok"])
                    self.assertEqual(report["outcome"], "needs-review")
                    self.assertEqual(len(report["questions"]), count)
                    self.assertEqual(report["questions"].keys(), report["review"]["checks"].keys())
                    self.assertEqual(report["target"]["sha256"], hashlib.sha256(png(125)).hexdigest())
                    self.assertEqual((report["target"]["width"], report["target"]["height"]), (3, 2))
                    self.assertNotIn(str(self.workspace), json.dumps(report))
                    self.assertNotIn("untrusted-metadata", json.dumps(report))
        self.assertEqual(before, {path: path.read_bytes() for path in self.workspace.iterdir()})
        rendered = cli_ux.render("audit", self.audit("anatomy"))
        self.assertIn("hands [pending]", rendered)
        self.assertIn("No pixels analyzed", rendered)

    def test_partial_ambiguous_and_failed_observations_are_distinct(self):
        review = self.audit("anatomy")["review"]
        review["reviewer"] = "vision"
        checks = review["checks"]
        checks["hands"] = {"status": "uncertain", "evidence": "右侧手腕被工具遮住，无法确认手掌归属"}
        self.assertEqual(self.audit("anatomy", review=review)["outcome"], "needs-review")
        for name in ("anatomy", "face", "action", "proportions"):
            checks[name] = {"status": "not-applicable", "evidence": "Close-up of a palm only"}
        self.assertEqual(self.audit("anatomy", review=review)["outcome"], "inconclusive")
        checks["hands"] = {"status": "fail", "evidence": "右下同一腕部连接两只完整手掌"}
        checks["face"] = {"status": "pending", "evidence": ""}
        report = self.audit("anatomy", review=review)
        self.assertFalse(report["ok"])
        self.assertEqual(report["outcome"], "fail")
        self.assertIn("两只完整手掌", cli_ux.render("audit", report))

    def test_missing_evidence_unknown_status_and_mismatched_checks_do_not_pass(self):
        review = self.audit("image-text")["review"]
        review["reviewer"] = "human"
        review["checks"]["text"] = {"status": "not-applicable", "evidence": "No text in scene"}
        self.assertEqual(self.audit("image-text", review=review)["outcome"], "inconclusive")
        for changes in (
            {"reviewer": ""}, {"reviewer": "header"}, {"checks": {}}, {"outcome": "pass"},
            {"checks": {"text": {"status": "pass", "evidence": "  "}}},
            {"checks": {"text": {"status": "ok", "evidence": "table"}}},
            {"checks": {"text": {"status": "pass", "evidence": "\x1b[0m"}}},
            {"checks": {"text": {"status": "pass", "evidence": "a" * 641}}},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.audit("image-text", review={**review, **changes})
        for raw in (b"{}" * 40000, b'[]', b'{"mode":"a","mode":"b"}', b'\xff'):
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                self.audit(review_stream=io.BytesIO(raw))

    def test_comparison_requires_two_ordered_distinct_inputs_and_checks_for_regressions(self):
        (self.workspace / "same.png").write_bytes(png(125))
        for options in ({}, {"before": "same.png"}, {"before": "../other.png"}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.audit("image-compare", **options)
        with self.assertRaises(ValueError):
            self.audit("anatomy", before="before.png")
        options = {"mode": "image-compare", "before": "before.png"}
        review = self.audit(**options)["review"]
        review["reviewer"] = "human"
        for item in review["checks"].values():
            item.update(status="not-applicable", evidence="Uniform color swatch")
        review["checks"]["correction"] = {"status": "pass", "evidence": "Black center is now gray"}
        with self.assertRaisesRegex(ValueError, "regression"):
            self.audit(**options, review=review)
        review["checks"]["regression"] = {"status": "pass", "evidence": "All four corners still uniformly filled"}
        self.assertTrue(self.audit(**options, review=review)["ok"])
        for original, target in (("scene.png", "before.png"), ("before.png", "scene.png")):
            if original == "before.png":
                (self.workspace / original).write_bytes(png(5))
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                self.audit("image-compare", target, before=original, review=review)

    def test_cli_and_mcp_share_gated_results_and_reject_stale_reviews(self):
        args = {"mode": "image-text", "target": "scene.png"}
        code, report = self.cli("image-text", "--target", "scene.png")
        self.assertEqual(code, 2)
        self.assertEqual(report["outcome"], "needs-review")
        self.assertEqual(json.loads(self.rpc(**args)["content"][0]["text"]), report)
        tool = next(tool for tool in mcp_server.MCP_TOOLS if tool["name"] == "00bot_audit_image")
        self.assertEqual(set(tool["inputSchema"]["properties"]["mode"]["enum"]), set(audit_bridge.IMAGE_AUDITS))
        review = deepcopy(report["review"])
        review["reviewer"] = "human"
        for status, expected in (("pass", 0), ("fail", 1), ("uncertain", 2)):
            review["checks"]["text"] = {"status": status, "evidence": f"Table heading relative to writer: {status}"}
            code, checked = self.cli("image-text", "--target", "scene.png", review=review)
            self.assertEqual(code, expected)
            self.assertEqual(checked["ok"], status == "pass")
            self.assertEqual(json.loads(self.rpc(**args, review=review)["content"][0]["text"]), checked)
        self.assertTrue(self.rpc(mode="image", target="scene.png", review=review)["isError"])
        (self.workspace / "scene.png").write_bytes(png(255))
        self.assertTrue(self.rpc(**args, review=review)["isError"])
        code, error = self.cli("image-text", "--target", "scene.png", review=review)
        self.assertEqual((code, error["outcome"]), (2, "error"))
        self.assertIn("SHA-256", error["error"])

    def test_untrusted_files_and_links_are_rejected_without_disclosing_paths(self):
        outside = self.workspace.parent / "outside.png"
        outside.write_bytes(png(42))
        (self.workspace / "alias.png").symlink_to(outside)
        (self.workspace / "link").symlink_to(self.workspace.parent, target_is_directory=True)
        for name in (".env.png", "credentials.png", "disguised.jpg", "wrong.txt"):
            (self.workspace / name).write_bytes(png(1))
        with (self.workspace / "large.png").open("wb") as stream:
            stream.truncate(16 * 1024 * 1024 + 1)
        (self.workspace / "broken.png").write_bytes(png(1)[:33])
        for name in (".", "../outside.png", str(outside), "C:\\other.png", "link/outside.png", "alias.png",
                     ".env.png", "credentials.png", "disguised.jpg", "wrong.txt", "large.png", "broken.png", "missing.png"):
            with self.subTest(name=name):
                reply = self.rpc(target=name)
                self.assertTrue(reply["isError"])
                self.assertNotIn(str(self.workspace.parent), json.dumps(reply))
        self.assertEqual(self.cli("image", "--target", "../outside.png")[0], 2)

    def test_header_dimensions_for_jpeg_and_webp(self):
        jpeg = bytes.fromhex("ffd8 ffe0 0004 0000 ffc2 000b 08 0008 0010 01 011100 ffda 0008 010100003f00 00 ffd9")
        (self.workspace / "progressive.jpg").write_bytes(jpeg)
        image = self.audit(target="progressive.jpg")["target"]
        self.assertEqual((image["width"], image["height"]), (16, 8))
        image = audit_bridge.run_image_audit(ROOT, "docs/assets/factgate-hero.webp")["target"]
        self.assertGreater(image["width"], image["height"])
