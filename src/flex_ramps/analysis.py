"""One pass of the analysis: residual-load statistics on the hourly history and the 15-minute API period, IRRE on
the stylised RTS system, storage sizing and the comparison with the PSE flexibility needs assessment.

Usage:
    result = analyse(quarter_frame, hourly_frame, base_year=2025, meta={...})
    result.summary()
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from flex_ramps import context, rts, storage
from flex_ramps.data import add_redispatch, hourly_from_quarters
from flex_ramps.ramps import (
    HORIZONS,
    TZ,
    distribution,
    duration_curves,
    evening_ramps,
    midday_minima,
    monthly_profile,
    period_keys,
    ramp,
    ramp_table,
    residual_load,
    trend,
)

PV_SCALES = (1.0, 1.2, 1.5)
BANDS = {"P5-P95": (0.05, 0.95), "P1-P99": (0.01, 0.99)}
IRRE_HORIZONS = [0.25 * i for i in range(1, 33)]     # 15 minutes to 8 hours in 15-minute steps
IRRE_YEAR_HORIZONS = [float(i) for i in range(1, 9)]  # hourly data: 1 to 8 hours
START_OFFSETS_H = (-0.5, -0.25, 0.0, 0.25, 0.5)        # sensitivity of IRRE to the start-up times
LOAD_SCALES = (0.9, 1.1)                               # sensitivity of IRRE to the scaling of the net load
SEAM_SHARES = (0.0, 0.035, 0.07, 0.10)                 # own-needs shares for the gross/net seam sensitivity
SEAM_METRICS = ("pv_share", "ramp1h_p99", "ramp1h_p01", "ramp3h_p99", "evening3h_mean", "lift_mean",
                "midday_min_mean", "days_below_5gw", "conv_at_midday_min", "export_at_midday_min")
HOURLY_HORIZONS = {"1h": pd.Timedelta("1h"), "3h": pd.Timedelta("3h")}
MIDDAY_THRESHOLDS = {"5gw": 5000.0, "3gw": 3000.0}
FULL_COVERAGE = 0.97
HIST_BINS = {"15min": 50.0, "1h": 200.0, "3h": 500.0}
log = logging.getLogger(__name__)


@dataclass
class Analysis:
    meta: dict
    base_year: int
    annual: pd.DataFrame
    monthly: pd.DataFrame
    duration: pd.DataFrame
    histograms: pd.DataFrame
    profile: pd.DataFrame
    duck: pd.DataFrame
    evening: pd.DataFrame
    midday: pd.DataFrame
    scenarios: pd.DataFrame
    irre_curve: pd.DataFrame
    irre_years: pd.DataFrame
    deficit_hours: pd.DataFrame
    storage: pd.DataFrame
    storage_daily: pd.DataFrame
    trends: dict = field(default_factory=dict)
    context: pd.DataFrame = field(default_factory=pd.DataFrame)
    extremes: dict = field(default_factory=dict)
    irre_sensitivity: pd.DataFrame = field(default_factory=pd.DataFrame)
    seam_sensitivity: pd.DataFrame = field(default_factory=pd.DataFrame)
    curtailment: pd.DataFrame = field(default_factory=pd.DataFrame)
    same_window: pd.DataFrame = field(default_factory=pd.DataFrame)
    quarter_detail: dict = field(default_factory=dict)

    def summary(self) -> dict:
        a, sc, st, ic = self.annual, self.scenarios, self.storage, self.irre_curve
        y = str(self.base_year)
        out = {"meta": self.meta, "base_year": self.base_year}
        if y in a.index:
            row = a.loc[y]
            out["base_year_stats"] = {k: _clean(row[k]) for k in row.index}
        out["trends"] = self.trends
        out["extremes"] = self.extremes
        out["scenarios"] = {f"pv_x{k:.1f}": {c: _clean(v) for c, v in sc.loc[k].items()} for k in sc.index}
        out["storage"] = [{c: _clean(v) for c, v in r.items()} for r in st.reset_index().to_dict("records")]
        pick = ic[ic["horizon_h"].isin([1.0, 2.0, 3.0, 4.0])]
        out["irre"] = [{c: _clean(v) for c, v in r.items()} for r in pick.to_dict("records")]
        peak = ic.loc[ic.groupby(["variant", "pv_scale"])["irre_pct"].idxmax()]
        out["irre_peak"] = [{c: _clean(v) for c, v in r.items()} for r in peak.to_dict("records")]
        out["irre_mean"] = [{"variant": v, "pv_scale": k, "irre_mean_pct": _clean(g["irre_pct"].mean())}
                            for (v, k), g in ic.groupby(["variant", "pv_scale"])]
        out["irre_years"] = [{c: _clean(v) for c, v in r.items()} for r in self.irre_years.reset_index().to_dict("records")]
        out["irre_sensitivity"] = [{c: _clean(v) for c, v in r.items()} for r in self.irre_sensitivity.to_dict("records")]
        out["curtailment_added"] = {f"pv_x{k:.1f}": {c: _clean(v) for c, v in r.items()}
                                    for k, r in self.curtailment.iterrows()}
        out["same_window"] = {str(k): {c: _clean(v) for c, v in r.items()} for k, r in self.same_window.iterrows()}
        out["quarter_detail"] = self.quarter_detail
        return out


def _clean(v):
    if isinstance(v, (np.floating, float)):
        return None if np.isnan(v) else round(float(v), 4)
    if isinstance(v, (np.integer,)):
        return int(v)
    return v


def _expected_intervals(keys: pd.Index, freq: str, step: pd.Timedelta) -> pd.Series:
    out = {}
    for k in keys.unique():
        y = int(k[:4])
        if freq == "year":
            a, b = pd.Timestamp(y, 1, 1), pd.Timestamp(y + 1, 1, 1)
        else:
            m = int(k[5:7])
            a = pd.Timestamp(y, m, 1)
            b = a + pd.offsets.MonthBegin(1)
        out[k] = (b.tz_localize(TZ) - a.tz_localize(TZ)) / step
    return pd.Series(out)


def _day_keys(days: pd.Index, freq: str) -> pd.Index:
    d = pd.DatetimeIndex(days)
    if freq == "year":
        return pd.Index([f"{y:04d}" for y in d.year])
    return pd.Index([f"{y:04d}-{m:02d}" for y, m in zip(d.year, d.month)])


def period_table(hourly: pd.DataFrame, quarter: pd.DataFrame, evening: pd.DataFrame, midday: pd.DataFrame,
                 freq: str) -> pd.DataFrame:
    """Residual-load and ramp statistics per local calendar year or month."""
    rl = residual_load(hourly)
    keys = period_keys(hourly.index, freq)
    ok = rl.notna()
    t = pd.DataFrame(index=keys.unique().sort_values())
    t["coverage"] = ok.groupby(keys).sum() / _expected_intervals(keys, freq, pd.Timedelta("1h"))
    for col in ("demand", "pv", "wind"):
        t[f"{col}_twh"] = hourly[col].where(ok).groupby(keys).sum() / 1e6
    t["pv_share"] = t["pv_twh"] / t["demand_twh"]
    t["wind_share"] = t["wind_twh"] / t["demand_twh"]
    t["rl_mean"] = rl.groupby(keys).mean()
    t["rl_min"] = rl.groupby(keys).min()
    t["rl_max"] = rl.groupby(keys).max()
    t["conv_min"] = hourly["conv"].groupby(keys).min()
    t = t.join(ramp_table(rl, HOURLY_HORIZONS, freq).add_prefix("ramp"))
    if not quarter.empty:
        q = ramp_table(residual_load(quarter), HORIZONS, freq).add_prefix("q_ramp")
        t = t.join(q)
    ek = _day_keys(evening.index, freq)
    t["evening3h_mean"] = evening["ramp_3h"].groupby(ek).mean()
    t["evening3h_p95"] = evening["ramp_3h"].groupby(ek).quantile(0.95)
    t["evening3h_max"] = evening["ramp_3h"].groupby(ek).max()
    t["evening1h_mean"] = evening["ramp_1h"].groupby(ek).mean()
    t["lift_mean"] = evening["lift"].groupby(ek).mean()
    t["lift_max"] = evening["lift"].groupby(ek).max()
    mk = _day_keys(midday.index, freq)
    t["midday_min_mean"] = midday["residual"].groupby(mk).mean()
    t["midday_min_min"] = midday["residual"].groupby(mk).min()
    for label, thr in MIDDAY_THRESHOLDS.items():
        t[f"days_below_{label}"] = (midday["residual"] < thr).groupby(mk).sum()
    t["conv_at_midday_min"] = midday["conv"].groupby(mk).mean()
    t["export_at_midday_min"] = (-midday["net_import"]).groupby(mk).mean()
    return t


def _histograms(series: dict[str, pd.Series]) -> pd.DataFrame:
    rows = []
    for name, (horizon, values) in series.items():
        v = values.dropna()
        if v.empty:
            continue
        w = HIST_BINS[horizon]
        edges = np.arange(np.floor(v.min() / w) * w, np.ceil(v.max() / w) * w + w, w)
        counts, edges = np.histogram(v, bins=edges)
        centers = 0.5 * (edges[:-1] + edges[1:])
        rows.append(pd.DataFrame({"series": name, "horizon": horizon, "center": centers,
                                  "share": counts / counts.sum()}))
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


def _duck(hourly: pd.DataFrame, months=(5, 6, 7, 8)) -> pd.DataFrame:
    """Mean residual load by local hour of day, May-August of each year (rows: year, columns: hour)."""
    rl = residual_load(hourly).dropna()
    loc = rl.index.tz_convert(TZ)
    sel = np.isin(loc.month, months)
    part = rl[sel]
    ploc = loc[sel]
    return part.groupby([ploc.year, ploc.hour]).mean().unstack()


def _year_slice(frame: pd.DataFrame, year: int) -> pd.DataFrame:
    loc = frame.index.tz_convert(TZ)
    return frame[loc.year == year]


def scenario_table(qb: pd.DataFrame, hb: pd.DataFrame) -> tuple[pd.DataFrame, dict[float, pd.Series]]:
    rows, rls = {}, {}
    for k in PV_SCALES:
        rl = residual_load(qb, k)
        rls[k] = rl
        row = {"pv_share": float((k * qb["pv"]).sum() / qb["demand"].sum()),
               "rl_min": float(rl.min()), "rl_max": float(rl.max()),
               "intervals_rl_below_0": float((rl < 0).sum())}
        for label, h in HORIZONS.items():
            d = distribution(ramp(rl, h))
            row.update({f"ramp{label}_{s}": d[s] for s in ("p01", "p05", "p95", "p99", "min", "max")})
        ev = evening_ramps(rl)
        row.update({"evening3h_mean": float(ev["ramp_3h"].mean()), "evening3h_p95": float(ev["ramp_3h"].quantile(0.95)),
                    "evening3h_max": float(ev["ramp_3h"].max()), "lift_mean": float(ev["lift"].mean())})
        mid = midday_minima(qb, rl)
        row.update({"midday_min_mean": float(mid["residual"].mean()), "midday_min_min": float(mid["residual"].min())})
        for label, thr in MIDDAY_THRESHOLDS.items():
            row[f"days_below_{label}"] = float((mid["residual"] < thr).sum())
        hrl = residual_load(hb, k)
        row.update({f"hourly_ramp1h_{s}": v for s, v in distribution(ramp(hrl, pd.Timedelta("1h"))).items()
                    if s in ("p01", "p99", "min", "max")})
        rows[k] = row
    out = pd.DataFrame.from_dict(rows, orient="index")
    out.index.name = "pv_scale"
    return out, rls


def storage_tables(rls: dict[float, pd.Series]) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows, daily = [], []
    for band, quantiles in BANDS.items():
        bands = storage.ramp_bands(rls[1.0], quantiles)
        for k, rl in rls.items():
            d = storage.size_storage(rl, bands)
            log.info("storage %s, PV x%.1f: %d days", band, k, len(d))
            s = storage.summarise(d)
            rows.append({"band": band, "pv_scale": k, **s,
                         **{f"band_{h}_lo": lo for h, (lo, _) in bands.items()},
                         **{f"band_{h}_hi": hi for h, (_, hi) in bands.items()}})
            daily.append(d.assign(band=band, pv_scale=k).reset_index())
    return pd.DataFrame(rows).set_index(["band", "pv_scale"]), pd.concat(daily, ignore_index=True)


def _net_load(rl: pd.Series, scale: float, label: str) -> pd.Series:
    nl = rl * scale
    if nl.isna().any():
        log.warning("IRRE %s: %d missing intervals filled by interpolation", label, int(nl.isna().sum()))
        nl = nl.interpolate(limit_area="inside").ffill().bfill()
    return nl


def irre_summary(t: pd.DataFrame) -> dict[str, float]:
    """IRRE at 2 hours, its peak over the horizons and the mean over all horizons computed (% of upward ramps)."""
    return {"irre_2h_pct": float(t.at[2.0, "irre_pct"]) if 2.0 in t.index else np.nan,
            "irre_peak_pct": float(t["irre_pct"].max()), "peak_horizon_h": float(t["irre_pct"].idxmax()),
            "irre_mean_pct": float(t["irre_pct"].mean())}


def irre_tables(qb: pd.DataFrame, rls: dict[float, pd.Series], storage_power: dict[float, float]
                ) -> tuple[pd.DataFrame, pd.DataFrame, dict[float, float], pd.DataFrame]:
    """IRRE by horizon for the fleet variants and PV scenarios, deficits by hour of day, LOLE, and the sensitivity
    of IRRE to the start-up times and to the scaling of the net load."""
    scale = rts.PEAK_LOAD_MW / float(qb["demand"].max())
    variants = {"RTS-96 data": rts.Fleet.rts(), "nuclear must-run": rts.Fleet.rts(nuclear_must_run=True)}
    rows, hours, lole, sens = [], [], {}, []
    cap, q = rts.rts_all_units()
    for k, rl in rls.items():
        nl = _net_load(rl, scale, f"PV x{k:.1f}")
        lole[k] = rts.lole_hours(nl.resample("1h").mean().dropna().to_numpy(), cap, q)
        runs = dict(variants)
        runs["RTS-96 data + storage"] = variants["RTS-96 data"]
        for name, fleet in runs.items():
            extra = storage_power.get(k, 0.0) * scale if name.endswith("storage") else 0.0
            t = rts.irre(nl, fleet, IRRE_HORIZONS, storage_mw=extra)
            rows.append(t.reset_index().assign(variant=name, pv_scale=k, storage_mw_rts=extra))
            if name == "RTS-96 data":
                for h in (2.0, 3.0):
                    d = rts.deficits(nl, fleet, h)
                    loc = d.index.tz_convert(TZ)
                    cnt = pd.Series(loc.hour).value_counts().reindex(range(24), fill_value=0)
                    hours.append(pd.DataFrame({"pv_scale": k, "horizon_h": h, "hour": range(24),
                                               "deficits": cnt.to_numpy()}))
        if k in (1.0, 1.5):
            for off in START_OFFSETS_H:
                t = rts.irre(nl, rts.Fleet.rts(start_offset_h=off), IRRE_HORIZONS)
                sens.append({"pv_scale": k, "kind": "start-up time offset, h", "value": off, **irre_summary(t)})
            for ls in LOAD_SCALES:
                t = rts.irre(_net_load(rl, scale * ls, f"PV x{k:.1f} x{ls}"), variants["RTS-96 data"], IRRE_HORIZONS)
                sens.append({"pv_scale": k, "kind": "net-load scale", "value": ls, **irre_summary(t)})
    curve = pd.concat(rows, ignore_index=True)
    curve["scale"] = scale
    return curve, pd.concat(hours, ignore_index=True), lole, pd.DataFrame(sens)


def year_scales(demand: pd.Series) -> dict[str, float]:
    """Ways of scaling a year's net load to the RTS-79 system: its peak demand, its P99.9 demand or its mean demand
    (the latter keeps the RTS-79 load factor) set equal to the RTS-79 peak or mean load."""
    return {"peak": rts.PEAK_LOAD_MW / float(demand.max()),
            "p99.9": rts.PEAK_LOAD_MW / float(demand.quantile(0.999)),
            "energy": rts.MEAN_LOAD_MW / float(demand.mean())}


def irre_by_year(hourly: pd.DataFrame, years: list[int]) -> pd.DataFrame:
    """IRRE (1-8 h, hourly data) and LOLE of the RTS fleet against each full year's net-load shape, for three
    scalings of the net load."""
    fleet = rts.Fleet.rts()
    cap, q = rts.rts_all_units()
    rows = []
    for y in years:
        h = _year_slice(hourly, y)
        rl = residual_load(h).interpolate(limit=3, limit_area="inside")
        if rl.isna().any() or len(rl) < 8700:
            log.warning("IRRE %d skipped: incomplete hourly data", y)
            continue
        for name, scale in year_scales(h["demand"]).items():
            nl = rl * scale
            t = rts.irre(nl, fleet, IRRE_YEAR_HORIZONS)
            row = {"year": str(y), "scaling": name, "scale": scale, "lole_h": rts.lole_hours(nl.to_numpy(), cap, q)}
            row.update({f"irre_pct_{int(hh)}h": t.at[hh, "irre_pct"] for hh in IRRE_YEAR_HORIZONS})
            row["irre_mean_pct"] = float(t["irre_pct"].mean())
            rows.append(row)
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows).set_index(["year", "scaling"])


def seam_sensitivity(variants: dict[float, pd.DataFrame], quarter: pd.DataFrame) -> pd.DataFrame:
    """Annual level and ramp statistics of the full years and their OLS slope for each own-needs share used to bring
    the legacy (gross) history to the net basis of the API."""
    rows = []
    for share, h in variants.items():
        rl = residual_load(h)
        annual = period_table(h, quarter, evening_ramps(rl), midday_minima(h, rl), "year")
        full = annual[annual["coverage"] >= FULL_COVERAGE]
        for metric in SEAM_METRICS:
            row = {"own_needs_share": share, "metric": metric, **full[metric].to_dict()}
            row["slope_per_year"] = trend(full[metric])["slope"]
            rows.append(row)
    return pd.DataFrame(rows).set_index(["own_needs_share", "metric"])


def curtailment_table(qb: pd.DataFrame, red: pd.DataFrame, rls: dict[float, pd.Series], scale: float) -> pd.DataFrame:
    """The base-year scenarios with PSE's non-market redispatch of PV and wind added back, the storage that keeps the
    ramps inside the P1-P99 band of the observed year, and the IRRE of the RTS fleet."""
    pot = add_redispatch(qb, red)
    table, prls = scenario_table(pot, hourly_from_quarters(pot))
    added = red["pv_red"].reindex(qb.index).fillna(0.0) + red["wind_red"].reindex(qb.index).fillna(0.0)
    table["redispatch_twh"] = float(added.sum() / 4e6)
    bands = storage.ramp_bands(rls[1.0], BANDS["P1-P99"])
    for k, rl in prls.items():
        s = storage.summarise(storage.size_storage(rl, bands))
        table.loc[k, "storage_power_p1p99_mw"] = s["power_max_mw"]
        table.loc[k, "storage_energy_p1p99_mwh"] = s["energy_max_mwh"]
        if k in (1.0, 1.5):
            t = rts.irre(_net_load(rl, scale, f"curtailment added, PV x{k:.1f}"), rts.Fleet.rts(), IRRE_HORIZONS)
            for c, v in irre_summary(t).items():
                table.loc[k, c] = v
    return table


def same_window(hourly: pd.DataFrame, base_year: int) -> pd.DataFrame:
    """Statistics of the base year and the next (incomplete) year over the same calendar window, 1 January to the
    last complete day of the next year, so that the partial year can be compared like for like."""
    nxt = residual_load(_year_slice(hourly, base_year + 1)).dropna()
    if nxt.empty:
        return pd.DataFrame()
    end = (nxt.index.max() + pd.Timedelta("1h")).tz_convert(TZ).normalize()   # midnight after the last full day
    rows = {}
    for y in (base_year, base_year + 1):
        a = pd.Timestamp(y, 1, 1).tz_localize(TZ)
        b = pd.Timestamp(y, end.month, end.day).tz_localize(TZ)
        h = hourly[(hourly.index >= a) & (hourly.index < b)]
        rl = residual_load(h)
        t = period_table(h, pd.DataFrame(), evening_ramps(rl), midday_minima(h, rl), "year")
        rows[str(y)] = t.iloc[0][["pv_share", "wind_share", "ramp1h_p99", "ramp1h_p01", "ramp3h_p99",
                                  "evening3h_mean", "lift_mean", "midday_min_mean", "days_below_5gw"]]
    out = pd.DataFrame(rows).T.astype(float)
    out.index.name = "year"
    out["window_end_exclusive"] = f"{end:%m-%d}"
    return out


def quarter_detail(rl: pd.Series, q: pd.DataFrame) -> dict:
    """15-minute ramps split by whether they cross a full hour (start at :45), where unit schedules and the hourly
    market products change, and the largest changes without those steps."""
    r = ramp(rl, HORIZONS["15min"]).dropna()
    loc = r.index.tz_convert(TZ)
    cross = np.asarray(loc.minute == 45)
    inner = r[~cross]
    top = r.sort_values(ascending=False).head(350)
    tl = top.index.tz_convert(TZ)
    fall = r.idxmin()
    dw = q["wind"].shift(-1) - q["wind"]

    def at(ts) -> str:
        return f"{pd.Timestamp(ts).tz_convert(TZ):%Y-%m-%d %H:%M}"

    return {
        "p99_all": float(r.quantile(0.99)), "p01_all": float(r.quantile(0.01)),
        "p99_within_hour": float(inner.quantile(0.99)), "p01_within_hour": float(inner.quantile(0.01)),
        "p99_across_hour": float(r[cross].quantile(0.99)),
        "max_within_hour": float(inner.max()), "max_within_hour_at": at(inner.idxmax()),
        "min_within_hour": float(inner.min()), "min_within_hour_at": at(inner.idxmin()),
        "top20_rises_across_hour": int((r.sort_values(ascending=False).head(20).index.tz_convert(TZ).minute
                                        == 45).sum()),
        "top350_share_across_hour": float((tl.minute == 45).mean()),
        "top350_share_weekday_0545": float(((tl.hour == 5) & (tl.minute == 45) & (tl.day_of_week < 5)).mean()),
        "largest_fall": float(r.min()), "largest_fall_at": at(fall),
        "largest_fall_wind_change": float(dw.loc[fall]),
        "second_largest_fall": float(r.drop(fall).min()), "second_largest_fall_at": at(r.drop(fall).idxmin()),
    }


def extremes(rl: pd.Series, horizons: dict[str, pd.Timedelta] = HORIZONS) -> dict:
    """Largest rise and fall per horizon and the lowest residual load, with their local start times."""
    def at(ts) -> str:
        return f"{pd.Timestamp(ts).tz_convert(TZ):%Y-%m-%d %H:%M}"

    out = {}
    for label, h in horizons.items():
        r = ramp(rl, h).dropna()
        if r.empty:
            continue
        out[label] = {"max": float(r.max()), "max_at": at(r.idxmax()), "min": float(r.min()), "min_at": at(r.idxmin())}
    v = rl.dropna()
    if not v.empty:
        out["residual_min"] = {"value": float(v.min()), "at": at(v.idxmin())}
        out["residual_max"] = {"value": float(v.max()), "at": at(v.idxmax())}
    return out


def context_table(annual: pd.DataFrame, scenarios: pd.DataFrame, base_year: int) -> pd.DataFrame:
    y = str(base_year)
    rows = []
    for stat in ("min", "p01", "p05", "p95", "p99", "max"):
        rows.append({
            "statistic": stat,
            "pse_fna_2030": context.PSE_FNA_RAMPS["2030"][stat],
            "pse_fna_2035": context.PSE_FNA_RAMPS["2035"][stat],
            f"observed_{y}_hourly": annual.at[y, f"ramp1h_{stat}"] if y in annual.index else np.nan,
            f"observed_{y}_15min_data": annual.at[y, f"q_ramp1h_{stat}"] if y in annual.index else np.nan,
            f"{y}_pv_x1.5_hourly": scenarios.at[1.5, f"hourly_ramp1h_{stat}"]
            if f"hourly_ramp1h_{stat}" in scenarios else np.nan,
        })
    return pd.DataFrame(rows).set_index("statistic")


def analyse(quarter: pd.DataFrame, hourly: pd.DataFrame, base_year: int, meta: dict | None = None,
            run_irre_years: bool = True, seam_variants: dict[float, pd.DataFrame] | None = None,
            redispatch: pd.DataFrame | None = None) -> Analysis:
    """Everything above in one pass. ``seam_variants`` maps own-needs shares to hourly frames built with them (for the
    gross/net sensitivity); ``redispatch`` is the 15-minute non-market redispatch of PV and wind (pv_red, wind_red)."""
    meta = dict(meta or {})
    rl_h = residual_load(hourly)
    evening = evening_ramps(rl_h)
    midday = midday_minima(hourly, rl_h)
    annual = period_table(hourly, quarter, evening, midday, "year")
    monthly = period_table(hourly, quarter, evening, midday, "month")
    full_years = [int(k) for k in annual.index if annual.at[k, "coverage"] >= FULL_COVERAGE]
    log.info("full years in the hourly history: %s", full_years)

    qb = _year_slice(quarter, base_year)
    hb = _year_slice(hourly, base_year)
    scenarios, rls = scenario_table(qb, hb)
    storage_summary, storage_daily = storage_tables(rls)
    p_cover = {k: storage_summary.at[("P1-P99", k), "power_max_mw"] for k in PV_SCALES}
    irre_curve, deficit_hours, lole, irre_sens = irre_tables(qb, rls, p_cover)
    scenarios["lole_h_rts"] = pd.Series(lole)
    irre_years = irre_by_year(hourly, full_years) if run_irre_years else pd.DataFrame()
    seam = seam_sensitivity(seam_variants, quarter) if seam_variants else pd.DataFrame()
    covered = redispatch is not None and not redispatch.empty and redispatch.index.min() <= qb.index.min()
    curtail = (curtailment_table(qb, redispatch, rls, rts.PEAK_LOAD_MW / float(qb["demand"].max()))
               if covered else pd.DataFrame())

    duration = duration_curves(rl_h)
    for k in PV_SCALES[1:]:
        duration[f"{base_year} PV +{(k - 1) * 100:.0f}%"] = duration_curves(residual_load(hb, k))[str(base_year)]
    first = str(full_years[0]) if full_years else None
    hist_series = {
        f"{base_year}": ("15min", ramp(rls[1.0], HORIZONS["15min"])),
        f"{base_year} PV +50%": ("15min", ramp(rls[1.5], HORIZONS["15min"])),
    }
    for label in ("1h", "3h"):
        hist_series[f"{base_year} {label}"] = (label, ramp(rls[1.0], HORIZONS[label]))
        hist_series[f"{base_year} PV +50% {label}"] = (label, ramp(rls[1.5], HORIZONS[label]))
        if first:
            h_first = residual_load(_year_slice(hourly, int(first)))
            hist_series[f"{first} hourly {label}"] = (label, ramp(h_first, HOURLY_HORIZONS[label]))
            hist_series[f"{base_year} hourly {label}"] = (label, ramp(residual_load(hb), HOURLY_HORIZONS[label]))

    full = annual.loc[[str(y) for y in full_years]]
    trends = {c: trend(full[c]) for c in ("ramp1h_p99", "ramp1h_p01", "ramp1h_max", "ramp3h_p99", "ramp3h_p01",
                                          "evening3h_mean", "evening3h_max", "lift_mean", "midday_min_mean",
                                          "rl_min", "days_below_5gw", "conv_at_midday_min", "export_at_midday_min",
                                          "pv_share") if c in full}
    meta.update({"full_years": full_years, "base_year": base_year})
    return Analysis(
        meta=meta, base_year=base_year, annual=annual, monthly=monthly, duration=duration,
        histograms=_histograms(hist_series), profile=monthly_profile(residual_load(quarter)) if not quarter.empty
        else pd.DataFrame(), duck=_duck(hourly), evening=evening, midday=midday, scenarios=scenarios,
        irre_curve=irre_curve, irre_years=irre_years, deficit_hours=deficit_hours, storage=storage_summary,
        storage_daily=storage_daily, trends=trends, context=context_table(annual, scenarios, base_year),
        extremes={f"{base_year}_15min": extremes(rls[1.0]),
                  f"{base_year}_pv_x1.5_15min": extremes(rls[1.5]),
                  "history_hourly": extremes(rl_h, HOURLY_HORIZONS)},
        irre_sensitivity=irre_sens, seam_sensitivity=seam, curtailment=curtail,
        same_window=same_window(hourly, base_year), quarter_detail=quarter_detail(rls[1.0], qb))
