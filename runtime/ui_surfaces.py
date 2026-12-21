"""Optional, explicitly selected local screen sources for UI audits."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Optional

import audit_bridge
from ui_audit import PLATFORMS, SOURCES


def _check_project(root: Path, devtools: bool) -> None:
    config = root / "project.config.json"
    if not devtools and not config.exists():
        config = root / "app.json"
    if (config.resolve() != config or not config.is_file()
            or config.stat().st_size > 1024 * 1024):
        raise ValueError(
            "Select a mini program root with project.config.json "
            "(or app.json outside DevTools)"
        )
    try:
        project = json.loads(config.read_text(encoding="utf-8-sig"))
    except (ValueError, RecursionError):
        raise ValueError("Invalid mini program project JSON") from None
    if (not isinstance(project, dict)
            or project.get("compileType", "miniprogram") != "miniprogram"):
        raise ValueError("Expected a mini program project")
    _check_source(root, project.get("miniprogramRoot", "."))


def _check_source(root: Path, relative: str) -> None:
    if (not isinstance(relative, str) or PureWindowsPath(relative).anchor
            or ".." in PureWindowsPath(relative).parts):
        raise ValueError("miniprogramRoot must be project-relative")
    source = (root / relative).resolve()
    if not source.is_relative_to(root) or not source.is_dir():
        raise ValueError("miniprogramRoot must be a directory inside the project")


def _run(
    argv: list[str], cwd: Path, timeout: float, hint: str, *, stdout=subprocess.DEVNULL,
) -> bytes:
    try:
        result = subprocess.run(
            argv, cwd=cwd, timeout=timeout, shell=False, check=True,
            stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        raise RuntimeError(f"Missing {argv[0]} on PATH. {hint}") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{argv[0]} timed out. {hint}") from None
    except (OSError, subprocess.CalledProcessError):
        raise RuntimeError(f"{argv[0]} could not capture the screen. {hint}") from None
    return result.stdout or b""


def _android_focus(serial: str, cwd: Path, timeout: float) -> str:
    data = _run(
        ["adb", "-s", serial, "shell", "dumpsys", "window"], cwd, timeout,
        "Check adb devices and unlock the selected device.", stdout=subprocess.PIPE,
    )
    match = re.search(rb"mCurrentFocus=Window\{[^\r\n}]*?\s([\w.]+/[\w.$]+)", data)
    if not match:
        raise RuntimeError("Cannot identify the foreground page. Unlock the device.")
    return match.group(1).decode("ascii")


def _android(screen: Screen, output: Path, timeout: float) -> None:
    focus = _android_focus(screen.device, output.parent, timeout)
    package, _, activity = focus.partition("/")
    if screen.app:
        if screen.package and screen.package != package:
            raise RuntimeError("The selected Android app is not in the foreground")
    elif package != "com.tencent.mm" or "appbrand" not in activity.lower():
        raise RuntimeError("Open the WeChat mini program in the foreground first")
    with output.open("xb") as stream:
        _run(["adb", "-s", screen.device, "exec-out", "screencap", "-p"], output.parent,
             timeout, "Check USB debugging and capture permissions.", stdout=stream)
    if _android_focus(screen.device, output.parent, timeout) != focus:
        raise RuntimeError("Foreground changed during capture; reopen the test page")


def _windows_window(window_id: Optional[str], output: Path) -> None:
    if not window_id:
        raise ValueError("Windows requires --window-id with the decimal HWND")
    try:
        import ctypes
        import inspect
        from PIL import ImageGrab

        if "window" not in inspect.signature(ImageGrab.grab).parameters:
            raise ImportError
        handle = int(window_id)
        user = ctypes.windll.user32
        window = ctypes.c_void_p(handle)
        user.GetDesktopWindow.restype = ctypes.c_void_p
        if (handle == user.GetDesktopWindow() or not user.IsWindowVisible(window)
                or user.IsIconic(window)):
            raise RuntimeError("Select a visible mini program window")
        ImageGrab.grab(window=handle).save(output, "PNG")
    except ImportError:
        raise RuntimeError("Use Pillow with ImageGrab window support") from None
    except (OSError, ValueError, OverflowError):
        raise RuntimeError("Check the window handle and capture permissions") from None


def _desktop(screen: Screen, output: Path, timeout: float) -> None:
    if sys.platform == "win32":
        _windows_window(screen.window_id, output)
        return
    if sys.platform != "darwin":
        raise RuntimeError("Use --source file --target PATH for a saved screenshot")
    selection = [f"-l{screen.window_id}"] if screen.window_id else ["-i", "-w"]
    if not screen.window_id:
        if not sys.stderr.isatty():
            raise ValueError("Non-interactive desktop capture requires --window-id")
        print("Select the mini program window. Esc cancels.", file=sys.stderr)
    _run(
        ["screencapture", "-x", "-o", "-t", "png", *selection, str(output)],
        output.parent, timeout, "Check Screen Recording access and select a window.",
    )


def _capture(screen: Screen, output: Path, root: Path, timeout: float) -> None:
    if screen.source == "desktop":
        return _desktop(screen, output, timeout)
    if screen.source == "android":
        return _android(screen, output, timeout)
    if screen.source == "ios":
        command = ["idevicescreenshot", "-u", screen.device, str(output)]
        hint = "Unlock and trust the iPhone. Check screenshot service or import a file."
    elif screen.source == "ios-simulator":
        command = ["xcrun", "simctl", "io", screen.device,
                   "screenshot", "--type=png", str(output)]
        hint = "Check Xcode and the booted simulator UDID."
    else:
        command = ["wechatide", "-c", "00bot", "simulator_screenshot",
                   "--project", str(root), "--path", str(output)]
        hint = "Open this project in WeChat DevTools and authorize the local CLI first."
    _run(command, output.parent, timeout, hint)


@dataclass(frozen=True)
class Screen:
    source: str
    device: Optional[str] = None
    window_id: Optional[str] = None
    target: str = "."
    app: Optional[str] = None
    package: Optional[str] = None

    @property
    def filename(self) -> str:
        source = "devtools" if self.source == "simulator" else self.source
        name = f"app-{self.app}" if self.app else f"mini-{source}"
        extension = ".jpg" if source == "devtools" else ".png"
        if source == "file":
            if self.app:
                name += "-file"
            extension = Path(self.target).suffix.lower()
        return f"{name}{extension}"

    def validate(self, root: Path) -> None:
        if self.source not in SOURCES or (self.app and self.app not in PLATFORMS):
            raise ValueError("Unknown screen source or app platform")
        if self.app and self.source not in (self.app, "file"):
            raise ValueError("Select the matching app platform or --source file")
        if not self.app:
            _check_project(root, self.source in ("devtools", "simulator"))
        if self.source == "file":
            formats = (".png", ".jpg", ".jpeg", ".webp")
            if Path(self.target).suffix.lower() not in formats:
                raise ValueError("Use --target with a relative PNG, JPEG or WebP path")
        elif self.target != ".":
            raise ValueError("--target is only for --source file")
        self._validate_selection()

    def _validate_selection(self) -> None:
        if self.source in PLATFORMS:
            device_id = r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}"
            valid = re.fullmatch(device_id, self.device or "")
            if not valid or self.device == "booted":
                raise ValueError("Specify one exact --device serial or UDID")
        elif self.device is not None:
            raise ValueError("--device requires android, ios or ios-simulator")
        if self.window_id is not None:
            valid = re.fullmatch(r"[1-9][0-9]{0,17}", self.window_id)
            if self.source != "desktop" or not valid:
                raise ValueError("Use a positive --window-id with --source desktop")
        if self.package is not None:
            self._validate_package()

    def _validate_package(self) -> None:
        if (self.app != "android" or self.source != "android"
                or not re.fullmatch(r"[\w.]+", self.package)):
            raise ValueError("--package requires an Android app and its package name")

    def _frame(
        self, root: Path, folder: Path, timeout: float,
    ) -> tuple[bytes, int, int]:
        if self.source == "file":
            return audit_bridge.read_ui_frame(root, self.target)
        with tempfile.TemporaryDirectory(dir=folder) as temporary:
            output = Path(temporary) / self.filename
            _capture(self, output, root, timeout)
            try:
                return audit_bridge.read_ui_frame(output.parent, output.name)
            except ValueError:
                raise RuntimeError(
                    "No valid screenshot. Check the selected page and tool permissions."
                ) from None

    def acquire(self, root: Path, folder: Path, timeout: float) -> dict:
        data, width, height = self._frame(root, folder, timeout)
        if width * height > 16_000_000:
            raise ValueError("Use a screenshot of at most 16 megapixels")
        shot = folder / self.filename
        with shot.open("xb") as output:
            output.write(data)
        return {"name": shot.stem, "width": width, "height": height,
                "screenshot": shot.name}
