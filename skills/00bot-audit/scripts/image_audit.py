"""Prepare a read-only visual review and validate observations against the exact image bytes."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import struct
from pathlib import Path, PureWindowsPath


MAX_IMAGE_BYTES = 16 * 1024 * 1024
MAX_REVIEW_BYTES = 64 * 1024
QUESTIONS = {
    "anatomy": "Trace each person's shoulders, elbows and wrists. Can every visible limb be accounted for?",
    "hands": "Trace each palm back to one wrist and owner. Check thumbs, digits, branches, reflections and occlusion.",
    "proportions": "Compare head, shoulders, neck and visible torso in this pose and perspective, not a fixed ratio.",
    "face": "Do facial features align with the head angle and intended style?",
    "action": "Are joint positions, grip and motion consistent with the intended action?",
    "contact": "Check support, contact points, gaps and intersections against depth and occlusion.",
    "perspective": "Do scale, depth ordering and vanishing lines agree across the scene?",
    "text": "Check glyphs, table headings and paper orientation from the intended reader's or writer's viewpoint.",
    "lighting": "Do shadows, highlights and reflections agree with the light sources?",
    "scene": "Do the objects, surroundings and activities make sense together?",
    "continuity": "Check each character's appearance, clothing and accessories across views or reflections.",
    "requirements": "Compare count, framing, style and content with the user's stated brief.",
}
COMPARISON_CHECKS = {
    "correction": "Locate the original defect and describe the same visible region after editing. Cropping is not a fix.",
    "regression": "Compare preserved regions before and after. Check for new defects beyond the edit boundary.",
}
SCOPES = {
    "image": tuple(QUESTIONS),
    "anatomy": ("anatomy", "hands", "proportions", "face", "action"),
    "physics": ("action", "contact", "perspective", "lighting", "scene"),
    "image-text": ("text",),
    "image-compare": (*COMPARISON_CHECKS, *QUESTIONS),
}


def _read_image(root: Path, target: str) -> tuple[Path, bytes]:
    if (not isinstance(target, str) or not target.isprintable() or PureWindowsPath(target).anchor
            or "\\" in target or ":" in target):
        raise ValueError("Expected a workspace-relative image path")
    relative = Path(target)
    if relative.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise ValueError("Specify a PNG, JPEG or WebP image with --target or --before")
    path = root
    try:
        for part in relative.parts:
            path = path / part
            if (part.casefold().startswith((".", "credential", "secret", "private_key"))
                    or path.is_symlink() or path.resolve() != path):
                raise ValueError("Image must be inside the workspace without links, hidden or sensitive paths")
        metadata = path.lstat()
        if not stat.S_ISREG(metadata.st_mode) or not 0 < metadata.st_size <= MAX_IMAGE_BYTES:
            raise ValueError("Expected a nonempty regular image file of at most 16 MiB")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if not os.path.samestat(metadata, os.fstat(stream.fileno())):
                raise ValueError("Image changed during inspection")
            data = stream.read(MAX_IMAGE_BYTES + 1)
            if len(data) != metadata.st_size or os.fstat(stream.fileno()).st_mtime_ns != metadata.st_mtime_ns:
                raise ValueError("Image changed during inspection")
    except (OSError, RuntimeError) as exc:
        raise ValueError("Cannot read the selected workspace image") from exc
    return relative, data


def _dimensions(suffix: str, data: bytes) -> tuple[int, int]:
    if (suffix == ".png" and len(data) >= 57 and data.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR")
            and b"IDAT" in data and data.endswith(b"\0\0\0\0IEND\xaeB`\x82")):
        return struct.unpack_from(">II", data, 16)
    if suffix in {".jpg", ".jpeg"} and data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"):
        offset = 2
        while offset + 4 <= len(data) and data[offset] == 0xFF:
            marker = data[offset + 1]
            if marker == 0xFF:
                offset += 1
                continue
            size = int.from_bytes(data[offset + 2:offset + 4], "big")
            if size < 2 or offset + size + 2 > len(data) or marker == 0xDA:
                break
            if marker in (0xC0, 0xC1, 0xC2) and size >= 8 and data.find(b"\xff\xda", offset + size + 2) >= 0:
                height, width = struct.unpack_from(">HH", data, offset + 5)
                return width, height
            offset += size + 2
    if (suffix == ".webp" and len(data) >= 30 and data.startswith(b"RIFF") and data[8:12] == b"WEBP"
            and int.from_bytes(data[4:8], "little") == len(data) - 8):
        chunk = data[12:16]
        if chunk == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
            width, height = struct.unpack_from("<HH", data, 26)
            return width & 0x3FFF, height & 0x3FFF
        if chunk == b"VP8L" and data[20] == 0x2F:
            packed = int.from_bytes(data[21:25], "little")
            return (packed & 0x3FFF) + 1, ((packed >> 14) & 0x3FFF) + 1
        if chunk == b"VP8X" and not data[20] & 2 and b"VP8" in data[30:]:
            return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
    raise ValueError("Unrecognized or incomplete image header; check the image format and extension")


def read_frame(root: Path, target: str) -> tuple[bytes, int, int]:
    relative, data = _read_image(root, target)
    width, height = _dimensions(relative.suffix.lower(), data)
    if not width or not height:
        raise ValueError("Invalid image dimensions")
    return data, width, height


def _describe(root: Path, target: str) -> dict:
    data, width, height = read_frame(root, target)
    return {
        "path": Path(target).as_posix(), "width": width, "height": height,
        "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
    }


def read_review(stream) -> dict:
    def unique_fields(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate review field")
        return result

    data = stream.read(MAX_REVIEW_BYTES + 1)
    if len(data) > MAX_REVIEW_BYTES:
        raise ValueError("Review input exceeds 64 KiB")
    try:
        review = json.loads(data.decode("utf-8"), object_pairs_hook=unique_fields)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Expected one UTF-8 JSON review object with unique fields on stdin") from exc
    if not isinstance(review, dict):
        raise ValueError("Expected a review object")
    return review


def _outcome(review: dict, binding: dict, scope: tuple[str, ...]) -> str:
    if (not isinstance(review, dict) or set(review) != {*binding, "reviewer", "checks"}
            or any(review[key] != value for key, value in binding.items())):
        raise ValueError("Review must match the requested mode and current image SHA-256 digest(s)")
    if review["reviewer"] not in ("human", "vision"):
        raise ValueError("Review requires a human or vision reviewer who inspected the images")
    checks = review["checks"]
    if not isinstance(checks, dict) or set(checks) != set(scope):
        raise ValueError("Review must contain exactly the requested checks; use pending for unchecked items")
    statuses = set()
    for name in scope:
        item = checks[name]
        if not isinstance(item, dict) or set(item) != {"status", "evidence"}:
            raise ValueError(f"{name}: expected status and evidence")
        status, evidence = item["status"], item["evidence"]
        if status not in ("pass", "fail", "uncertain", "not-applicable", "pending"):
            raise ValueError(f"{name}: invalid check status")
        if name in COMPARISON_CHECKS and status == "not-applicable":
            raise ValueError(f"{name}: comparison checks cannot be skipped")
        if (not isinstance(evidence, str) or not evidence.isprintable() or len(evidence) > 640
                or (status != "pending" and not evidence.strip())):
            raise ValueError(f"{name}: include a visible observation or reason (one line, up to 640 characters)")
        statuses.add(status)
    if "fail" in statuses:
        return "fail"
    if "pending" in statuses:
        return "needs-review"
    if "uncertain" in statuses or "pass" not in statuses:
        return "inconclusive"
    return "pass"


def audit(workspace: Path, *, target: str, mode: str = "image", before: str | None = None,
          review: dict | None = None) -> dict:
    if not isinstance(mode, str) or mode not in SCOPES:
        raise ValueError("Unknown image audit mode")
    if (mode == "image-compare") != (before is not None):
        raise ValueError("--before is required for image-compare and not supported for other modes")
    try:
        root = workspace.resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError("Expected an existing workspace directory") from exc
    image = _describe(root, target)
    binding = {"mode": mode, "targetSha256": image["sha256"]}
    report = {"kind": "00bot-audit/image-report", "target": image}
    if before is not None:
        original = _describe(root, before)
        if original["sha256"] == image["sha256"]:
            raise ValueError("Identical image bytes cannot establish a correction")
        report["before"] = original
        binding["beforeSha256"] = original["sha256"]
    scope = SCOPES[mode]
    if review is None:
        outcome = "needs-review"
        review = {**binding, "reviewer": "", "checks": {
            name: {"status": "pending", "evidence": ""} for name in scope
        }}
    else:
        outcome = _outcome(review, binding, scope)
    questions = {**QUESTIONS, **COMPARISON_CHECKS}
    return {
        **report, "ok": outcome == "pass", "outcome": outcome, "review": review,
        "questions": {name: questions[name] for name in scope},
        "boundary": "Header and review checks only. No pixels analyzed. Inspect the full image and details; "
                    "a pass relies on the supplied observations, not independent verification.",
    }
