# SPDX-License-Identifier: GPL-3.0-only
import pytest

from tools.summarize_comparison import FIELDS, summarize


def samples():
    for engine in ["bb", "candidate", "cloak", "camoucat", "chrome"]:
        for policy in [False, True] if engine == "candidate" else [False]:
            for mode in ["headless", "desktop"]:
                for n in [1, 4]:
                    for trial in range(1, 6):
                        yield dict.fromkeys(FIELDS, trial) | dict(
                            engine=engine,
                            version="159.0.8154.112",
                            mode=mode,
                            on_demand=policy,
                            attempts=n,
                            success=n,
                            trial=trial,
                            seconds=4,
                            tab_cycles=4 * n,
                            ontime_min=40,
                        )


def test_pgo_reference_must_be_complete_and_use_same_version():
    rows = list(samples())
    with pytest.raises(ValueError):
        list(summarize(rows, True, True))
    reference = [r | dict(engine="pgo") for r in rows if r["engine"] == "bb"]
    assert len(list(summarize(rows + reference, True, True))) == 28
    reference[-1]["version"] = "other"
    with pytest.raises(ValueError):
        list(summarize(rows + reference, True, True))


def test_interleaved_trials_and_preflight():
    rows = [{"trial": 0, "success": 0}, *samples()]
    groups = list(summarize(reversed(rows), True))
    assert len(groups) == 24
    assert sum(r["attempts"] for r in groups) == 300
    assert sum(r["completed_cycles"] for r in groups) == 1200
    assert all(
        (r["ready_ms_min"], r["ready_ms"], r["ready_ms_max"]) == (1, 3, 5)
        for r in groups
    )


@pytest.mark.parametrize(
    "change",
    [
        dict(trial=2),
        dict(version="wrong"),
        dict(success=0),
        dict(tab_cycles=0),
        dict(total_pss_mib=None),
        dict(ready_ms=float("inf")),
    ],
)
def test_cannot_hide_missing_measurements(change):
    rows = list(samples())
    rows[0].update(change)
    with pytest.raises(ValueError):
        list(summarize(rows, True))
    with pytest.raises(ValueError):
        list(summarize(rows[1:], True))
