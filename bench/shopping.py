"""Launch both shopping apps, type one grocery and verify what they saved."""
import argparse
import json
import os
from pathlib import Path
import platform
import queue
import statistics
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager

from pynput.keyboard import Controller, Key

from run import CLOCK, ROOT, command, process_sample
from visual import stop


STARTING_LIST = [{"name": name, "done": False} for name in ("Milk", "Eggs", "Apples", "Rice")]


@contextmanager
def launch(app, fixture, profile, verify=False):
    name = "shopping.exe" if os.name == "nt" else "shopping"
    args = ([os.getenv("BENCH_SHOP_BINARY") or str(ROOT / "native/target/release" / name)]
            if app == "gpui" else command("electron"))
    env = dict(os.environ, BENCH_SCENE="shopping", BENCH_SHOP_FILE=str(fixture),
               BENCH_ELECTRON_PROFILE=str(profile), ELECTRON_NO_ATTACH_CONSOLE="1",
               BENCH_SHOP_VERIFY=str(int(verify)), BENCH_SHOP_GPU=str(int(verify)))
    events = queue.Queue()
    logs = []
    start = CLOCK()
    proc = subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    def read():
        for raw in proc.stdout:
            stamp = CLOCK()
            line = raw.decode(errors="replace").strip()
            if line.startswith("SHOP "):
                events.put((stamp, line))
            elif line:
                logs.append(line)
                del logs[:-8]
        events.put((CLOCK(), None))
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        yield proc, start, events, logs
    finally:
        stop(proc)
        reader.join(timeout=2)
        proc.stdout.close()


def await_event(events, logs, expected):
    deadline = CLOCK() + 15
    seen = {}
    while CLOCK() < deadline:
        try:
            stamp, line = events.get(timeout=max(0.001, deadline - CLOCK()))
        except queue.Empty:
            break
        if line is None:
            break
        for key in expected:
            if line == key or (key.endswith(" ") and line.startswith(key)):
                seen[key] = stamp, line[len(key):]
        if len(seen) == len(expected):
            return seen
    raise RuntimeError(f"missing shopping app events: {set(expected) - seen.keys()}; recent output: {logs}")


def idle_sample(pid):
    samples = []
    for _ in range(10):
        sample = process_sample(pid)
        if sample is None:
            raise RuntimeError("app closed during idle sampling")
        samples.append((CLOCK(), *sample))
        time.sleep(0.1)
    begin, _, first = samples[0]
    end, _, last = samples[-1]
    cpu = sum(last[k] - first[k] for k in first.keys() & last.keys())
    return statistics.median(sample[1] for sample in samples), 100 * cpu / (end - begin)


def check_file(fixture, done):
    expected = STARTING_LIST + [{"name": "Bread", "done": done}]
    if json.loads(fixture.read_text(encoding="utf-8")) != expected:
        raise ValueError(f"saved list disagrees with action, expected {expected}")
    return expected


def run_trial(app, number, keyboard, fixture, profile):
    fixture.write_text(json.dumps(STARTING_LIST), encoding="utf-8")
    row = {"app": app, "trial": number}
    with launch(app, fixture, profile) as (proc, start, events, logs):
        ready, _ = await_event(events, logs, ["SHOP ready"])["SHOP ready"]
        row["open_ms"] = (ready - start) * 1000
        time.sleep(0.35)
        row["idle_rss_mib"], row["idle_cpu_pct_one_core"] = idle_sample(proc.pid)
        with keyboard.pressed(Key.shift):
            keyboard.tap("b")
        for char in "read":
            time.sleep(0.045)
            keyboard.tap(char)
        time.sleep(0.10)
        for key, event, done, metric in [(Key.enter, "SHOP added Bread", False, "add_ms"),
                                         (Key.space, "SHOP checked Bread", True, "check_ms")]:
            start = CLOCK()
            keyboard.tap(key)
            end, _ = await_event(events, logs, [event])[event]
            check_file(fixture, done)
            row[metric] = (end - start) * 1000
            time.sleep(0.10)
    return row


def verify_reopen(app, fixture, profile):
    with launch(app, fixture, profile, verify=True) as (_, _, events, logs):
        result = await_event(events, logs, ["SHOP ready", "SHOP list ", "SHOP gpu "])
        saved = json.loads(result["SHOP list "][1])
        if saved != check_file(fixture, True):
            raise ValueError("reopened list differs from saved list")
        return {"restored": saved, "gpu": json.loads(result["SHOP gpu "][1])}


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--trials", type=int, default=7)
    opts = cli.parse_args()
    if opts.trials < 1:
        cli.error("at least one paired trial is required")
    opts.output.mkdir(exist_ok=True, parents=True)
    target = opts.output / "shopping.json"
    data = {"system": platform.platform(), "rounds": opts.trials, "trials": [], "reopen": {}}
    keyboard = Controller()
    with tempfile.TemporaryDirectory(prefix="shopping-bench-") as temp:
        root = Path(temp)
        profile = root / "electron-profile"
        try:
            for number in range(1, opts.trials + 1):
                order = ["gpui", "electron"] if number % 2 else ["electron", "gpui"]
                for app in order:
                    print(f"Starting {app} trial {number}", flush=True)
                    row = run_trial(app, number, keyboard, root / f"{app}.json", profile)
                    data["trials"].append(row)
                    print(row, flush=True)
            for app in ["gpui", "electron"]:
                data["reopen"][app] = verify_reopen(app, root / f"{app}.json", profile)
        finally:
            target.write_text(json.dumps(data, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
