# SPDX-License-Identifier: GPL-3.0-only
import json
from itertools import product

from tools.window_summary import main


def window(n, mode, active, count):
    return dict(
        round=n,
        mode=mode,
        workload="local-200-rows-v1" if active else "blank-idle",
        attempts=count,
        ready=count,
        success=count,
        metrics_complete=True,
        target_seconds=5,
        updates_target=50 if active else 0,
        updates_ontime_min=50,
        updates_ontime_sum=50 * count,
        updates_sum=50 * count,
    )


def stage(n, tabs):
    return dict(
        round=n,
        tabs=tabs,
        success=1,
        metrics_complete=True,
        target_seconds=5,
        updates_target=50,
        updates_at_deadline=50,
        updates=50,
        background_updates=0,
        **({"first_ready_ms": 100} if tabs == 1 else {}),
    )


def report(tmp_path, capsys, windows, tabs):
    paths = [tmp_path / "windows.jsonl", tmp_path / "tabs.jsonl"]
    for path, rows in zip(paths, (windows, tabs)):
        if rows is not None:
            path.write_text("\n".join(json.dumps(r) for r in rows))
    assert not main(list(map(str, paths)))
    return capsys.readouterr().out


def test_full_matrix_counts_one_launch_per_tab_round(tmp_path, capsys):
    cases = product(range(1, 5), ("headed", "headless"), (0, 1), (1, 4, 8))
    windows = [window(*case) for case in cases]
    tabs = [stage(n, count) for n, count in product(range(1, 4), (1, 5, 10))]
    text = report(tmp_path, capsys, windows, tabs)
    assert "| Browsers | 48/48 | 208 | 0 | 48/48 | 24/24 |" in text
    assert "| Tab stages | 9/9 | 3 | 0 | 9/9 | 9/9 |" in text


def test_missing_metrics_late_updates_and_startup_are_independent(tmp_path, capsys):
    windows = [
        dict(window(1, "headed", True, 4), metrics_complete=False, cpu_percent=None),
        dict(
            window(2, "headed", True, 4), updates_ontime_min=49, updates_ontime_sum=199
        ),
        dict(window(3, "headed", False, 4), ready=2, success=0, metrics_complete=False),
    ]
    tabs = [
        dict(stage(1, 1), updates_at_deadline=49),
        dict(stage(1, 5), metrics_complete=False),
        dict(round=2, tabs=1, failure_stage="launch"),
        dict(round=3, tabs=1, failure_stage="xvfb"),
    ]
    text = report(tmp_path, capsys, windows, tabs)
    assert "| Browsers | 3/48 | 10 | 2 | 1/48 | 1/24 |" in text
    assert "| Tab stages | 4/9 | 1 | 1 | 1/9 | 1/9 |" in text


def test_duplicate_malformed_and_missing_inputs_are_nonfatal(tmp_path, capsys):
    row = json.dumps(window(1, "headed", True, 1))
    partial = tmp_path / "partial"
    partial.write_text(f'{row}\n{row}\n[]\n{{"round":[]}}\n{{"private-marker"')
    assert not main([str(partial), str(tmp_path / "missing")])
    text = capsys.readouterr().out
    assert "| Browsers | 1/48 (4 ignored) | 1 | 0 | 1/48 | 1/24 |" in text
    assert "| Tab stages | 0/9 (unreadable file) | 0 | 0 | 0/9 | 0/9 |" in text
    assert "private-marker" not in text
