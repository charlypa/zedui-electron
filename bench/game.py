"""Run alternated GPUI/Electron Brick Breaker replays on a desktop session."""
import argparse
import json
import math
import os
import platform
import queue
import statistics
import subprocess
import tempfile
import threading
from collections import deque
from pathlib import Path

from run import CLOCK, ROOT, command, process_sample
from visual import stop


EXPECTED_STATE = dict(steps=420, paddle_x=258, ball_x=321, ball_y=238, vx=3, vy=-4,
                      bricks_hit=3, misses=0, bricks="11111111111111111111111111111111111111110111110011")


def game_command(app):
    if app == "electron":
        return command(app)
    name = "breakout.exe" if os.name == "nt" else "breakout"
    return [os.getenv("BENCH_GAME_BINARY") or str(ROOT / "native/target/release" / name)]


def game_env(profile):
    return dict(os.environ, BENCH_SCENE="breakout", BENCH_GAME="1",
                BENCH_ELECTRON_PROFILE=str(profile), ELECTRON_NO_ATTACH_CONSOLE="1")


def replay(app, trial, profile):
    args = game_command(app)
    env = game_env(profile)
    events = queue.Queue()
    diagnostics = deque(maxlen=8)
    start = CLOCK()
    proc = subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def read():
        for raw in proc.stdout:
            stamp = CLOCK()
            line = raw.decode(errors="replace").strip()
            if line.startswith("GAME "):
                events.put((stamp, line[5:]))
            elif line:
                diagnostics.append(line)
        events.put((CLOCK(), None))

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    samples = []
    marks = {}
    payload = None
    next_sample = start
    try:
        while CLOCK() < start + 80 and payload is None:
            try:
                stamp, line = events.get(timeout=max(0, min(.09, next_sample - CLOCK())))
                if line is None:
                    break
                if line in ("ready", "active", "done"):
                    if line in marks:
                        raise ValueError(f"duplicate game marker: {line}")
                    marks[line] = stamp
                if line.startswith("result "):
                    payload = json.loads(line[7:])
            except queue.Empty:
                pass
            if CLOCK() >= next_sample:
                sample = process_sample(proc.pid)
                if sample is not None:
                    samples.append((CLOCK(), *sample))
                next_sample = CLOCK() + .095
        if not payload or set(marks) != {"ready", "active", "done"}:
            raise RuntimeError(f"{app} replay incomplete: {list(marks)} {list(diagnostics)}")
        intervals = payload["frames_ms"]
        if len(intervals) != 360 or not all(math.isfinite(x) and x > 0 for x in intervals):
            raise ValueError(f"{app} produced invalid frame intervals")
        state = payload["state"]
        if state != EXPECTED_STATE or not payload["gpu"]:
            raise ValueError(f"{app} did not complete the reference replay: {state}")
        playing = [(t,mem,cpu) for t,mem,cpu in samples if marks["active"] <= t <= marks["done"]]
        idle_mem = [mem for t,mem,_ in samples if .3 <= t - marks["ready"] <= 1.25]
        if len(playing) < 5 or len(idle_mem) < 3:
            raise RuntimeError(f"{app} insufficient resource samples")
        begin, _, first = playing[0]
        end, _, last = playing[-1]
        cpu_seconds = sum(last[p] - first[p] for p in first.keys() & last.keys())
        if abs(sum(intervals)/1000 - (marks["done"]-marks["active"])) > .4:
            raise ValueError(f"{app} marker and frame intervals disagree")
        return dict(app=app, trial=trial, frames_ms=intervals, state=state, gpu=payload["gpu"],
                    open_ms=1000*(marks["ready"]-start), game_cpu_pct_one_core=100*cpu_seconds/(end-begin),
                    idle_rss_mib=statistics.median(idle_mem), game_rss_mib=statistics.median(s[1] for s in playing),
                    sampled_peak_rss_mib=max(s[1] for s in playing), resource_samples=len(playing),
                    cpu_window_seconds=end-begin,
                    markers_s={label: t-start for label, t in marks.items()},
                    resource_timeline=[dict(t_s=t-start, rss_mib=mem, cpu_seconds_by_pid=cpu)
                                       for t, mem, cpu in samples])
    finally:
        stop(proc)
        reader.join(timeout=2)
        proc.stdout.close()


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--trials", type=int, default=5)
    opts = cli.parse_args()
    if opts.trials < 1:
        cli.error("at least one paired replay is required")
    opts.output.mkdir(exist_ok=True, parents=True)
    target = opts.output / "game.json"
    expected = None
    record = {"system": platform.platform(), "pairs": opts.trials, "trials": []}
    with tempfile.TemporaryDirectory(prefix="breakout-bench-") as temp:
        for n in range(1, opts.trials+1):
            for app in (["gpui","electron"] if n%2 else ["electron","gpui"]):
                print(f"Starting {app} replay {n}", flush=True)
                row = replay(app, n, Path(temp)/"profile")
                if expected is None:
                    expected = row["state"]
                if expected != row["state"]:
                    raise ValueError(f"replay mismatch: expected {expected}, got {row['state']}")
                record["trials"].append(row)
                target.write_text(json.dumps(record, indent=2), encoding="utf-8")
                print(f"{app} {n}: {1000/statistics.mean(row['frames_ms']):.1f} callbacks/s, "
                      f"{row['game_cpu_pct_one_core']:.1f}% CPU, {row['game_rss_mib']:.1f} MiB", flush=True)


if __name__ == "__main__":
    main()
