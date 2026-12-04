"""Observe first dashboard pixels and the Space-triggered row change on the desktop."""
import argparse
import ctypes
import json
import os
import platform
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

import mss
import numpy as np
import psutil

from run import CLOCK, command


# Both dashboard implementations paint their selected row in this sRGB color.
BGR = np.array([131, 92, 51], dtype=np.int16)


def selected_band(grab):
    # Sample nine columns across the window center. Text may cover a few samples.
    frame = np.asarray(grab)
    columns = np.linspace(0, frame.shape[1] - 1, 9, dtype=int)
    difference = np.abs(frame[:, columns, :3].astype(np.int16) - BGR)
    matching = (difference.max(axis=2) <= 5).sum(axis=1) >= 5
    # Bridge small glyph holes and reject isolated pixels.
    matching = np.convolve(matching.astype(float), np.ones(7), mode="same") >= 4
    edges = np.diff(np.r_[False, matching, False].astype(int))
    bands = [(int(a), int(b)) for a, b in zip(np.where(edges == 1)[0], np.where(edges == -1)[0])
             if 12 <= b - a <= 100]
    return bands[0] if len(bands) == 1 else None


def poll(screen, region, deadline, accept, captures, abort=None):
    previous = None
    while CLOCK() < deadline:
        if abort and abort():
            break
        before = CLOCK()
        grab = screen.grab(region)
        after = CLOCK()
        captures.append((before, after))
        band = selected_band(grab)
        if accept(band):
            return band, after, previous
        previous = before
        time.sleep(0.003)
    raise TimeoutError("expected dashboard row state was not observed")


def stats(captures):
    ends = [after for _, after in captures]
    intervals = [(b - a) * 1000 for a, b in zip(ends, ends[1:])]
    return dict(capture_count=len(ends),
                median_capture_ms=statistics.median((b - a) * 1000 for a, b in captures)
                if captures else None,
                poll_ms=intervals)


def stop(proc):
    if proc.poll() is not None:
        return
    try:
        parent = psutil.Process(proc.pid)
        children = parent.children(recursive=True)
    except psutil.NoSuchProcess:
        return
    for member in children + [parent]:
        try:
            member.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(children + [parent], timeout=2)
    for member in alive:
        try:
            member.kill()
        except psutil.NoSuchProcess:
            pass
    proc.wait(timeout=3)


def measure(app, trial, screen, keyboard, key, output):
    row = dict(app=app, trial=trial)
    startup, response = [], []
    mon = screen.monitors[1]
    region = dict(left=mon["left"] + mon["width"] // 2 - 64,
                  top=mon["top"], width=128, height=mon["height"])
    row["capture_region"] = region
    args = command(app)
    env = dict(os.environ, BENCH_SCENE="dashboard",
               BENCH_ELECTRON_PROFILE=str(output.resolve().parent / "bench-profile-dashboard"),
               ELECTRON_NO_ATTACH_CONSOLE="1")
    # Require a clear desktop before the timed launch, including after process teardown.
    poll(screen, region, CLOCK() + 3, lambda band: band is None, [])
    seen_key = threading.Event()
    active = threading.Event()
    diagnostics = []

    def read_events():
        for raw in proc.stdout:
            line = raw.decode(errors="replace").strip()
            if line == "BENCH keyframe" and not active.is_set():
                seen_key.set()
            elif line == "BENCH active":
                active.set()
            elif not line.startswith("BENCH "):
                diagnostics.append(line)
                del diagnostics[:-4]

    start = CLOCK()
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    reader = threading.Thread(target=read_events, daemon=True)
    reader.start()
    try:
        band, stamp, lower = poll(screen, region, start + 10, lambda b: b is not None,
                                  startup, lambda: proc.poll() is not None or active.is_set())
        row.update(launch_visible_ms=(stamp - start) * 1000,
                   launch_lower_ms=max(0, ((lower or start) - start) * 1000), initial_band_y=band)
        if keyboard is None:
            row["input_error"] = "OS keyboard injection unavailable"
            return row
        # Let the newly mapped window take focus. Reject motion before the injected key.
        time.sleep(0.25)
        if selected_band(screen.grab(region)) != band or active.is_set():
            raise RuntimeError("selection moved before OS input")
        first, end = band
        height = end - first
        key_start = CLOCK()
        keyboard.tap(key)
        shifted, captured, lower = poll(
            screen, region, key_start + 1.5,
            lambda b: b is not None and height * 0.70 <= b[0] - first <= height * 1.45,
            response, lambda: proc.poll() is not None or active.is_set())
        if not seen_key.wait(0.65):
            raise RuntimeError("row moved without confirmed application key handling")
        row.update(key_visible_ms=(captured - key_start) * 1000,
                   key_lower_ms=max(0, ((lower or key_start) - key_start) * 1000), shifted_band_y=shifted)
    except Exception as exc:
        row["error"] = str(exc)
    finally:
        stop(proc)
        reader.join(timeout=1)
        row.update(startup_sampling=stats(startup), input_sampling=stats(response), diagnostics=diagnostics)
    return row


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--trials", type=int, default=3)
    opts = cli.parse_args()
    opts.output.mkdir(parents=True, exist_ok=True)
    record = dict(os=platform.platform(), scene="dashboard", trials=[])
    dest = opts.output / "visual.json"
    try:
        if sys.platform == "darwin":
            quartz = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
            quartz.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
            if not quartz.CGPreflightScreenCaptureAccess():
                raise RuntimeError("macOS Screen Recording permission unavailable for the capture process")
        try:
            from pynput.keyboard import Controller, Key
            keyboard, key = Controller(), Key.space
        except Exception as exc:
            keyboard, key = None, None
            record["input_error"] = repr(exc)
        with mss.mss() as screen:
            for trial in range(1, opts.trials + 1):
                for app in (["gpui", "electron"] if trial % 2 else ["electron", "gpui"]):
                    try:
                        row = measure(app, trial, screen, keyboard, key, opts.output)
                    except Exception as exc:
                        row = dict(app=app, trial=trial, error=repr(exc))
                    record["trials"].append(row)
                    dest.write_text(json.dumps(record, indent=2))
                    print({k: v for k, v in row.items() if not k.endswith("_sampling")}, flush=True)
    except Exception as exc:
        record["error"] = repr(exc)
    dest.write_text(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
