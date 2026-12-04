"""Record display settings from the active desktop and graphics telemetry from the game."""
import argparse
import json
import os
import platform
import subprocess
import sys
from pathlib import Path
from statistics import mean, median


def mode(width, height, hz):
    return {"width": int(width), "height": int(height), "refresh_hz": float(hz) if hz and hz > 1 else None,
            "raw_refresh": hz}


def windows_dynamic_refresh():
    """Read DISPLAYCONFIG_PATH_BOOST_REFRESH_RATE for active paths if the OS exposes it."""
    import ctypes as c
    from ctypes import wintypes as w

    class Luid(c.Structure):
        _fields_ = [("low", w.DWORD), ("high", w.LONG)]

    class Source(c.Structure):
        _fields_ = [("adapter", Luid), ("id", w.UINT), ("mode", w.UINT), ("status", w.UINT)]

    class Target(c.Structure):
        _fields_ = [("adapter", Luid), ("id", w.UINT), ("mode", w.UINT), ("technology", w.UINT),
                    ("rotation", w.UINT), ("scaling", w.UINT), ("numerator", w.UINT),
                    ("denominator", w.UINT), ("scan", w.UINT), ("available", w.BOOL), ("status", w.UINT)]

    class PathInfo(c.Structure):
        _fields_ = [("source", Source), ("target", Target), ("flags", w.UINT)]

    # Active paths, with virtual modes and virtual refresh rates visible to the caller.
    flags = 0x2 | 0x10 | 0x40
    user = c.windll.user32
    for _ in range(3):
        paths, modes = w.UINT(), w.UINT()
        err = user.GetDisplayConfigBufferSizes(flags, c.byref(paths), c.byref(modes))
        if err:
            break
        path_array = (PathInfo * paths.value)()
        # The caller only reads the path array. Reserve at least one SDK mode-info structure per entry.
        mode_buffer = c.create_string_buffer(128 * max(1, modes.value))
        err = user.QueryDisplayConfig(flags, c.byref(paths), path_array, c.byref(modes), mode_buffer, None)
        if err == 122:  # topology changed since GetDisplayConfigBufferSizes
            continue
        if err == 0:
            return {"paths": [{"target_id": x.target.id, "path_flags": x.flags,
                               "dynamic_refresh_enabled": bool(x.flags & 0x10),
                               "refresh_numerator": x.target.numerator, "refresh_denominator": x.target.denominator}
                              for x in path_array[:paths.value]]}
        break
    return {"paths": [], "win32_error": err, "message": c.FormatError(err).strip()}


def mac_screen_ranges():
    import AppKit
    screens = []
    for screen in AppKit.NSScreen.screens():
        entry = {"name": str(screen.localizedName()), "id": int(screen.deviceDescription()["NSScreenNumber"])}
        for selector in ("maximumFramesPerSecond", "minimumRefreshInterval", "maximumRefreshInterval"):
            method = getattr(screen, selector, None)
            entry[selector] = method() if method else None
        screens.append(entry)
    return screens


def mac_displays():
    import Quartz as q

    def read_mode(value):
        return mode(q.CGDisplayModeGetPixelWidth(value), q.CGDisplayModeGetPixelHeight(value),
                    q.CGDisplayModeGetRefreshRate(value))

    err, ids, count = q.CGGetActiveDisplayList(64, None, None)
    if err:
        raise RuntimeError(f"CGGetActiveDisplayList returned {err}")
    displays = []
    for display in ids[:count]:
        current = q.CGDisplayCopyDisplayMode(display)
        displays.append({"id": int(display), "primary": bool(q.CGDisplayIsMain(display)),
                         "current": read_mode(current) if current else None,
                         "modes": [read_mode(v) for v in q.CGDisplayCopyAllDisplayModes(display, None) or []]})
    profiler = subprocess.run(["system_profiler", "SPDisplaysDataType", "-json"], capture_output=True, text=True, check=True)
    return displays, {"system_profiler": json.loads(profiler.stdout), "appkit_screens": mac_screen_ranges()}


def windows_displays():
    import pywintypes
    import win32api

    def read_mode(value):
        return mode(value.PelsWidth, value.PelsHeight, value.DisplayFrequency)

    displays = []
    index = 0
    while True:
        try:
            device = win32api.EnumDisplayDevices(None, index)
        except pywintypes.error:
            break
        index += 1
        if not device.StateFlags & 1:  # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP
            continue
        name = device.DeviceName
        current = read_mode(win32api.EnumDisplaySettings(name, -1))
        modes = []
        while True:
            try:
                value = win32api.EnumDisplaySettings(name, len(modes))
            except pywintypes.error:
                break
            modes.append(read_mode(value))
        displays.append({"id": name, "adapter": device.DeviceString, "primary": bool(device.StateFlags & 4),
                         "current": current, "modes": modes})
    query = "Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion,CurrentHorizontalResolution,CurrentVerticalResolution,CurrentRefreshRate | ConvertTo-Json -Depth 3"
    proc = subprocess.run(["powershell.exe", "-NoProfile", "-Command", query], capture_output=True, text=True)
    return displays, {"dynamic_refresh": windows_dynamic_refresh(), "video_controllers": json.loads(proc.stdout) if proc.stdout.strip() and not proc.returncode else None,
                      "query_error": proc.stderr.strip() or None}


def publish(path, title, record, summary):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    message = f"### {title}\n\n" + "\n".join("- " + row for row in summary) + "\n"
    print(message, flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
            out.write(message + "\n")


def display_report(directory):
    displays, hardware = mac_displays() if sys.platform == "darwin" else windows_displays()
    if not displays:
        raise RuntimeError("The active desktop API returned no displays")
    lines = []
    for display in displays:
        current = display["current"]
        data = display["modes"]
        display["modes"] = [dict(items) for items in dict.fromkeys(tuple(row.items()) for row in data)]
        if current:
            rates = sorted({row["refresh_hz"] for row in data if row["refresh_hz"] and
                            (row["width"], row["height"]) == (current["width"], current["height"])})
            display["rates_at_current_resolution_hz"] = rates
            hz = current["refresh_hz"]
            rate_text = f"{hz:g} Hz" if hz else f"not reported (raw value {current['raw_refresh']})"
            modes = ", ".join(f"{v:g} Hz" for v in rates) or "not reported"
            lines.append(f"Display {display['id']}, {current['width']} × {current['height']}. Current refresh: {rate_text}. Rates listed at that resolution: {modes}.")
        else:
            lines.append(f"Display {display['id']}: current mode not reported.")
    if sys.platform == "darwin":
        for screen in hardware["appkit_screens"]:
            lines.append(f"AppKit {screen['name']}: maximum {screen['maximumFramesPerSecond']} FPS, refresh interval range {screen['minimumRefreshInterval']}–{screen['maximumRefreshInterval']} seconds. ProMotion selection is not exposed by these APIs.")
    else:
        dynamic = hardware["dynamic_refresh"]
        if dynamic["paths"]:
            for path in dynamic["paths"]:
                lines.append(f"Windows target {path['target_id']}: dynamic refresh enabled = {path['dynamic_refresh_enabled']}.")
        else:
            lines.append(f"Windows dynamic refresh: not reported. QueryDisplayConfig: {dynamic.get('message', 'no active path')}.")
    record = {"os": platform.platform(), "runner": os.getenv("RUNNER_NAME"), "image": os.getenv("ImageOS"),
              "image_version": os.getenv("ImageVersion"), "commit": os.getenv("GITHUB_SHA"),
              "run_id": os.getenv("GITHUB_RUN_ID"), "attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
              "displays": displays, "os_graphics": hardware}
    publish(directory / "display.json", "Runner display before play", record, lines)


def game_report(directory):
    runs = json.loads((directory / "game.json").read_text(encoding="utf-8"))["trials"]
    lines, apps = [], {}
    for app in ("gpui", "electron"):
        rows = [row for row in runs if row["app"] == app]
        apps[app] = [{"trial": r["trial"], "gpu": r["gpu"]} for r in rows]
        gpu = rows[0]["gpu"]
        if app == "gpui":
            detail = f"{gpu.get('backend')}, {gpu.get('device_name')}"
        else:
            adapters = ", ".join(d.get("deviceString") or str(d.get("deviceId")) for d in gpu.get("devices", []))
            flags = gpu.get("feature_status", {})
            detail = f"adapters: {adapters}, 2D canvas: {flags.get('2d_canvas')}, compositing: {flags.get('gpu_compositing')}"
        hz = 1000 / mean(ms for r in rows for ms in r["frames_ms"])
        cpu = median(r["game_cpu_pct_one_core"] for r in rows)
        rss = median(r["game_rss_mib"] for r in rows)
        lines.append(f"{app}: {detail}. {hz:.1f} game updates/s across {len(rows)} replays, {cpu:.1f}% of one core, {rss:.1f} MiB RSS.")
    publish(directory / "game-graphics.json", "Graphics reported by the running games", apps, lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["display", "game"])
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    (display_report if args.stage == "display" else game_report)(args.directory)
