import json
from datetime import date

import numpy as np
import pandas as pd
import pytest
from conftest import synthetic_frame
from pse_opendata.cache import MonthCache
from pse_opendata.catalog import get_legacy_report, get_report
from pse_opendata.frames import time_columns

from flex_ramps import analysis, cli
from flex_ramps.dashboard import write_dashboard


@pytest.fixture(scope="module")
def result():
    """One analysis of the synthetic frames, shared by the tests of this module (it is the slow part)."""
    q = synthetic_frame("2025-01-01", "2025-02-01")
    h = synthetic_frame("2023-01-01", "2025-02-01", freq="1h", seed=1)
    red = pd.DataFrame({"pv_red": 200.0, "wind_red": 0.0}, index=q.index)
    seam = {0.0: h, 0.07: h.assign(demand=h["demand"] - 0.07 * h["conv"], conv=0.93 * h["conv"])}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(analysis, "IRRE_HORIZONS", [0.25, 1.0, 2.0, 3.0])
        mp.setattr(analysis, "IRRE_YEAR_HORIZONS", [1.0, 2.0])
        mp.setattr(analysis, "START_OFFSETS_H", (0.0, 0.5))
        return analysis.analyse(q, h, base_year=2025, meta={"history_start": "2023-01"}, seam_variants=seam,
                                redispatch=red)


def test_analysis_tables(result):
    a = result.annual
    assert list(a.index) == ["2023", "2024", "2025"]
    assert result.meta["full_years"] == [2023, 2024]
    assert a.loc["2023", "coverage"] == pytest.approx(1.0)
    assert np.isnan(a.loc["2023", "q_ramp15min_p99"]) and not np.isnan(a.loc["2025", "q_ramp15min_p99"])
    sc = result.scenarios
    assert list(sc.index) == [1.0, 1.2, 1.5]
    assert sc.loc[1.5, "midday_min_mean"] < sc.loc[1.0, "midday_min_mean"]   # more PV deepens the trough
    st = result.storage
    assert set(st.index.get_level_values("band")) == {"P5-P95", "P1-P99"}
    assert (st["power_max_mw"] >= 0).all()
    ic = result.irre_curve
    assert set(ic["variant"]) == {"RTS-96 data", "nuclear must-run", "RTS-96 data + storage"}
    assert ((ic["irre_pct"] >= 0) & (ic["irre_pct"] <= 100)).all()
    iy = result.irre_years
    assert sorted(set(iy.index.get_level_values("year"))) == ["2023", "2024"]
    assert set(iy.index.get_level_values("scaling")) == {"peak", "p99.9", "energy"}
    assert result.trends["pv_share"]["n"] == 2
    sens = result.irre_sensitivity
    assert set(sens["kind"]) == {"start-up time offset, h", "net-load scale"}
    assert set(sens["pv_scale"]) == {1.0, 1.5}
    seam = result.seam_sensitivity
    assert seam.loc[(0.07, "midday_min_mean"), "2023"] < seam.loc[(0.0, "midday_min_mean"), "2023"]
    cur = result.curtailment
    assert cur.loc[1.0, "redispatch_twh"] > 0
    assert cur.loc[1.0, "midday_min_mean"] < result.scenarios.loc[1.0, "midday_min_mean"]   # more PV, lower trough
    assert {"storage_power_p1p99_mw", "irre_mean_pct"} <= set(cur.columns)
    assert result.quarter_detail["p99_within_hour"] > 0


def test_summary_is_json(result):
    text = json.dumps(result.summary(), allow_nan=False)
    assert "base_year_stats" in text


def test_report_and_dashboard(result, tmp_path):
    cli.write_report(result, tmp_path / "results", tmp_path / "img")
    assert (tmp_path / "results" / "summary.json").exists()
    assert len(list((tmp_path / "img").glob("*.png"))) == 8
    page = write_dashboard(result, tmp_path / "docs").read_text(encoding="utf-8")
    for fig_id in ("duck", "duration", "hist_1h", "trend_3h", "profile", "midday", "irre", "storage_energy"):
        assert f'"{fig_id}"' in page
    assert "NaN" not in page and "%%" not in page
    assert (tmp_path / "docs" / "annual.csv").exists()


def test_cli_offline_end_to_end(tmp_path, monkeypatch):
    """Synthetic pse-opendata cache files (the layout of the real cache); no network is touched (--offline)."""
    monkeypatch.setattr(analysis, "IRRE_HORIZONS", [0.25, 1.0, 2.0])
    monkeypatch.setattr(analysis, "START_OFFSETS_H", (0.0,))
    monkeypatch.setattr(cli, "SEAM_SHARES", (0.0,))
    cache = MonthCache(tmp_path / "data")
    old = synthetic_frame("2024-06-01", "2024-06-14", freq="1h")
    write_months(cache, "legacy", "PL_WYK_KSE", old, get_legacy_report("PL_WYK_KSE").field_names, "1h",
                 {"demand": old["demand"], "jwcd": old["conv"], "njwcd": old["pv"] + old["wind"],
                  "swm_p": old["net_import"], "swm_np": 0.0})
    write_months(cache, "legacy", "PL_GEN_WIATR", old, ["wind", "pv"], "1h", {"wind": old["wind"], "pv": old["pv"]})
    new = synthetic_frame("2024-06-14", "2024-09-01")
    write_months(cache, "api", "his-wlk-cal", new, get_report("his-wlk-cal").field_names, "15min",
                 {"demand": new["demand"], "pv": new["pv"], "wi": new["wind"], "jg": new["conv"],
                  "jnwrb": new["pv"] + new["wind"], "swm_p": new["net_import"], "swm_np": 0.0})
    args = ["--data-dir", str(tmp_path / "data"), "--offline", "--today", "2024-08-31", "--legacy-start",
            "2024-06-01", "--base-year", "2024"]
    assert cli.main(["report", *args, "--results", str(tmp_path / "results"), "--no-figures"]) == 0
    summary = json.loads((tmp_path / "results" / "summary.json").read_text(encoding="utf-8"))
    assert summary["meta"]["history_start"] == "2024-06"
    assert cli.main(["dashboard", *args, "--out", str(tmp_path / "docs")]) == 0
    assert (tmp_path / "docs" / "index.html").exists()
    # a missing legacy month stops the run unless gaps are allowed
    cache.path("legacy", "PL_GEN_WIATR", date(2024, 6, 1)).unlink()
    assert cli.main(["report", *args, "--results", str(tmp_path / "r2"), "--no-figures"]) == 2


def write_months(cache: MonthCache, source: str, name: str, frame: pd.DataFrame, fields: list[str], step: str,
                 values: dict) -> None:
    """Store ``values`` on the index of ``frame`` (interval starts, UTC) as monthly pse-opendata cache files."""
    out = time_columns(frame.index, pd.Timedelta(step))
    for f in fields:
        v = values.get(f, np.nan)
        out[f] = v.to_numpy() if isinstance(v, pd.Series) else v
    months = pd.Series([d.replace(day=1) for d in out["business_date"]])
    for first, part in out.groupby(months.to_numpy()):
        last = (pd.Timestamp(first) + pd.offsets.MonthEnd(0)).date()
        cache.write(source, name, first, part.reset_index(drop=True), fetched_utc=pd.Timestamp("2026-01-01", tz="UTC"),
                    first_day=first, last_day=last)
