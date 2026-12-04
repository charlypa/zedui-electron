"""Record a maximized Brick Breaker replay with FPS drawn by the game."""
import argparse
import json
import math
import os
from pathlib import Path
import platform
import queue
import statistics
import subprocess
import sys
import tempfile
import threading
import time

import imageio_ffmpeg as ffmpeg
import mss
import numpy as np

from game import EXPECTED_STATE, game_command, game_env
from run import CLOCK, process_sample
from visual import stop

FPS = 30


def encoder(path, width, height, pixels):
    writer = ffmpeg.write_frames(str(path), (width, height), fps=FPS, pix_fmt_in=pixels,
                                 codec="libx264", quality=None, macro_block_size=1,
                                 output_params=["-preset", "veryfast", "-crf", "17",
                                                "-threads", "2", "-movflags", "+faststart"])
    writer.send(None)
    return writer


def game_visible(bgra):
    # Detect the game's brick rows in vertical order. Sample inside the full desktop.
    image = bgra[::8, ::8, :3].astype(np.int16)
    rows = []
    for color in [(113, 113, 248), (60, 146, 251), (191, 212, 45), (250, 165, 96)]:
        match = np.max(np.abs(image - color), axis=2) <= 10
        counts = match.sum(axis=1)
        if counts.max() < 24:
            return False
        row = int(np.argmax(counts))
        if len(rows) == 0:
            xs = np.flatnonzero(match[row])
            expected_board_width = min(image.shape[1], image.shape[0] * 4 / 3)
            if xs[-1] - xs[0] < expected_board_width * .74:
                return False
        rows.append(row)
    return all(a < b for a, b in zip(rows, rows[1:]))


def maximize_mapped_x11_window(pid):
    # A window manager can ignore GPUI's initial maximize request before it maps the window.
    from Xlib import X, display
    from Xlib.protocol import event

    conn = display.Display()
    try:
        root = conn.screen().root
        clients = root.get_full_property(conn.intern_atom("_NET_CLIENT_LIST"), X.AnyPropertyType)
        for wid in clients.value if clients else []:
            window = conn.create_resource_object("window", int(wid))
            owner = window.get_full_property(conn.intern_atom("_NET_WM_PID"), X.AnyPropertyType)
            if owner is None or owner.value[0] != pid:
                continue
            request = event.ClientMessage(window=window, client_type=conn.intern_atom("_NET_WM_STATE"),
                data=(32, [1, conn.intern_atom("_NET_WM_STATE_MAXIMIZED_VERT"),
                           conn.intern_atom("_NET_WM_STATE_MAXIMIZED_HORZ"), 1, 0]))
            root.send_event(request, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
            conn.sync()
    finally:
        conn.close()


def read_events(proc, events):
    for raw in proc.stdout:
        stamp = CLOCK()
        line = raw.decode(errors="replace").strip()
        if line.startswith("GAME "):
            events.put((stamp, line[5:]))


def capture(app, profile, temp, meta):
    args, env = game_command(app), game_env(profile)
    env["BENCH_GAME_RECORDING"] = "1"
    events = queue.Queue()
    proc = reader = None
    samples = meta["samples"] = []
    marks = meta["events_s"] = {}
    payload = previous_sample = previous_frame = exited = None
    last_game_frame = None
    written = captures = visible = 0
    with mss.mss() as screen:
        monitor = screen.monitors[1]
        shot = screen.grab(monitor)
        w, h = shot.size
        # Replicate a final pixel if necessary to preserve an odd-sized monitor in H.264.
        out_w, out_h = w + w % 2, h + h % 2
        meta.update(desktop_size=[w, h], raw_size=[out_w, out_h])
        writer = encoder(temp, out_w, out_h, "bgra")
        start = CLOCK()
        sample_due = start
        try:
            while CLOCK() - start < 85:
                time.sleep(max(0, start + written / FPS - CLOCK()))
                frame = np.asarray(screen.grab(monitor))
                now = CLOCK()
                elapsed = now - start
                if proc is None and elapsed >= .50:
                    marks["launch"] = CLOCK() - start
                    proc = subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                    reader = threading.Thread(target=read_events, args=(proc, events), daemon=True)
                    reader.start()
                while not events.empty():
                    stamp, text = events.get_nowait()
                    tag, _, data = text.partition(" ")
                    if tag in ("ready", "active", "done", "result"):
                        marks[tag] = stamp - start
                    if tag == "ready" and sys.platform.startswith("linux") and app == "gpui":
                        maximize_mapped_x11_window(proc.pid)
                    if tag == "result":
                        payload = json.loads(data)
                playing = "active" in marks and "done" not in marks
                visibly_playing = playing and game_visible(frame)
                if playing and not visible and not meta.get("diagnostic_frame"):
                    from PIL import Image
                    preview = temp.with_name(f"{app}-layout.png")
                    Image.fromarray(frame[:, :, [2, 1, 0]]).save(preview)
                    meta["diagnostic_frame"] = preview.name
                if visibly_playing:
                    visible += 1
                if proc and proc.poll() is None and now >= sample_due:
                    sample = process_sample(proc.pid)
                    if sample:
                        rss, cpu = sample
                        stamp = CLOCK()
                        pct = None
                        if previous_sample:
                            before, old = previous_sample
                            used = sum(cpu[pid] - old[pid] for pid in cpu.keys() & old.keys())
                            pct = max(0, 100 * used / (stamp - before))
                        samples.append(dict(t_s=stamp - start, rss_mib=rss, cpu_pct_one_core=pct))
                        previous_sample = stamp, cpu
                    sample_due = now + .25
                if out_w != w or out_h != h:
                    frame = np.pad(frame, ((0, out_h-h), (0, out_w-w), (0, 0)), mode="edge")
                slot = int(elapsed * FPS)
                while previous_frame is not None and written < slot:
                    writer.send(previous_frame)
                    written += 1
                if visibly_playing:
                    last_game_frame = np.ascontiguousarray(frame).tobytes()
                if "done" in marks and last_game_frame is not None:
                    # Hold the last verified board under the final callback summary as the app exits.
                    previous_frame = last_game_frame
                elif visibly_playing:
                    previous_frame = last_game_frame
                else:
                    previous_frame = np.ascontiguousarray(frame).tobytes()
                writer.send(previous_frame)
                written += 1
                captures += 1
                if proc and proc.poll() is not None:
                    if exited is None:
                        exited = now
                    if now - exited >= .65:
                        break
        finally:
            if proc:
                stop(proc)
            if reader:
                reader.join(timeout=2)
                proc.stdout.close()
            writer.close()
    meta.update(captured_frames=captures, video_frames=written, repeated_frames=written-captures,
                duration_s=written/FPS, visible_playing_captures=visible,
                end_card="Last observed game image held after GAME done")
    if (not payload or set(marks) != {"launch", "ready", "active", "done", "result"}
            or payload.get("state") != EXPECTED_STATE or visible < 3 or not samples):
        raise ValueError(f"game recording failed replay/visibility validation: {marks}, visible={visible}")
    frames = payload["frames_ms"]
    if len(frames) != 360 or not all(math.isfinite(x) and x > 0 for x in frames):
        raise ValueError("game supplied invalid animation frame intervals")
    if abs(sum(frames) / 1000 - (marks["done"] - marks["active"])) > .5:
        raise ValueError("callback intervals disagree with animation marker duration")
    meta.update(state=payload["state"], gpu=payload.get("gpu"), frames_ms=frames,
                mean_callbacks_per_second=1000 / statistics.mean(frames))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, required=True)
    opts = cli.parse_args()
    if os.environ.get("BENCH_DEDICATED_DESKTOP") != "1":
        cli.error("Full-screen recording requires BENCH_DEDICATED_DESKTOP=1 on a dedicated desktop.")
    opts.output.mkdir(parents=True, exist_ok=True)
    failed = False
    with tempfile.TemporaryDirectory(prefix="brick-breaker-film-") as dirname:
        root = Path(dirname)
        for app in ("gpui", "electron"):
            meta = dict(app=app, system=platform.platform())
            temp = opts.output / (app + ".partial.mp4")
            try:
                capture(app, root / "profile", temp, meta)
                meta.update(video_size=meta["raw_size"], capture_fps=FPS, fps_source="Drawn live by the maximized game")
                dest = opts.output / (app + ".mp4")
                temp.replace(dest)
                meta["validated_video"] = dest.name
            except Exception as exc:
                meta["error"] = repr(exc)
                failed = True
            finally:
                temp.unlink(missing_ok=True)
                (opts.output / (app + ".json")).write_text(json.dumps(meta, indent=2), encoding="utf-8")
                print(app, meta.get("validated_video") or meta.get("error"), flush=True)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
