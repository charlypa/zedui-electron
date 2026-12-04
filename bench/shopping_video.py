"""Record the shopping demo on a dedicated CI desktop. These runs are independent of timing trials."""
import argparse
from collections import Counter
import ctypes
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import threading
import time

import imageio_ffmpeg
import mss
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import psutil
from pynput.keyboard import Controller, Key

from run import CLOCK, process_sample
from shopping import STARTING_LIST, await_event, check_file, launch

FPS = 20


def foreground_pid():
    """Return the process owning the currently active app/window, never infer it from its title."""
    if sys.platform == "win32":
        from ctypes import wintypes
        user = ctypes.windll.user32
        user.GetForegroundWindow.restype = wintypes.HWND
        user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(user.GetForegroundWindow(), ctypes.byref(owner))
        return owner.value
    window = subprocess.run(["xprop", "-root", "_NET_ACTIVE_WINDOW"], capture_output=True,
                            text=True, timeout=2, check=False)
    match = re.search(r"0x[0-9a-fA-F]+", window.stdout)
    if match and int(match[0], 16):
        pid = subprocess.run(["xprop", "-id", match[0], "_NET_WM_PID"], capture_output=True,
                             text=True, timeout=2, check=False)
        match = re.search(r"=\s*(\d+)", pid.stdout)
        if match:
            return int(match[1])
    return 0


def mac_focus(proc, timeout=9):
    """Read the front window from WindowServer; AppKit caches alone can be stale in a CLI."""
    import Quartz
    from AppKit import NSApplicationActivateAllWindows, NSApplicationActivateIgnoringOtherApps
    from AppKit import NSRunningApplication, NSWorkspace
    from Foundation import NSDate, NSRunLoop

    try:
        import ApplicationServices as ax
    except ImportError:
        ax = None
    deadline, next_activation, clicked = CLOCK() + timeout, 0, False
    last = {}
    while CLOCK() < deadline and proc.poll() is None:
        # NSRunningApplication properties change only when the main run loop turns.
        NSRunLoop.mainRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(.06))
        owners = {proc.pid, *(p.pid for p in psutil.Process(proc.pid).children(recursive=True))}
        options = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        windows = Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID) or []
        normal = [w for w in windows if int(w.get(Quartz.kCGWindowLayer, -1)) == 0
                  and float(w.get(Quartz.kCGWindowAlpha, 1)) > 0
                  and w.get(Quartz.kCGWindowBounds, {}).get("Width", 0) > 1
                  and w.get(Quartz.kCGWindowBounds, {}).get("Height", 0) > 1]
        top = normal[0] if normal else {}
        owner = int(top.get(Quartz.kCGWindowOwnerPID, 0))
        title = str(top.get(Quartz.kCGWindowName, "") or "")
        bounds = top.get(Quartz.kCGWindowBounds, {})
        ax_pid = 0
        if ax:
            try:
                error, focused = ax.AXUIElementCopyAttributeValue(
                    ax.AXUIElementCreateSystemWide(), ax.kAXFocusedApplicationAttribute, None)
                if error == 0:
                    error, pid = ax.AXUIElementGetPid(focused, None)
                    ax_pid = int(pid) if error == 0 else 0
            except (AttributeError, TypeError):
                pass
        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        workspace_pid = int(front.processIdentifier()) if front else 0
        last = {"quartz_front_pid": owner, "workspace_pid": workspace_pid, "ax_focused_pid": ax_pid,
                "window_id": int(top.get(Quartz.kCGWindowNumber, 0)), "window_title": title,
                "activation_requested": next_activation > 0, "titlebar_clicked": clicked}
        # A genuine app window may have its title redacted by WindowServer. In that
        # case corroborate the owner using an independent keyboard-focus source.
        named_window = title == "Shopping list"
        shopping_window = named_window or (not title and abs(float(bounds.get("Width", 0)) - 560) <= 20
                                          and abs(float(bounds.get("Height", 0)) - 620) <= 65)
        has_focus = ax_pid in owners or workspace_pid in owners
        if owner in owners and (named_window or not title) and has_focus:
            return owner, last
        if owner in owners and shopping_window and clicked and not ax_pid:
            # The top normal window was explicitly activated by its title bar. Its
            # launch-owned PID and window identity are reread after the click.
            return owner, last
        if CLOCK() >= next_activation:
            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(proc.pid)
            if app:
                app.activateWithOptions_(NSApplicationActivateAllWindows |
                                         NSApplicationActivateIgnoringOtherApps)
            next_activation = CLOCK() + .8
        if owner in owners and shopping_window and not clicked and bounds.get("Height", 0) > 32:
            point = (float(bounds["X"]) + float(bounds["Width"]) / 2, float(bounds["Y"]) + 12)
            for kind in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
                event = Quartz.CGEventCreateMouseEvent(None, kind, point, Quartz.kCGMouseButtonLeft)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
            clicked = True
        time.sleep(.06)
    raise RuntimeError(f"shopping process {proc.pid} lacks verified macOS foreground window: {last}")


def require_focus(proc, timeout=5):
    if sys.platform == "darwin":
        return mac_focus(proc)
    deadline = CLOCK() + timeout
    while CLOCK() < deadline and proc.poll() is None:
        front = foreground_pid()
        if front == proc.pid or front in {p.pid for p in psutil.Process(proc.pid).children(recursive=True)}:
            return front, {}
        time.sleep(.08)
    raise RuntimeError(f"shopping process {proc.pid} lacks verified OS foreground focus")


def footer_font(size):
    candidates = ["/System/Library/Fonts/Supplemental/Arial.ttf",
                  str(Path(os.getenv("SystemRoot", "C:/Windows")) / "Fonts" / "segoeui.ttf"),
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    for path in candidates:
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def has_list_colors(frame):
    # Both UIs use these two large surfaces. A black, locked or hidden app fails this check.
    rgb = np.asarray(frame)[::8, ::8, :3].astype(np.int16)
    def matches(color):
        return np.sum(np.max(np.abs(rgb - color), axis=2) < 10)
    return matches((247, 246, 239)) >= 80 and matches((224, 239, 231)) >= 40


class Recorder:
    def __init__(self, app, path):
        self.app = app
        self.path = path
        self.state = ("Desktop", None)
        self.started = threading.Event()
        self.stopped = threading.Event()
        self.visible = Counter()
        self.error = None
        self.info = {}
        self.worker = threading.Thread(target=self.capture, daemon=True)

    def capture(self):
        try:
            with mss.mss() as screen:
                monitor = screen.monitors[1]
                first = screen.grab(monitor)
                w, h = first.size
                footer = max(48, min(80, round(w * .046)))
                out_w, out_h = w + w % 2, h + footer + (h + footer) % 2
                font = footer_font(max(18, min(30, int(footer * .42))))
                self.info.update(desktop_size=[w, h], video_size=[out_w, out_h], fps=FPS,
                                 capture="Full primary monitor with text below the desktop")
                encoder = imageio_ffmpeg.write_frames(
                    str(self.path), (out_w, out_h), fps=FPS, pix_fmt_in="rgb24", pix_fmt_out="yuv420p",
                    codec="libx264", quality=None, macro_block_size=1, output_params=[
                        "-preset", "veryfast", "-crf", "17", "-threads", "2", "-movflags", "+faststart"])
                encoder.send(None)
                previous = None
                written = captures = 0
                sample_due, rss = 0, None
                last_pid = None
                self.start = CLOCK()
                self.started.set()
                try:
                    while not self.stopped.is_set():
                        time.sleep(max(0, self.start + written / FPS - CLOCK()))
                        shot = screen.grab(monitor)
                        stamp = CLOCK()
                        status, pid = self.state
                        image = Image.frombytes("RGB", (w, h), shot.bgra, "raw", "BGRX")
                        if has_list_colors(image):
                            self.visible[status] += 1
                        if pid != last_pid:
                            rss, sample_due, last_pid = None, 0, pid
                        if pid and stamp >= sample_due:
                            sample = process_sample(pid)
                            rss = sample[0] if sample else None
                            sample_due = stamp + .30
                        canvas = Image.new("RGB", (out_w, out_h), "#142625")
                        canvas.paste(image, (0, 0))
                        draw = ImageDraw.Draw(canvas)
                        y = h + footer // 2
                        draw.text((18, y), self.app + "   /   " + status, font=font,
                                  fill="#f4f8ed", anchor="lm")
                        if rss is not None:
                            draw.text((out_w - 18, y), f"Process-tree RSS  {rss:.0f} MiB",
                                      font=font, fill="#a5ddcb", anchor="rm")
                        slot = int((stamp - self.start) * FPS)
                        while previous is not None and written < slot:
                            encoder.send(previous)
                            written += 1
                        previous = canvas.tobytes()
                        encoder.send(previous)
                        written += 1
                        captures += 1
                finally:
                    encoder.close()
                    self.info.update(frames=written, captured_frames=captures,
                                     repeated_frames=written-captures, duration_s=written/FPS,
                                     screens_with_list_colors=dict(self.visible))
        except Exception as e:
            self.error = e
            self.started.set()

    def hold(self, status, pid, seconds, expect_list=False):
        self.state = status, pid
        time.sleep(seconds)
        if expect_list:
            deadline = CLOCK() + 4
            while self.visible[status] < 2 and CLOCK() < deadline and self.error is None:
                time.sleep(.08)
        if self.error:
            raise self.error
        if expect_list and self.visible[status] < 2:
            raise RuntimeError(f"could not see shopping list while recording {status!r}")

    def __enter__(self):
        self.worker.start()
        if not self.started.wait(15):
            self.stopped.set()
            raise RuntimeError("screen recorder did not start")
        if self.error:
            raise self.error
        return self

    def __exit__(self, exc_type, _, __):
        self.stopped.set()
        self.worker.join(15)
        if exc_type is None:
            if self.worker.is_alive():
                raise RuntimeError("screen recorder did not terminate")
            if self.error:
                raise self.error


def record_demo(app, output, root):
    fixture = root / f"{app}.json"
    fixture.write_text(json.dumps(STARTING_LIST), encoding="utf-8")
    profile = root / "electron-profile"
    target = output / f"{app}.mp4"
    temp = output / f"{app}.partial.mp4"
    recorder = Recorder("GPUI" if app == "gpui" else "Electron", temp)
    keyboard = Controller()
    result = {"app": app, "system": platform.platform(), "focus_checks": [], "events_s": {}}

    def event(name, stamp):
        result["events_s"][name] = round(stamp - recorder.start, 6)

    def focus(proc):
        pid, evidence = require_focus(proc)
        result["focus_checks"].append({"t_s": round(CLOCK() - recorder.start, 6),
                                       "app_pid": proc.pid, "foreground_pid": pid, **evidence})

    try:
        with recorder:
            recorder.hold("Desktop", None, .55)
            recorder.state = "Opening list", None
            with launch(app, fixture, profile) as (proc, start, events, logs):
                event("launch", start)
                recorder.state = "Opening list", proc.pid
                stamp, _ = await_event(events, logs, ["SHOP ready"])["SHOP ready"]
                event("ready", stamp)
                focus(proc)
                recorder.hold("List opened", proc.pid, 1, True)
                recorder.state = "Typing Bread", proc.pid
                for letter in "Bread":
                    focus(proc)
                    if letter.isupper():
                        with keyboard.pressed(Key.shift):
                            keyboard.tap(letter.lower())
                    else:
                        keyboard.tap(letter)
                    time.sleep(.17)
                recorder.hold("Draft entered", proc.pid, .65, True)
                for key, marker, done, status in [
                        (Key.enter, "SHOP added Bread", False, "Bread added"),
                        (Key.space, "SHOP checked Bread", True, "Bread checked")]:
                    focus(proc)
                    event(f"send_{key.name}", CLOCK())
                    keyboard.tap(key)
                    when, _ = await_event(events, logs, [marker])[marker]
                    event(marker.removeprefix("SHOP "), when)
                    check_file(fixture, done)
                    recorder.hold(status, proc.pid, 1.05, True)
            recorder.hold("Reopening saved list", None, .55)
            with launch(app, fixture, profile, verify=True) as (proc, start, events, logs):
                event("relaunch", start)
                markers = await_event(events, logs, ["SHOP ready", "SHOP list ", "SHOP gpu "])
                restored = json.loads(markers["SHOP list "][1])
                if restored != check_file(fixture, True):
                    raise ValueError("restored list and on-disk checked state differ")
                result.update(restored=restored, gpu=json.loads(markers["SHOP gpu "][1]))
                event("restored", markers["SHOP list "][0])
                focus(proc)
                recorder.hold("Saved list restored", proc.pid, 1.35, True)
        if not temp.is_file() or temp.stat().st_size <= 1024:
            raise RuntimeError("missing captured video")
        temp.replace(target)
        result["video"] = target.name
    except Exception as error:
        result["error"] = repr(error)
        raise
    finally:
        result.update(recorder.info)
        (output / f"{app}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if os.getenv("BENCH_DEDICATED_DESKTOP") != "1":
        parser.error("This recorder needs a dedicated desktop. Set BENCH_DEDICATED_DESKTOP=1 there.")
    args.output.mkdir(parents=True, exist_ok=True)
    failures = []
    with tempfile.TemporaryDirectory(prefix="shopping-film-") as tmp:
        for app in ("gpui", "electron"):
            try:
                record_demo(app, args.output, Path(tmp))
                print(f"Verified {app} shopping recording", flush=True)
            except Exception as e:
                failures.append(app)
                print(f"{app} recording failed: {e}", file=sys.stderr, flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
