"""Record a separate, untimed dashboard run from the runner's desktop."""
import argparse
import ctypes
import json
import os
import platform
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import imageio_ffmpeg
import mss
import numpy as np

from run import CLOCK, command
from visual import selected_band, stop


FPS = 15


def read_events(proc, events):
    for raw in proc.stdout:
        line = raw.decode(errors="replace").strip()
        if line.startswith("BENCH result "):
            # Frames and GPU data are captured in the benchmark's primary artifact.
            line = "BENCH result"
        if not line.startswith("BENCH gpu "):
            events.put((CLOCK(), line))


def dashboard_band(frame):
    center = frame.shape[1] // 2
    return selected_band(frame[:, max(0, center - 64):center + 64])


def record(app, output, meta):
    dest = output / (app + ".mp4")
    temp = output / (app + ".partial.mp4")
    if sys.platform == "darwin":
        quartz = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        quartz.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        if not quartz.CGPreflightScreenCaptureAccess():
            raise RuntimeError("Screen Recording permission unavailable for this capture process")

    keyboard = None
    try:
        from pynput.keyboard import Controller, Key
        keyboard = Controller()
    except Exception as exc:
        meta["input_error"] = repr(exc)

    env = dict(os.environ, BENCH_SCENE="dashboard", ELECTRON_NO_ATTACH_CONSOLE="1",
               BENCH_ELECTRON_PROFILE=str(output.resolve().parents[1] / "bench-profile-video"))
    args = command(app)
    proc = reader = encoder = None
    markers = meta["markers_s"] = {}
    keys = meta["key_sent_s"] = []
    meta["diagnostics"] = []
    events = queue.Queue()
    with mss.mss() as screen:
        monitor = screen.monitors[1]
        first = np.asarray(screen.grab(monitor))
        if dashboard_band(first) is not None:
            raise RuntimeError("dashboard-colored selection already present before process launch")
        height, width = (n // 2 * 2 for n in first.shape[:2])
        meta.update(screen_region=monitor, video_size=[width, height], capture_source="OS desktop")
        written = captured = 0
        previous = None
        idle_bands = set()
        moving_bands = set()
        exit_time = ready = None
        start = CLOCK()
        try:
            encoder = imageio_ffmpeg.write_frames(
                str(temp), (width, height), fps=FPS, pix_fmt_in="bgra", pix_fmt_out="yuv420p",
                codec="libx264", quality=None, macro_block_size=1,
                output_params=["-preset", "veryfast", "-crf", "20", "-threads", "2",
                               "-movflags", "+faststart"])
            encoder.send(None)
            while CLOCK() - start < 45:
                # Index the constant-rate video by elapsed time; repeat the last
                # captured image whenever acquiring/encoding a frame missed a slot.
                time.sleep(max(0, start + written / FPS - CLOCK()))
                frame = np.asarray(screen.grab(monitor))
                now = CLOCK()
                slot = int((now - start) * FPS)
                while previous is not None and written < slot:
                    encoder.send(previous)
                    written += 1
                previous = np.ascontiguousarray(frame[:height, :width]).tobytes()
                encoder.send(previous)
                written += 1
                captured += 1

                if proc is None:
                    if now - start >= 0.40:
                        meta["launch_s"] = CLOCK() - start
                        proc = subprocess.Popen(args, env=env, stdout=subprocess.PIPE,
                                                stderr=subprocess.STDOUT)
                        reader = threading.Thread(target=read_events, args=(proc, events), daemon=True)
                        reader.start()
                    continue
                while not events.empty():
                    stamp, line = events.get_nowait()
                    if line.startswith("BENCH "):
                        kind = line.removeprefix("BENCH ")
                        markers.setdefault(kind, []).append(stamp - start)
                        if kind == "ready":
                            ready = stamp
                    else:
                        meta["diagnostics"].append(line)
                        del meta["diagnostics"][:-10]
                band = dashboard_band(frame)
                if band is not None:
                    meta.setdefault("first_dashboard_s", now - start)
                    if "active" in markers:
                        moving_bands.add(band[0])
                    elif ready:
                        idle_bands.add(band[0])
                if (ready and "active" not in markers and keyboard is not None and len(keys) < 2
                        and band is not None and now - ready >= 0.8 + len(keys)):
                    try:
                        keyboard.tap(Key.space)
                        keys.append(CLOCK() - start)
                    except Exception as exc:
                        meta["input_error"] = repr(exc)
                        keyboard = None
                if proc.poll() is not None:
                    if exit_time is None:
                        exit_time = now
                    if now >= exit_time + 0.35:
                        break
            meta.update(frames_written=written, frames_captured=captured,
                        duplicate_frames=written - captured, video_duration_s=written / FPS,
                        elapsed_s=CLOCK() - start, idle_selection_y=sorted(idle_bands),
                        animated_selection_y=sorted(moving_bands),
                        exit_code=proc.poll() if proc else None)
        finally:
            if proc is not None:
                stop(proc)
            if reader:
                reader.join(timeout=1)
            if encoder:
                encoder.close()
    if temp.stat().st_size <= 1024 or "result" not in markers or len(moving_bands) < 2:
        raise RuntimeError("did not verify a completed dashboard animation with moving selection pixels")
    meta["input_visibly_confirmed"] = bool(keys and "keyframe" in markers and len(idle_bands) > 1)
    temp.replace(dest)
    meta["validated_video"] = dest.name


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--output", type=Path, required=True)
    options = cli.parse_args()
    output = options.output / "video"
    output.mkdir(parents=True, exist_ok=True)
    for app in ("gpui", "electron"):
        meta = dict(app=app, os=platform.platform(), scene="dashboard", target_fps=FPS)
        try:
            record(app, output, meta)
        except Exception as exc:
            meta["error"] = repr(exc)
            (output / (app + ".partial.mp4")).unlink(missing_ok=True)
        (output / (app + ".json")).write_text(json.dumps(meta, indent=2))
        print(app, meta.get("validated_video") or meta.get("error"), flush=True)


if __name__ == "__main__":
    main()
