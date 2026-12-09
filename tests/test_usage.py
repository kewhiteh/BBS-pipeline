"""Time and memory sampling for builds (H13: a crash must leave a trail)."""

from __future__ import annotations

import time

from bbs_pipeline.usage import Usage, measure, rss_bytes, total_memory_bytes


def test_measure_reports_time_peak_and_samples() -> None:
    samples: list[tuple[float, int]] = []
    with measure(lambda t, rss: samples.append((t, rss)), every_s=0.1, poll_s=0.02) as usage:
        time.sleep(0.35)
    assert usage.elapsed_s >= 0.35
    assert usage.peak_rss_bytes >= usage.start_rss_bytes > 0
    assert len(samples) >= 2
    assert all(rss > 0 for _, rss in samples)


def test_a_failing_sampler_never_stops_the_build() -> None:
    def _boom(_t: float, _rss: int) -> None:
        raise OSError("disk full")

    with measure(_boom, every_s=0.05, poll_s=0.01):
        time.sleep(0.15)


def test_summary_reads_plainly() -> None:
    usage = Usage(elapsed_s=192.4, peak_rss_bytes=int(9.8 * 1024**3), total_bytes=16 * 1024**3)
    assert usage.summary() == "Took 3 min 12 s; peak memory 9.8 GB of 16 GB."
    assert usage.as_dict()["peak_rss_gb"] == 9.8
    assert rss_bytes() > 0 and total_memory_bytes() > 0


def test_check_memory_stops_a_build_that_cannot_fit(monkeypatch) -> None:
    import pytest

    from bbs_pipeline import usage

    monkeypatch.setattr(usage, "available_memory_bytes", lambda: 4 * 1024**3)
    monkeypatch.setattr(usage, "rss_bytes", lambda: 3 * 1024**3)
    usage.check_memory(1_000_000, 151, 1200)  # ~1.1 GB table, ~5.2 GB peak of 6.65: fits
    with pytest.raises(usage.MemoryEstimateError, match="fewer states or years") as info:
        usage.check_memory(4_700_000, 151, 1200)
    assert info.value.rows == 4_700_000 and info.value.peak_gb > info.value.limit_gb


def test_check_memory_skips_when_free_memory_is_unknown(monkeypatch) -> None:
    from bbs_pipeline import usage

    monkeypatch.setattr(usage, "available_memory_bytes", lambda: 0)
    usage.check_memory(10**9, 500, 10_000)


def test_check_memory_counts_a_vector_write(monkeypatch) -> None:
    """A vector Run needs resident + export copies (2.5x), Inspect/Parquet the build's 1.8x."""
    import pytest

    from bbs_pipeline import usage

    gb = 1024**3
    monkeypatch.setattr(usage, "available_memory_bytes", lambda: 8 * gb)
    monkeypatch.setattr(usage, "rss_bytes", lambda: 2 * gb)
    rows, row_bytes = 3_000_000, 1000  # ~2.8 GB table; limit 0.95 x 10 GB = 9.5 GB
    usage.check_memory(rows, 151, row_bytes, in_use=2 * gb)  # 2 + 1.8 x 2.8 = 7.0: fits
    # ~3.35 GB table: 2 + 2.5 x 3.35 = 10.4 > 9.5 with the write, 8.0 without
    with pytest.raises(usage.MemoryEstimateError, match="Or write Parquet or CSV"):
        usage.check_memory(3_600_000, 151, row_bytes, in_use=2 * gb, export_copies=1.0)
    usage.check_memory(3_600_000, 151, row_bytes, in_use=2 * gb)


def test_vector_files_are_sized_with_the_export_copy(tmp_path, monkeypatch) -> None:
    from pathlib import Path

    from bbs_pipeline.config import profile_from_data
    from bbs_pipeline.engine import ecology
    from bbs_pipeline.pipeline import run_profile

    seen: list[float] = []
    real = ecology.check_memory

    def spy(*args, export_copies: float = 0.0, **kwargs) -> None:
        seen.append(export_copies)
        real(*args, export_copies=export_copies, **kwargs)

    monkeypatch.setattr(ecology, "check_memory", spy)
    release = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "real" / "release"

    def run(name: str, export: bool) -> None:
        profile = profile_from_data(
            {
                "source": {
                    "raw_dir": str(release),
                    "cache_dir": str(tmp_path / "c"),
                    "offline": True,
                },
                "runs": {"start_year": 2020, "end_year": 2024},
                "observations": {"source": "50_stop"},
                "output": {"path": str(tmp_path / name), "manifest": False},
            }
        )
        run_profile(profile, export=export)

    run("o.gpkg", export=True)
    run("o.gpkg", export=False)
    run("o.parquet", export=True)
    # Inspect sizes a vector build like its Run, so both agree on parts (2026-12-08)
    assert seen == [1.0, 1.0, 0.0]
