"""Print Markdown tables from downloaded GitHub Actions artifacts."""
import argparse
import json
import math
from pathlib import Path
from statistics import mean, median


def p95(xs):
    return sorted(xs)[math.ceil(0.95 * len(xs)) - 1]


def fmt(x):
    return f"{x:.1f}" if x is not None else "—"


def field(rows, key):
    values = [row[key] for row in rows if key in row]
    return median(values) if values else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    paths = sorted(args.directory.rglob("samples.json"))
    if not paths:
        parser.error("no samples.json files")
    for scene in ["dashboard", "baseline"]:
        print(f"## {scene.title()}\n")
        print("| Runner | UI | Runs | First launch ms | Repeat launch ms | Idle MiB | Active peak MiB | CPU % | Key ms | Key samples | Callback FPS | Frame p95 ms | >25 ms |")
        print("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for path in paths:
            record = json.loads(path.read_text())
            for app in ["gpui", "electron"]:
                rows = [r for r in record["trials"] if r["app"] == app and r.get("scene", "baseline") == scene and "error" not in r]
                keys = [v for r in rows for v in r["key_ms"]]
                frames = [v for r in rows for v in r["frames_ms"]]
                first = [r for r in rows if r["trial"] == 1]
                repeat = [r for r in rows if r["trial"] > 1]
                os_name = record["os"].split("-")[0] + " " + record["arch"]
                values = [os_name, app, str(len(rows)), fmt(field(first, "launch_ms")), fmt(field(repeat, "launch_ms")),
                          fmt(field(rows, "idle_rss_mib")), fmt(field(rows, "active_peak_sampled_rss_mib")),
                          fmt(field(rows, "active_cpu_pct_one_core")), fmt(median(keys) if keys else None),
                          f"{len(keys)}/{sum(r['keys_sent'] for r in rows)}", fmt(1000 / mean(frames) if frames else None),
                          fmt(p95(frames) if frames else None),
                          fmt(100 * sum(f > 25 for f in frames) / len(frames) if frames else None)]
                print("| " + " | ".join(values) + " |")
        print()


if __name__ == "__main__":
    main()
