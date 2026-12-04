"""Run the two GPUI table modes and Electron on one desktop, rotating their order."""
import argparse
import itertools
import json
import os
import platform
from pathlib import Path
from pynput.keyboard import Controller, Key
from run import run

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(exist_ok=True, parents=True)
    rows = []
    keyboard = Controller(), Key.space
    orders = list(itertools.permutations(['gpui-full', 'gpui-virtual', 'electron']))
    for trial in range(7):
        for variant in orders[trial % len(orders)]:
            os.environ['BENCH_VIRTUAL_TABLE'] = '1' if variant == 'gpui-virtual' else '0'
            app = 'electron' if variant == 'electron' else 'gpui'
            row = run(app, output, trial + 1, keyboard, 'dashboard')
            row['variant'] = variant
            rows.append(row)
            (output / 'triplets.json').write_text(json.dumps(dict(os=platform.platform(),trials=rows),indent=2))
            print(trial + 1, variant, row.get('active_cpu_pct_one_core'), row.get('error'), flush=True)
            if 'error' in row:
                raise RuntimeError(str(row['diagnostics']))

if __name__ == '__main__':
    main()
