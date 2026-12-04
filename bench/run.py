"""Run paired desktop benchmarks on one desktop session."""
import argparse
import json
import math
import os
import platform
import queue
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
CLOCK = time.perf_counter


def command(app):
    if app == "gpui":
        name = "gpui-bench.exe" if os.name == "nt" else "gpui-bench"
        return [str(ROOT / "native/target/release" / name)]
    package = ROOT / "electron/node_modules/electron"
    binary = (package / "path.txt").read_text().strip()
    return [str(package / "dist" / binary), str(ROOT / "electron")]


def process_sample(pid):
    try:
        parent = psutil.Process(pid)
        members = [parent] + parent.children(recursive=True)
    except psutil.NoSuchProcess:
        return None
    total = 0
    times = {}
    for proc in members:
        try:
            total += proc.memory_info().rss
            cpu = proc.cpu_times()
            times[proc.pid] = cpu.user + cpu.system
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return (total / 2**20, times) if total else None


def run(app, output, trial, keyboard, scene):
    row = dict(app=app, scene=scene, trial=trial, key_ms=[], keys_sent=0, diagnostics=[])
    env = dict(os.environ, BENCH_SCENE=scene,
               BENCH_ELECTRON_PROFILE=str(output.resolve().parent / ("bench-profile-" + scene)),
               ELECTRON_NO_ATTACH_CONSOLE="1")
    args = command(app)
    events = queue.Queue()
    start = CLOCK()
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    def read():
        for raw in proc.stdout:
            events.put((CLOCK(), raw.decode(errors="replace").strip()))
        events.put((CLOCK(), None))
    threading.Thread(target=read, daemon=True).start()
    ready = pending = None
    idle, active, cpu_samples = [], [], []
    phase = "startup"
    next_sample = start
    blocked_input = keyboard is None
    try:
        while CLOCK() < start + 45:
            try:
                stamp, line = events.get(timeout=0.01)
            except queue.Empty:
                stamp, line = None, ""
            if line is None:
                break
            if line == "BENCH ready":
                ready = stamp
                row["launch_ms"] = (ready - start) * 1000
                phase = "idle"
            elif line == "BENCH active":
                phase = "active"
            elif line == "BENCH keyframe" and pending is not None:
                row["key_ms"].append((stamp - pending) * 1000)
                pending = None
            elif line == "BENCH frames_done":
                phase = "telemetry"
            elif line.startswith("BENCH gpu "):
                row["gpu"] = json.loads(line.removeprefix("BENCH gpu "))
            elif line.startswith("BENCH result "):
                payload = json.loads(line.removeprefix("BENCH result "))
                frames = payload["frames_ms"]
                if "gpu" in payload:
                    row["gpu"] = payload["gpu"]
                if len(frames) != 120 or not all(math.isfinite(x) and x > 0 for x in frames):
                    raise ValueError("invalid frame intervals")
                row["frames_ms"] = frames
                break
            elif line:
                row["diagnostics"] = (row["diagnostics"] + [line])[-12:]
            now = CLOCK()
            if now >= next_sample and phase in ("active", "idle"):
                sample = process_sample(proc.pid)
                if sample is not None:
                    memory, times = sample
                    if phase == "active":
                        active.append(memory)
                        cpu_samples.append((now, times))
                    if phase == "idle" and 0.3 <= now - ready <= 1.4:
                        idle.append(memory)
                next_sample = now + 0.10
            if phase == "idle" and not blocked_input and pending is None and row["keys_sent"] < 3:
                age = now - ready
                if 1.6 + 0.5 * row["keys_sent"] <= age < 3.6:
                    try:
                        pending = CLOCK()
                        controller, space = keyboard
                        controller.tap(space)
                        row["keys_sent"] += 1
                    except Exception as exc:
                        row["input_error"] = str(exc)
                        blocked_input = True
                        pending = None
        if idle:
            row["idle_rss_mib"] = statistics.median(idle)
        if active:
            row["active_peak_sampled_rss_mib"] = max(active)
        if len(cpu_samples) >= 2:
            first_time, first = cpu_samples[0]
            last_time, last = cpu_samples[-1]
            used = sum(last[pid] - first[pid] for pid in first.keys() & last.keys())
            row["active_cpu_pct_one_core"] = used * 100 / (last_time - first_time)
        if "frames_ms" not in row or ready is None:
            row["error"] = f"incomplete benchmark (exit={proc.poll()}, phase={phase})"
    finally:
        if proc.poll() is None:
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                parent = psutil.Process(proc.pid)
                for member in parent.children(recursive=True) + [parent]:
                    try:
                        member.kill()
                    except psutil.NoSuchProcess:
                        pass
                proc.wait(timeout=5)
    return row


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--trials", type=int, default=7)
    cli.add_argument("--scenes", nargs="+", choices=["baseline", "dashboard"], default=["baseline", "dashboard"])
    opts = cli.parse_args()
    opts.output.mkdir(exist_ok=True, parents=True)
    try:
        from pynput.keyboard import Controller, Key
        keyboard = (Controller(), Key.space)
    except Exception as exc:
        print("Input unavailable:", exc, flush=True)
        keyboard = None
    rows = []
    disabled = {}
    for trial in range(1, opts.trials + 1):
        for scene in opts.scenes:
            order = ["gpui", "electron"] if trial % 2 else ["electron", "gpui"]
            for app in order:
                if (app, scene) in disabled:
                    continue
                try:
                    row = run(app, opts.output, trial, keyboard, scene)
                except Exception as exc:
                    row = dict(app=app, scene=scene, trial=trial, error=repr(exc))
                rows.append(row)
                print({k: v for k, v in row.items() if k != "frames_ms"}, flush=True)
                if "error" in row and (trial >= 2 or "FileNotFoundError" in row["error"]):
                    disabled[app, scene] = row["error"]
                record = dict(os=platform.platform(), arch=platform.machine(), trials=rows)
                (opts.output / "samples.json").write_text(json.dumps(record, indent=2))
    return int(any("error" in r for r in rows))


if __name__ == "__main__":
    sys.exit(main())
