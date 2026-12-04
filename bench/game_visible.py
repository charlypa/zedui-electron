"""Count desktop-observed ball updates during separate Brick Breaker replays on Linux/X11 or macOS."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import queue
import statistics
import subprocess
import tempfile
import threading
import time

import mss
import numpy as np
import sys

if sys.platform != "darwin":
    from Xlib import X, display, error

from game import EXPECTED_STATE, game_command, game_env
from run import CLOCK
from visual import stop

# The only other objects of the ball's color are at y=106..123. The replay ball
# stays below these bricks. Reject every image lacking one circle-shaped gold blob.
TOP = 130


def client_origin(conn, pid):
    if sys.platform == "darwin":
        import Quartz
        windows = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0) or []
        for item in windows:
            if int(item.get(Quartz.kCGWindowOwnerPID, 0)) != pid or int(item.get(Quartz.kCGWindowLayer, -1)) != 0:
                continue
            box = item[Quartz.kCGWindowBounds]
            if round(box["Width"]) == 640 and 480 <= box["Height"] <= 540:
                return round(box["X"]), round(box["Y"] + box["Height"] - 480)
        return None
    root = conn.screen().root
    ids = root.get_full_property(conn.intern_atom("_NET_CLIENT_LIST"), X.AnyPropertyType)
    if not ids:
        return None
    for wid in ids.value:
        window = conn.create_resource_object("window", int(wid))
        try:
            owner = window.get_full_property(conn.intern_atom("_NET_WM_PID"), X.AnyPropertyType)
            if owner is None or int(owner.value[0]) != pid:
                continue
            title = window.get_full_property(conn.intern_atom("_NET_WM_NAME"), X.AnyPropertyType)
            net_name = bytes(title.value).decode(errors="replace") if title else ""
            if "Brick Breaker" not in (net_name, window.get_wm_name()):
                continue
            geom = window.get_geometry()
            if (geom.width, geom.height) != (640, 480):
                continue
            origin = root.translate_coords(window, 0, 0)
            return origin.x, origin.y
        except error.XError:
            continue
    return None


def ball(frame, gold):
    pixels = np.frombuffer(frame.raw, dtype="<u4").reshape(frame.height, frame.width)
    ys, xs = np.nonzero((pixels & 0xffffff) == gold)
    if not 48 <= xs.size <= 145:
        return None
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    if not (7 <= x1 - x0 <= 13 and 7 <= y1 - y0 <= 13):
        return None
    # Centers in half-pixel units keep the calculation exact.
    return x0 + x1, 2 * TOP + y0 + y1


def percentile(values, p):
    return sorted(values)[math.ceil(len(values) * p) - 1]


def summary(samples, marks):
    start, done = marks["active"], marks["done"]
    # Capture must both begin and end inside the measured marker window.
    active = [(a, b, pos) for a, b, pos in samples if a >= start and b <= done]
    if len(active) < 2 or done <= start:
        raise ValueError("insufficient captures during active interval")
    gaps = [(right[1] - left[1]) * 1000 for left, right in zip(active, active[1:])]
    capture = [(b - a) * 1000 for a, b, _ in active]
    observations = [(b - start, pos) for _, b, pos in active if pos is not None]
    if len(observations) < len(active) * .95:
        raise ValueError(f"ball missing from too many captures: {len(observations)} of {len(active)}")
    transitions = [(t, pos) for (_, previous), (t, pos) in zip(observations, observations[1:])
                   if pos != previous]
    if len(transitions) < 10:
        raise ValueError(f"only {len(transitions)} changed positions found")
    duration = done - start
    movement_gaps = [(r[0] - l[0]) * 1000 for l, r in zip(transitions, transitions[1:])]
    return {
        "active_wall_s": round(duration, 6), "captures": len(active),
        "captures_with_ball": len(observations), "observed_transitions": len(transitions),
        "observed_updates_per_s": round(len(transitions) / duration, 3),
        "poll_interval_median_ms": round(statistics.median(gaps), 3),
        "poll_interval_p95_ms": round(percentile(gaps, .95), 3),
        "poll_interval_max_ms": round(max(gaps), 3),
        "poll_gaps_above_16_7_ms": sum(ms > 16.7 for ms in gaps),
        "grab_median_ms": round(statistics.median(capture), 3),
        "grab_p95_ms": round(percentile(capture, .95), 3),
        "observed_change_interval_median_ms": round(statistics.median(movement_gaps), 3),
        "observed_change_interval_p95_ms": round(percentile(movement_gaps, .95), 3),
        "first_detected_ms": round(observations[0][0] * 1000, 3),
        "last_detected_to_end_ms": round((duration - observations[-1][0]) * 1000, 3),
        "ordered_observed_positions_sha256": hashlib.sha256(
            np.array([pos for _, pos in transitions], dtype="<i2").tobytes()).hexdigest(),
    }


def observe(app, trial, profile, hz, conn, screen):
    proc = subprocess.Popen(game_command(app), env=game_env(profile), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT)
    events = queue.Queue()
    marks = {}
    payload = None
    diagnostics = []

    def read():
        for raw in proc.stdout:
            stamp = CLOCK()
            line = raw.decode(errors="replace").strip()
            if line.startswith("GAME "):
                events.put((stamp, line[5:]))
            elif line:
                diagnostics.append(line)
                del diagnostics[:-8]
        events.put((CLOCK(), None))

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    origin = gold = region = None
    samples = []
    deadline, next_poll = CLOCK() + 45, CLOCK()
    try:
        while CLOCK() < deadline and payload is None:
            while True:
                try:
                    stamp, mark = events.get_nowait()
                except queue.Empty:
                    break
                if mark is None:
                    if payload is None:
                        raise RuntimeError(f"app exited without result: {diagnostics}")
                elif mark.startswith("result "):
                    payload = json.loads(mark[7:])
                elif mark in {"ready", "active", "done"}:
                    marks[mark] = stamp
            if "done" in marks:
                time.sleep(.002)
                continue
            if origin is None and "ready" in marks:
                origin = client_origin(conn, proc.pid)
            if origin and gold is None:
                calibration = screen.grab({"left": origin[0] + 320, "top": origin[1] + 365,
                                           "width": 1, "height": 1})
                b, g, r = calibration.raw[:3]
                if r >= 215 and g >= 155 and b < 100 and r > g:
                    gold = r * 65536 + g * 256 + b
                    region = {"left": origin[0], "top": origin[1] + TOP,
                              "width": 640, "height": 480 - TOP}
                elif "active" in marks:
                    raise ValueError("could not calibrate initial visible ball in the PID-owned window")
            if region:
                before = CLOCK()
                frame = screen.grab(region)
                after = CLOCK()
                samples.append((before, after, ball(frame, gold)))
            next_poll = max(next_poll + 1 / hz, CLOCK())
            time.sleep(max(0., next_poll - CLOCK()))
        if payload is None or set(marks) != {"ready", "active", "done"} or not origin:
            raise ValueError(f"incomplete visible replay: {list(marks)} {diagnostics}")
        intervals = payload["frames_ms"]
        if len(intervals) != 360 or not all(math.isfinite(ms) and ms > 0 for ms in intervals):
            raise ValueError("invalid frame series")
        if payload["state"] != EXPECTED_STATE:
            raise ValueError("unexpected simulation state")
        if abs(sum(intervals) / 1000 - (marks["done"] - marks["active"])) > .4:
            raise ValueError("game callback intervals disagree with observer marker duration")
        return dict(app=app, trial=trial, client_origin=origin, observed_rgb=f"{gold:06x}",
                    callback_intervals=len(intervals),
                    callback_hz_instrumented=round(1000 / statistics.mean(intervals), 3),
                    state=payload["state"], **summary(samples, marks))
    finally:
        stop(proc)
        thread.join(timeout=2)
        proc.stdout.close()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, required=True, help="Path to output JSON")
    cli.add_argument("--trials", type=int, default=3)
    cli.add_argument("--hz", type=int, default=180)
    opts = cli.parse_args()
    if opts.trials < 1 or not 60 <= opts.hz <= 500:
        cli.error("Use at least one pair and a polling target from 60 to 500 Hz.")
    opts.output.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "system": platform.platform(), "display": os.getenv("DISPLAY"), "target_poll_hz": opts.hz,
        "source": "MSS desktop capture of the PID- and geometry-verified 640x480 game client",
        "method": "Poll the playfield below y=130. Locate the solid gold ball interior by calibrated color, area and bounding box. Count successive center changes between GAME active and GAME done. Divide by marker wall time.",
        "scope": "Instrumented desktop observations; sampling, compositing and window teardown can hide transitions. Observed updates/s is a lower-bound estimate, independent of physical monitor scanout.",
        "trials": [],
    }
    conn = None if sys.platform == "darwin" else display.Display()
    expected = None
    try:
        with mss.mss() as screen, tempfile.TemporaryDirectory(prefix="visible-game-") as tmp:
            for trial in range(1, opts.trials + 1):
                order = ("gpui", "electron") if trial % 2 else ("electron", "gpui")
                for app in order:
                    row = observe(app, trial, Path(tmp) / "profile", opts.hz, conn, screen)
                    if expected is not None and row["state"] != expected:
                        raise ValueError("game replay terminal states differ")
                    expected = row["state"]
                    record["trials"].append(row)
                    print(f"{app} {trial}: {row['observed_transitions']} visible changes, "
                          f"{row['observed_updates_per_s']} updates/s, poll P95 "
                          f"{row['poll_interval_p95_ms']} ms", flush=True)
        record["medians"] = {}
        for app in ("gpui", "electron"):
            rows = [r for r in record["trials"] if r["app"] == app]
            record["medians"][app] = {k: round(statistics.median(r[k] for r in rows), 3)
                                      for k in ("observed_transitions", "observed_updates_per_s",
                                                "callback_hz_instrumented", "poll_interval_p95_ms")}
    finally:
        if conn is not None:
            conn.close()
        opts.output.write_text(json.dumps(record, indent=2) + "\n")


if __name__ == "__main__":
    main()
