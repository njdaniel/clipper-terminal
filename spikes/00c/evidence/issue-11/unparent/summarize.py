#!/usr/bin/env python3
"""Convert the two raw heap-churn logs to small CSV and lifecycle evidence."""
import csv
import json
import pathlib
import re
import statistics
import sys

raw = pathlib.Path(sys.argv[1])
# second argument: output directory (default: this directory, which holds the 12-22 opt-in run)
out = pathlib.Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else pathlib.Path(__file__).resolve().parent
out.mkdir(parents=True, exist_ok=True)
metrics = ('heap_rss_kib', 'anon_kib', 'pss_kib', 'sysv_rss_kib', 'swap_kib')
summary = []
checks = {}

for arm in ('off', 'on'):
    run = raw / arm
    lines = (run / 'samples.txt').read_text().splitlines()
    columns = lines[0].split()
    samples = [dict(zip(columns, map(int, line.split()), strict=True)) for line in lines[1:]]
    if 'heap_swap_kib' in columns:              # the heap's footprint whether resident or swapped
        for s in samples:
            s['heap_total_kib'] = s['heap_rss_kib'] + s['heap_swap_kib']
        columns = columns + ['heap_total_kib']
    arm_metrics = metrics + (('heap_swap_kib', 'heap_total_kib') if 'heap_swap_kib' in columns else ())
    assert [s['cycle'] for s in samples] == list(range(101))
    with (out / f'{arm}.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(samples)
    for metric in arm_metrics:
        ys = [s[metric] for s in samples[20:]]
        endpoint = (ys[-1] - ys[0]) / 80
        fit = statistics.linear_regression(range(20, 101), ys)
        summary.append(dict(arm=arm, metric=metric, cycle_0=samples[0][metric],
                            cycle_20=ys[0], cycle_100=ys[-1],
                            endpoint_kib_per_window=f'{endpoint:.3f}',
                            ols_kib_per_window=f'{fit.slope:.3f}'))

    commands = (run / 'hctl.log').read_text().splitlines()
    assert len(commands) == 200
    labels = []
    for cycle in range(1, 101):
        prefix = f'{cycle} detach '
        assert commands[2 * (cycle - 1)].startswith(prefix)
        detached = json.loads(commands[2 * (cycle - 1)][len(prefix):])
        closed = json.loads(commands[2 * cycle - 1])
        assert detached['ok'] and closed['ok']
        labels.append(detached['label'])
    assert len(set(labels)) == 100
    native = json.loads((run / 'native-detach.json').read_text())
    assert native['ok']
    labels.append(native['label'])

    events = [json.loads(line) for line in (run / 'shell-events.jsonl').read_text().splitlines()]
    reports = [json.loads(line) for line in (run / 'chart-reports.jsonl').read_text().splitlines()]
    chart_closes = [event['detail']['label'] for event in events if event['event'] == 'chart_closed']
    assert chart_closes == labels
    charts_loaded = {entry['window'] for entry in reports if entry['report']['kind'] == 'first_chart'}
    assert charts_loaded == {'main', *labels}
    first_chart_reports = [r for r in reports if r['report']['kind'] == 'first_chart']
    assert all(r['report']['bars'] > 0 for r in first_chart_reports)
    benches = [r['report'] for r in reports if r['window'] == 'main' and r['report']['kind'] == 'pan_zoom']
    assert len(benches) == 1 and benches[0]['frames'] > 0
    windows = {}
    for stage in ('after-churn', 'after-native-close', 'after-bench'):
        response = json.loads((run / f'windows-{stage}.json').read_text())
        assert response['ok']
        assert len(response['windows']) == 1
        assert response['windows'][0]['label'] == 'main' and response['windows'][0]['visible']
        windows[stage] = response['windows']
    native_before = (run / 'native-before.txt').read_text().splitlines()
    native_after = (run / 'native-after.txt').read_text().splitlines()
    title = f'Clipper chart {native["label"].removeprefix("chart-")} '
    assert any(title in line for line in native_before)
    assert all(title not in line for line in native_after)
    assert 'close sent' in (run / 'native-close.txt').read_text()
    shell_log = (run / 'shell.log').read_text().splitlines()
    diagnostic_lines = [line for line in shell_log
                        if re.search(r'critical|warning|panic|segfault|crash|failed|error', line, re.I)]
    checks[arm] = dict(binary_sha256=(run / 'binary.sha256').read_text().split()[0],
                       shell_env=(run / 'shell-env.txt').read_text().splitlines(),
                       shell_pid=events[0]['shell_pid'], samples=len(samples),
                       harness_detach_close_successes=100,
                       distinct_chart_closed_events=len(chart_closes),
                       detached_charts_loaded=len(charts_loaded - {'main'}),
                       native_close_label=native['label'], native_before=native_before,
                       native_after=native_after, windows=windows,
                       main_bench=benches[0], shell_diagnostic_lines=diagnostic_lines,
                       min_swap_kib=min(s['swap_kib'] for s in samples),
                       max_swap_kib=max(s['swap_kib'] for s in samples))
    assert all(event['shell_pid'] == checks[arm]['shell_pid'] for event in events)
    assert all(report['shell_pid'] == checks[arm]['shell_pid'] for report in reports)
assert checks['off']['binary_sha256'] == checks['on']['binary_sha256']
with (out / 'slopes.csv').open('w', newline='') as f:
    writer = csv.DictWriter(f, fieldnames=summary[0].keys())
    writer.writeheader()
    writer.writerows(summary)
(out / 'smoke-summary.json').write_text(json.dumps(checks, indent=2) + '\n')
