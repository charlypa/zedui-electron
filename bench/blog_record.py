"""Capture only dashboard content with synchronized process-tree and animation telemetry."""
import argparse
import json
import os
import platform
import queue
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import imageio_ffmpeg
import mss
import numpy as np
from pynput.keyboard import Controller, Key

from record import dashboard_band
from run import CLOCK, command, process_sample
from visual import stop

FPS = 30
WIDTH, HEIGHT = 944, 624
SIDEBAR = (57, 44, 32)  # BGR on mss surfaces
BACKGROUND = (43, 33, 25)


def near(pixel, color):
    return np.max(np.abs(pixel[..., :3].astype(np.int16) - color), axis=-1) <= 6


def app_crop(frame, band, geometry):
    """Locate our known dashboard in the transient screen image, fail closed on mismatch."""
    if band is None:
        return None, geometry
    if geometry is None:
        # The first selected data row is 24 logical pixels tall; the window is centered.
        scale = max(1, round((band[1] - band[0]) / 24))
        left = (frame.shape[1] - 960 * scale) // 2
        if left < 0:
            return None, None
        column = near(frame[:, left + 8 * scale], SIDEBAR)
        edges = np.diff(np.r_[False, column, False].astype(int))
        runs = list(zip(np.where(edges == 1)[0], np.where(edges == -1)[0]))
        for top, bottom in runs:
            if bottom - top >= (HEIGHT + 4) * scale and 110 <= (band[0] - top) / scale <= 635:
                geometry = (left + 8 * scale, int(top) + 4 * scale, scale)
                break
    if geometry is None:
        return None, None
    x, y, scale = geometry
    crop = frame[y:y + HEIGHT * scale:scale, x:x + WIDTH * scale:scale]
    if crop.shape != (HEIGHT, WIDTH, 4):
        return None, geometry
    # Sidebar inset and right gutter have fixed colors for their entire height.
    # Detect movement, occlusion, a closing window or a scale mismatch each frame.
    if not near(crop[:, 1], SIDEBAR).all() or not near(crop[:, -2], BACKGROUND).all():
        return None, geometry
    if not near(crop[76, 444], (72, 56, 40)) or not near(crop[8, 444], BACKGROUND):
        return None, geometry
    return np.ascontiguousarray(crop).tobytes(), geometry


def read_markers(proc, events):
    for raw in proc.stdout:
        stamp = CLOCK()
        line = raw.decode(errors="replace").strip()
        if line.startswith("BENCH "):
            events.put((stamp, line[6:]))


def sample_tree(proc, start, samples):
    previous = None
    while proc.poll() is None:
        sample = process_sample(proc.pid)
        now = CLOCK()
        if sample is not None:
            memory, times = sample
            cpu = None
            if previous is not None:
                previous_time, previous_times = previous
                used = sum(times[pid] - previous_times[pid] for pid in times.keys() & previous_times)
                cpu = max(0, used * 100 / (now - previous_time))
            samples.append(dict(t_s=now - start, rss_mib=memory, cpu_pct_one_core=cpu))
            previous = now, times
        time.sleep(0.25)


def record(app, output, meta):
    args = command(app)
    env = dict(os.environ, BENCH_SCENE="dashboard", ELECTRON_NO_ATTACH_CONSOLE="1",
               BENCH_ELECTRON_PROFILE=str(output.resolve().parents[1] / "bench-profile-blog"))
    keyboard = Controller()
    target = output / (app + ".partial.mp4")
    events = queue.Queue()
    markers = meta["markers_s"] = {}
    keys = meta["key_sent_s"] = []
    samples = meta["timeline"] = []
    meta.update(content_rect=[0, 0, WIDTH, HEIGHT], target_fps=FPS, video_size=[WIDTH, HEIGHT],
                privacy_masked=True, clock_origin="seconds from start of captured video",
                callback_alignment="measured callback intervals, anchored to end marker receipt")
    neutral = np.full((HEIGHT, WIDTH, 4), (28, 23, 20, 255), dtype=np.uint8).tobytes()
    proc = sampler = reader = None
    ready = exit_time = geometry = intervals = None
    idle, active = set(), set()
    previous = neutral
    captured = written = visible = 0
    desktop = os.environ.get("BENCH_DEDICATED_DESKTOP") == "1"
    with mss.mss() as screen:
        monitor = screen.monitors[1]
        size = (monitor['width'], monitor['height']) if desktop else (WIDTH, HEIGHT)
        if desktop:
            meta.update(privacy_masked=False, dedicated_desktop=True, video_size=list(size),
                        content_rect=[0, 0, *size])
            previous = bytes(size[0] * size[1] * 4)
        encoder = imageio_ffmpeg.write_frames(
            str(target), size, fps=FPS, pix_fmt_in="bgra", pix_fmt_out="yuv420p",
            codec="libx264", quality=None, macro_block_size=1,
            output_params=["-preset", "veryfast", "-crf", "17", "-threads", "2",
                           "-movflags", "+faststart"])
        try:
            encoder.send(None)
            meta["capture_start_utc"] = datetime.now(timezone.utc).isoformat()
            start = CLOCK()
            while CLOCK() - start < 45:
                time.sleep(max(0, start + written / FPS - CLOCK()))
                # Full-screen capture is an explicit mode for isolated benchmark desktops.
                frame = np.asarray(screen.grab(monitor))
                now = CLOCK()
                elapsed = now - start
                if proc is None and elapsed >= 0.4:
                    meta["launch_s"] = CLOCK() - start
                    proc = subprocess.Popen(args, env=env, stdout=subprocess.PIPE,
                                            stderr=subprocess.STDOUT)
                    reader = threading.Thread(target=read_markers, args=(proc, events), daemon=True)
                    reader.start()
                    sampler = threading.Thread(target=sample_tree, args=(proc, start, samples),
                                               daemon=True)
                    sampler.start()
                while not events.empty():
                    stamp, marker = events.get_nowait()
                    kind, _, payload = marker.partition(" ")
                    markers.setdefault(kind, []).append(stamp - start)
                    if kind == "ready":
                        ready = stamp
                    if kind == "result":
                        intervals = json.loads(payload)["frames_ms"]
                band = dashboard_band(frame) if proc and proc.poll() is None else None
                content, geometry = app_crop(frame, band, geometry)
                if content is not None:
                    visible += 1
                    meta.setdefault("first_dashboard_s", elapsed)
                    (active if "active" in markers else idle).add(band[0])
                    if ready and "active" not in markers and len(keys) < 2 and now - ready >= 0.8 + len(keys):
                        keys.append(CLOCK() - start)
                        keyboard.tap(Key.space)
                slot = int(elapsed * FPS)
                while written < slot:
                    encoder.send(previous)
                    written += 1
                previous = frame.tobytes() if desktop else (content if content is not None else neutral)
                encoder.send(previous)
                written += 1
                captured += 1
                if proc and proc.poll() is not None:
                    if exit_time is None:
                        exit_time = now
                    if now >= exit_time + 0.4:
                        break
            meta.update(elapsed_s=CLOCK() - start, frames_captured=captured, frames_written=written,
                        duplicate_frames=written - captured, validated_content_frames=visible,
                        video_duration_s=written / FPS, idle_selection_y=sorted(idle),
                        animated_selection_y=sorted(active), exit_code=proc.poll() if proc else None,
                        input_visibly_confirmed=len(keys) == 2 and len(markers.get("keyframe", [])) == 2
                        and len(idle) >= 3)
        finally:
            if proc:
                stop(proc)
            for worker in (reader, sampler):
                if worker:
                    worker.join(timeout=1)
            encoder.close()
    if not intervals or len(intervals) != 120 or any(not 0 < ms < 1000 for ms in intervals):
        raise RuntimeError("missing or invalid app-reported callback intervals")
    anchor = "frames_done" if app == "electron" else "gpu"
    end = markers[anchor][0]
    cumulative = np.r_[0.0, np.cumsum(intervals) / 1000.0]
    meta["callback_s"] = (end - cumulative[-1] + cumulative).tolist()
    meta["callback_end_marker"] = anchor
    if (not meta["input_visibly_confirmed"] or len(active) < 2 or not samples
            or meta["exit_code"] != 0 or target.stat().st_size < 1024):
        raise RuntimeError("unable to verify dashboard input, animation and process samples")
    dest = output / (app + ".mp4")
    target.replace(dest)
    meta["validated_video"] = dest.name


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    opts = parser.parse_args()
    output = opts.output / "blog"
    output.mkdir(parents=True, exist_ok=True)
    failed = False
    for app in ("gpui", "electron"):
        meta = dict(app=app, os=platform.platform(), scene="dashboard")
        try:
            record(app, output, meta)
        except Exception as error:
            meta["error"] = repr(error)
            (output / (app + ".partial.mp4")).unlink(missing_ok=True)
            failed = True
        (output / (app + ".json")).write_text(json.dumps(meta, indent=2))
        print(app, meta.get("validated_video") or meta.get("error"), flush=True)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
