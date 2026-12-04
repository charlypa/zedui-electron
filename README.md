# GPUI and Electron desktop benchmark

This repository compares startup, memory, input response, and frame delivery for a Rust GPUI release binary and an Electron application loading local HTML. Each hosted OS runs both UIs sequentially on the same VM. [Read the measured results and GPU findings](BENCHMARK.md).

## Workloads

Both apps open a 960 × 720 window. The baseline builds 48 task rows. The dashboard builds a sidebar, three summary cards and a 100-row, five-column table. The table is clipped to the viewport. Every animation tick advances the selected row and changes 12 queue values. Pressing Space performs the same update. All content is local and deterministic.

## Method

- The driver starts the actual executable and records the time until the populated window reports a frame opportunity. Electron signals on the second animation callback after DOM construction. GPUI signals on the next frame after rendering the view. These callbacks occur at different points in the two pipelines.
- Seven launches alternate the order of the two apps. All are fresh processes. The first launch of each workload is reported separately. The remaining six reuse the OS file cache and Electron profile. The first observations also run after dependency installation and compilation, with the dashboard following the baseline.
- The four-second idle period includes a quiet RSS sampling window and up to three OS-injected Space events. Input latency runs from key injection to acknowledgement of the updated UI at a frame callback, including marker transport. Missing acknowledgements are counted.
- Memory is the sum of resident set sizes across the process tree (working sets on Windows), in MiB. Shared pages may be counted in multiple processes. Idle memory uses the median from 0.3 to 1.4 seconds after readiness. Active peak uses the highest sample during each animation. Sampling runs roughly every 100 ms.
- Active CPU is the change in user and system CPU time for processes present at both ends of the sampling interval. One fully occupied logical core corresponds to 100%. GPU memory and system compositor processes are outside this measurement.
- Each launch records 120 animation callback intervals while visible. Callback FPS is 1000 divided by the mean interval in milliseconds. P95 uses the nearest rank. The percentage over 25 ms describes long intervals on this workload. Actual display refresh and physical presentation require independent measurement.
- Results retain app-reported GPU details, display inventory, runner image, raw key observations, and individual frame intervals. Linux runs in Xvfb with Mesa software rendering.

## Visible response and recordings

Three additional warm dashboard launches per app use desktop pixel capture to detect the first selected row. After injecting Space, the probe detects the row moving down one position and verifies that the application handled the key. The first positive capture and the last negative capture give a timing interval. These trials run separately because the observer itself consumes CPU and its sampling cadence limits precision.

The workflow then records a separate dashboard launch, an input interaction and the automatic animation into MP4 files. The clips illustrate the workload and run independently of the timing trials.

## Reproduction

Push the benchmark sources on a branch under `benchmark/` to run the three GitHub-hosted machines, or dispatch the workflow once it is available on the default branch. Each job uploads its measurements. Download the three `benchmark-*` artifacts into separate directories and run `python bench/summarize.py DIRECTORY` to reproduce the timing tables. The workflow specifies the build, desktop setup and dependency versions.
