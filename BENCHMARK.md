# Desktop UI benchmark results

The dashboard ran in GPUI 0.2.2 and Electron 44.4.5 on December 4, 2026. The six app and OS combinations each completed seven launches of each workload, three additional desktop-observed dashboard launches, and one separate recorded dashboard launch. Each OS ran both apps on one hosted VM. The macOS pair comes from the successful macOS retry.

## Framework choice for a startup-critical application

GPUI reached its repeat-launch frame marker 2.6–3.2 times as fast as Electron on the dashboard and used 79.6–84.0% less summed idle RSS. Separate desktop captures also saw GPUI content first on all three operating systems. For a startup-critical rich application these results favor prototyping the first production screen in GPUI.

Windows showed the largest animation tradeoff. On its virtual graphics path, 41.1% of GPUI's dashboard frame intervals exceeded 25 ms. Electron had zero such intervals in 840 callbacks. On Linux both apps sustained roughly 60 callbacks per second, while this GPUI implementation consumed about 1.09 CPU cores during animation and Electron consumed 0.11. On macOS both delivered 60 callbacks per second using Metal. The dashboard modifies 12 cells per update. Its two implementations take different approaches to updating the view, which matters when applying these numbers to another app.

The first task-list launch also shows the cost hidden by warm results. On Ubuntu, the initial GPUI launch took 1.33 s and Electron took 3.08 s. The corresponding macOS measurements were 0.83 s and 2.75 s. Windows recorded 0.14 s and 0.42 s. Each is one first observation after build and installation on that VM.

## GPU acceleration on the tested machines

| Runner | GPUI renderer | Electron renderer |
|---|---|---|
| macOS | Metal, Apple Paravirtual device, read from the window's CAMetalLayer | ANGLE Metal on Apple Paravirtual device, GPU compositing and rasterization enabled |
| Ubuntu | Vulkan on Mesa llvmpipe, which GPUI identified as a software adapter | Chromium reported software compositing and rasterization. Its adapter query reported GPU access disabled after repeated GPU process crashes. |
| Windows | Direct3D 11 on Microsoft Basic Render Driver in Hyper-V. The GPUI software flag returned false. The adapter identifies Microsoft's virtual/basic rendering path. | Microsoft Basic Render Driver, software compositing and rasterization, hardware acceleration reported disabled |

GPUI draws its Rust UI using its native graphics backend. Electron runs DOM, CSS and JavaScript through Chromium, where rasterization and compositing can be accelerated independently. Both frameworks can use a GPU, and their startup and memory profiles also include CPU-side work. On macOS both selected the same exposed device and their launch times still differed. Microsoft documents how a primary basic render adapter can lack the DXGI software flag. [GPUI](https://gpui.rs/) · [Chromium rendering architecture](https://developer.chrome.com/docs/chromium/renderingng-architecture) · [Electron GPU feature status](https://www.electronjs.org/docs/latest/api/structures/gpu-feature-status/) · [Microsoft DXGI adapter documentation](https://learn.microsoft.com/en-us/windows/desktop/direct3ddxgi/d3d10-graphics-programming-guide-dxgi)

## Time to dashboard pixels

Each range gives the median lower and upper endpoints across three warm launches. The lower endpoint comes from the start of the last screenshot without the change, or the start of the operation if the first screenshot already showed it. The upper endpoint comes from the end of the first screenshot with the change. The selected row must appear on the dashboard and move down one row after Space. Desktop screen capture includes sampling delay. In particular, the Windows capture intervals were wide enough to limit input-latency comparisons.

| Runner | UI | Launch to dashboard pixels, ms | Space to changed pixels, ms |
|---|---|---:|---:|
| Windows Server 2022 x64 | GPUI | 66.2–138.3 | 0.3–125.1 |
| Windows Server 2022 x64 | Electron | 195.6–240.5 | 0.0–30.3 |
| Ubuntu 24.04 x64 | GPUI | 96.5–101.5 | 16.5–21.5 |
| Ubuntu 24.04 x64 | Electron | 214.9–219.5 | 0.9–5.3 |
| macOS 15 arm64 | GPUI | 110.6–229.3 | 23.3–53.8 |
| macOS 15 arm64 | Electron | 300.5–381.1 | 15.3–50.9 |

## Timing table definitions

First launch is the initial process start for that workload on an already provisioned runner. The first dashboard observation follows the baseline app launches. Repeat launch is the median of six subsequent fresh-process launches to the frame marker. Memory and CPU are medians across seven runs. Active peak is the highest sampled RSS in each run. CPU is normalized to one logical core. Key is the median OS-injection-to-frame-marker time. FPS and frame P95 use all 840 callback intervals per app, OS and workload. The final column gives the percentage of callback intervals above 25 ms. All memory values sum the app's process tree and may double-count shared pages.

## Dashboard

| Runner | UI | Runs | First launch ms | Repeat launch ms | Idle MiB | Active peak MiB | CPU % | Key ms | Key samples | Callback FPS | Frame p95 ms | >25 ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| macOS arm64 | gpui | 7 | 123.0 | 123.3 | 56.4 | 66.2 | 29.2 | 14.6 | 21/21 | 60.0 | 18.5 | 0.1 |
| macOS arm64 | electron | 7 | 515.9 | 355.6 | 313.0 | 342.3 | 17.1 | 22.0 | 21/21 | 60.0 | 18.2 | 0.5 |
| Linux x86_64 | gpui | 7 | 79.1 | 79.0 | 136.8 | 137.0 | 109.0 | 9.3 | 21/21 | 62.5 | 16.1 | 0.0 |
| Linux x86_64 | electron | 7 | 209.1 | 201.7 | 669.5 | 701.1 | 11.3 | 11.7 | 21/21 | 60.1 | 17.2 | 0.0 |
| Windows AMD64 | gpui | 7 | 74.2 | 72.7 | 40.6 | 41.7 | 278.7 | 13.3 | 21/21 | 45.2 | 32.1 | 41.1 |
| Windows AMD64 | electron | 7 | 253.0 | 229.7 | 253.7 | 278.4 | 54.6 | 16.1 | 21/21 | 64.1 | 16.5 | 0.0 |

## Baseline

| Runner | UI | Runs | First launch ms | Repeat launch ms | Idle MiB | Active peak MiB | CPU % | Key ms | Key samples | Callback FPS | Frame p95 ms | >25 ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| macOS arm64 | gpui | 7 | 825.3 | 108.5 | 47.7 | 54.6 | 6.3 | 14.5 | 21/21 | 60.0 | 18.6 | 0.0 |
| macOS arm64 | electron | 7 | 2746.7 | 349.5 | 308.0 | 316.3 | 10.5 | 24.6 | 21/21 | 60.1 | 18.1 | 0.0 |
| Linux x86_64 | gpui | 7 | 1331.9 | 69.3 | 129.3 | 129.3 | 61.5 | 7.5 | 21/21 | 62.5 | 16.1 | 0.0 |
| Linux x86_64 | electron | 7 | 3084.6 | 201.7 | 662.9 | 672.7 | 5.4 | 12.1 | 21/21 | 60.1 | 17.2 | 0.0 |
| Windows AMD64 | gpui | 7 | 142.1 | 55.8 | 33.4 | 33.6 | 7.1 | 2.0 | 21/21 | 41.1 | 31.4 | 55.1 |
| Windows AMD64 | electron | 7 | 416.6 | 223.4 | 244.7 | 250.5 | 0.0 | 15.8 | 21/21 | 64.0 | 16.5 | 0.0 |


## How to inspect the measurements

The test uses a local 100-row dashboard without network I/O, authentication, extensions or asset downloads. GPUI rebuilds the benchmark view on each state notification. Electron keeps the DOM and patches the selection and 12 queue cells. A production application's startup work, virtualization strategy, graphics drivers, and display can change the results. The initial baseline launch gives one observation per runner after compilation. A post-reboot distribution and 120/144 Hz physical display behavior are outside these measurements.

[Windows and Linux Actions jobs](https://github.com/charlypa/zedui-electron/actions/runs/47288087767) · [macOS Actions job](https://github.com/charlypa/zedui-electron/actions/runs/47289026970) · [Method and reproduction](README.md)
