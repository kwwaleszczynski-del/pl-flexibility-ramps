"""Analysis frames built from the two PSE sources.

    quarter_hourly(api)        15-minute frame from the reports API (14 June 2024 onwards)
    hourly(api, legacy)        hourly frame: legacy export up to 13 June 2024, hourly means of the API afterwards
    add_redispatch(q, red)     PV and wind with the non-market redispatch (curtailment) of PSE added back

Columns (MW): demand, pv, wind, conv (domestic generation other than PV and wind), net_import (+ = import).
The index is the interval start in UTC on a complete grid; missing intervals are NaN.

Gross and net. Since June 2024 PSE publishes demand and generation net of the power plants' own needs; the legacy
export is gross. Both report demand as generation plus net import minus storage charging, so the step at the seam is
the own needs, which come almost entirely from thermal units. The legacy part is brought to the net basis of the API
by removing a share ``own_needs_share`` of its conventional generation (demand and conv alike; PV, wind and
exchange are unchanged). The default 7% comes from the PSE demand records of 9 January and 3 February 2026,
published as 27.6 GW net / 29.2 GW gross and 27.7 GW net / 29.3 GW gross: 1.6 GW of own needs against 21.5 and
20.9 GW of conventional generation in those quarter-hours of the API (6.9% and 7.1%). The excess demand step at
midnight on 13/14 June 2024 gives 6.5%. The analysis also reports no correction and the range 3.5-10%.

Usage:
    q = quarter_hourly(api_frame)
    h = hourly(api_frame, legacy_frame)
"""
from __future__ import annotations

import pandas as pd

from flex_ramps.pse_api import API_START
from flex_ramps.ramps import TZ

COLUMNS = ["demand", "pv", "wind", "conv", "net_import"]
OWN_NEEDS_SHARE = 0.07    # power plants' own needs as a share of gross conventional generation (see above)


def _grid(frame: pd.DataFrame, step: str) -> pd.DataFrame:
    if frame.empty:
        return frame
    grid = pd.date_range(frame.index[0], frame.index[-1], freq=step, name="ts_utc")
    return frame.reindex(grid)


def quarter_hourly(api: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=api.index)
    out["demand"] = api["demand"]
    out["pv"] = api["pv"]
    out["wind"] = api["wind"]
    out["conv"] = api["jg"] + api["jnwrb"] - api["pv"] - api["wind"]
    out["net_import"] = api["swm_p"] + api["swm_np"]
    return _grid(out[COLUMNS].sort_index(), "15min")


def hourly_from_quarters(q: pd.DataFrame) -> pd.DataFrame:
    """Hourly means of complete hours (all four quarter-hours present)."""
    if q.empty:
        return q
    groups = q.resample("1h")
    mean = groups.mean()
    count = groups.count()
    return mean.where(count == 4)


def legacy_columns(legacy: pd.DataFrame, own_needs_share: float = OWN_NEEDS_SHARE) -> pd.DataFrame:
    """Legacy (gross) columns on the net basis of the API: own needs = ``own_needs_share`` x gross conventional
    generation, removed from demand and from conventional generation."""
    gross_conv = legacy["jwcd"] + legacy["njwcd"] - legacy["pv"] - legacy["wind"]
    own_needs = own_needs_share * gross_conv
    out = pd.DataFrame(index=legacy.index)
    out["demand"] = legacy["demand"] - own_needs
    out["pv"] = legacy["pv"]
    out["wind"] = legacy["wind"]
    out["conv"] = gross_conv - own_needs
    out["net_import"] = legacy["swm_p"] + legacy["swm_np"]
    return out[COLUMNS]


def hourly(api: pd.DataFrame, legacy: pd.DataFrame | None, own_needs_share: float = OWN_NEEDS_SHARE) -> pd.DataFrame:
    seam = pd.Timestamp(API_START).tz_localize(TZ).tz_convert("UTC")
    parts = []
    if legacy is not None and not legacy.empty:
        old = legacy_columns(legacy, own_needs_share)
        parts.append(old[old.index < seam])
    q = quarter_hourly(api)
    if not q.empty:
        h = hourly_from_quarters(q)
        parts.append(h[h.index >= seam])
    if not parts:
        return pd.DataFrame(columns=COLUMNS, index=pd.DatetimeIndex([], tz="UTC", name="ts_utc"))
    out = pd.concat(parts).sort_index()
    out = out[~out.index.duplicated(keep="last")]
    return _grid(out, "1h")


def add_redispatch(q: pd.DataFrame, red: pd.DataFrame) -> pd.DataFrame:
    """PV and wind with the non-market redispatch volumes (MW reduced, columns pv_red and wind_red) added back.

    Intervals without a reported redispatch count as zero; demand, conv and exchange are left as observed."""
    out = q.copy()
    for col in ("pv", "wind"):
        out[col] = q[col] + red[f"{col}_red"].reindex(q.index).fillna(0.0)
    return out


def first_complete_month(frame: pd.DataFrame, columns=("demand", "pv", "wind"), min_coverage: float = 0.9) -> str | None:
    """First local month 'YYYY-MM' in which all ``columns`` cover at least ``min_coverage`` of the month's intervals."""
    ok = frame[list(columns)].notna().all(axis=1)
    if ok.empty:
        return None
    step = pd.Series(ok.index[1:] - ok.index[:-1]).mode().iloc[0] if len(ok) > 1 else pd.Timedelta("1h")
    loc = ok.index.tz_convert(TZ)
    count = ok.groupby([loc.year, loc.month]).sum()
    for (y, m), n in count.items():
        start = pd.Timestamp(y, m, 1).tz_localize(TZ)
        expected = (start + pd.offsets.MonthBegin(1) - start) / step
        if n >= min_coverage * expected:
            return f"{y:04d}-{m:02d}"
    return None


# PSE demand records published with both bases, (net MW, gross MW); see the module docstring
PSE_RECORDS = {"2026-01-09": (27600.0, 29200.0), "2026-02-03": (27700.0, 29300.0)}


def own_needs_checks(q: pd.DataFrame, legacy: pd.DataFrame | None, api: pd.DataFrame) -> dict:
    """Evidence for the own-needs share: the PSE records published as net and gross (share of conventional generation
    in the quarter-hour of the record), and the demand step at midnight 13/14 June 2024 against the median step of the
    same weekday in the 13 weeks on either side."""
    out = {}
    loc = q.index.tz_convert(TZ)
    for day, (net, gross) in PSE_RECORDS.items():
        part = q[loc.strftime("%Y-%m-%d") == day]
        if part.empty:
            continue
        i = part["demand"].idxmax()
        own = gross - net
        out[f"record_{day}"] = {"demand_mw": float(part.at[i, "demand"]), "conv_mw": float(part.at[i, "conv"]),
                                "own_needs_mw": own, "share": own / (float(part.at[i, "conv"]) + own)}
    if legacy is None or legacy.empty:
        return out
    h = hourly(api, legacy, own_needs_share=0.0)
    hl = h.index.tz_convert(TZ)
    step = (h["demand"].shift(-1) - h["demand"])[hl.hour == 23]
    days = pd.Series(pd.DatetimeIndex(step.index.tz_convert(TZ).date), index=step.index)
    seam_day = pd.Timestamp(API_START) - pd.Timedelta(days=1)
    at_seam = step[(days == seam_day).to_numpy()]
    if at_seam.empty or at_seam.isna().all():
        return out
    same_dow = (days.dt.day_of_week == seam_day.day_of_week) & ((days - seam_day).abs() <= pd.Timedelta(weeks=13)) \
        & (days != seam_day)
    reference = float(step[same_dow.to_numpy()].median())
    excess = float(at_seam.iloc[0]) - reference
    conv = float(legacy_columns(legacy, 0.0)["conv"].reindex(at_seam.index).iloc[0])
    out["midnight_step_2024_06_13"] = {"step_mw": float(at_seam.iloc[0]), "same_weekday_median_mw": reference,
                                       "excess_mw": excess, "conv_gross_mw": conv, "share": -excess / conv,
                                       "rank_most_negative": int((step < at_seam.iloc[0]).sum()) + 1,
                                       "midnight_steps": int(step.notna().sum())}
    return out
