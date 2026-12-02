# pl-flexibility-ramps

![tests](https://github.com/kwwaleszczynski-del/pl-flexibility-ramps/actions/workflows/ci.yml/badge.svg)

**Dashboard: https://kwwaleszczynski-del.github.io/pl-flexibility-ramps/**

How much flexibility does the Polish power system need, and how fast is that need growing? This project measures
the **ramps of the residual load** (demand minus PV and wind) in Poland from public data of the transmission system
operator PSE, hourly since May 2020 and every 15 minutes since 14 June 2024: the distribution of 15-minute, 1-hour
and 3-hour changes, the evening ramp after sunset and the midday minimum that presses on must-run units. It then
applies a flexibility metric from the literature (IRRE) to a standard test system fed with the Polish net-load shape,
sizes the storage that would keep the ramps inside their usual range, and repeats both with 20% and 50% more PV.
The topic develops a thread of the author's master's thesis on the reliability of power systems with renewables,
where the classic adequacy indices (LOLE, EENS, ELCC) were set against the newer question of flexibility.

![mean summer residual load by hour of day](docs/img/duck_curve.png)

## The problem

Classic adequacy indices such as the loss of load expectation (LOLE) ask whether there is enough capacity to meet
the load. With a lot of solar and wind, a second question becomes as important: can the dispatchable part of the
system follow the *changes* of the load left over for it, and how far down can it go? PV empties the middle of the
day and leaves the evening peak in place, so the remaining units must ramp up quickly when the sun sets (the neck of
the "duck curve") and stay online, at minimum output, through a midday trough that keeps getting deeper. Neither
shows up in LOLE.

## Method

**Data.** Demand, PV and wind generation of the Polish power system (KSE) from two public PSE sources (details in
[Data source](#data-source-and-terms-of-use)): the legacy CSV export of www.pse.pl, hourly, until 13 June 2024, and
the reports API `his-wlk-cal`, every 15 minutes from 14 June 2024. PV generation appears in the legacy export during
2020, so the hourly history starts with the first complete month of PV data. Calendar periods are Polish local time.
For the hourly history the API values are averaged to complete clock hours; ramp statistics at 15 minutes use the
API period only.

**Gross and net.** Since June 2024 PSE publishes demand and generation *net* of the power plants' own needs; the
legacy export is *gross*. Both define demand as domestic generation plus net import minus storage charging, so the
step at the seam is the own needs, which come almost entirely from thermal units: demand and conventional generation
drop together, PV, wind and exchange do not. The legacy part is brought to the net basis of the API with a share
$`\beta`$ of its conventional generation $`C`$:

```math
D^{\mathrm{net}}_t = D^{\mathrm{gross}}_t - \beta \, C^{\mathrm{gross}}_t ,
\qquad
C^{\mathrm{net}}_t = (1 - \beta) \, C^{\mathrm{gross}}_t ,
\qquad
\beta = 0.07
```

$`\beta`$ comes from the two demand records that PSE published with both values, 27.6 GW net / 29.2 GW gross on
9 January 2026 and 27.7 GW net / 29.3 GW gross on 3 February 2026: 1.6 GW of own needs against 21.5 and 20.9 GW of
conventional generation in those quarter-hours of the API data (6.9% and 7.1%). The excess demand drop at midnight
of 13/14 June 2024, the steepest midnight step in the whole history, gives 6.5%. All level and ramp statistics of
the full years are also computed with $`\beta`$ = 0 (no correction), 3.5% and 10%
([`results/seam_sensitivity.csv`](results/seam_sensitivity.csv)). Without the correction the history was mixed:
gross until 13 June 2024, net afterwards.

**Residual load and ramps.** With demand $`D_t`$, PV output $`G^{\mathrm{PV}}_t`$ and wind output $`G^{\mathrm{W}}_t`$
(MW), the residual load and its ramp over horizon $`h`$ (15 minutes, 1 hour or 3 hours) are

```math
L_t = D_t - G^{\mathrm{PV}}_t - G^{\mathrm{W}}_t ,
\qquad
\Delta_h L_t = L_{t+h} - L_t
```

A ramp is labelled by its start $`t`$; ramps across missing data are dropped. Upward ramps are described by the
upper tail of the distribution (P95, P99, maximum), downward ramps by the lower tail (P5, P1, minimum).

**Evening ramp and lift.** For every day, the *evening ramp* is the steepest 1-hour and 3-hour rise of
$`L`$ starting in the four hours before sunset (sunset from the NOAA solar-position equations for 52.0° N,
19.4° E, the centre of Poland). The *lift* is the rise from the day's midday minimum (10:00-16:00) to the evening
peak (maximum between one hour before and four hours after sunset): the height of the duck's neck.

**Midday minimum and must-run.** For every day the lowest midday residual load is recorded together with what the
system did at that moment: conventional and other generation (total domestic generation minus PV and wind; API fields
`jg` + `jnwrb` - `pv` - `wi`, legacy `JWCD` + `nJWCD` - PV - wind, net basis) and the net exchange (`swm_p` +
`swm_np`). If
conventional units could follow the residual load down, the two would match; the gap is exported or, where the data
do not show it, curtailed.

**Trend.** All statistics are computed per calendar month and year. Trends are ordinary least-squares slopes over the
full years.

**Flexibility metric: IRRE.** The insufficient ramping resource expectation was introduced by Lannoye, Flynn and
O'Malley (2012) as the flexibility counterpart of the loss of load expectation: the expected number of observations
in which a system cannot meet a change of the net load. This project implements their high-level screening method
(Lannoye et al., IEEE PES General Meeting 2012) on a stylised system:

* *Fleet*: the 32 generating units of the IEEE Reliability Test System 1979 (3405 MW; unit sizes, MTTF and MTTR
  from RTS-79) with the operating data published with RTS-96: minimum stable output (Table 9), ramp rate and hot
  start-up time (Table 10). The six 50 MW hydro units are energy-limited (200 GWh a year, RTS-96 quarterly
  shares): they shave each day's highest net load and their unused capacity counts as instantaneous flexibility.
* *Net load*: the Polish 15-minute residual load of the reference year, scaled so that its peak demand equals the
  RTS peak of 2850 MW, $`\mathrm{NL}_t = s L_t`$ with $`s = 2850 / \max_t D_t`$.
* *Dispatch*: each observation in merit order (nuclear, coal, #6 oil steam and #2 oil turbines, by full-load heat
  rate); a marginal unit below its minimum stable output (MSO) is raised to it at the expense of the previous unit.
  Ramp limits, start-up costs and reserves do not enter the dispatch, as in the paper's merit-order method.
* *Flexibility* of unit $`r`$ over horizon $`i`$ (minutes), online and offline (paper's eq. 2-3), and the deficit:

```math
F^{\mathrm{on}}_{t,i,r} = \min\left(RR_r \, i ,\; P^{\max}_r - P_{t,r}\right) ,
\qquad
F^{\mathrm{off}}_{t,i,r} = \min\left(RR_r \,(i - T^{\mathrm{start}}_r) ,\; P^{\max}_r\right) \quad (i \ge T^{\mathrm{start}}_r)
```

```math
D_{t,i} = \left(\mathrm{NL}_{t+i} - \mathrm{NL}_t\right) - \sum_r F_{t,i,r} - F^{\mathrm{hydro}}_t - F^{\mathrm{storage}}
```

* *IRRE* counts the upward ramps with $`D_{t,i} > 0`$. Forced outages enter through the all-available state and the
  26 single-outage states of the thermal units, weighted by
  $`c_0 = \prod_r (1 - q_r)`$ and $`c_r = q_r \prod_{j \ne r} (1 - q_j)`$ (paper's eq. 5-7, $`q`$ the forced outage
  rate). Results are given as a percentage of upward ramps and as expected hours per year, for every horizon from
  15 minutes to 8 hours in 15-minute steps.
* *Knife edge at the start-up times*: an offline unit adds nothing at exactly its start-up time and its full ramp
  a quarter of an hour later, so IRRE at a single horizon jumps where a unit type becomes available. The results are
  therefore given as the curve over the horizons, as its mean over all 32 horizons, and with all start-up times
  shifted by -30, -15, +15 and +30 minutes and the net load scaled by 0.9 and 1.1
  ([`results/irre_sensitivity.csv`](results/irre_sensitivity.csv)).
* *Variants*: the RTS-96 data as published (the nuclear units may then ramp at 20 MW/min down to 100 MW), the
  nuclear units as must-run at full output (as in the RTS-GMLC update), and the RTS-96 fleet plus storage of the
  power found below, scaled by $`s`$, assumed available at all times (the paper's assumption for storage).

For comparison the loss of load expectation of the same fleet is computed from an exact capacity outage
probability table (the code reproduces the RTS-79 reference value of 9.394 h/year with the RTS-79 load model). To
compare years, each full year's hourly net-load shape is scaled in three ways: its peak demand to the RTS peak of
2850 MW, its P99.9 demand to 2850 MW, or its mean demand to the RTS-79 mean load of 1751 MW (the RTS-79 energy and
load factor). The
same RTS-79 fleet and capacity outage table drive the adequacy study
[pl-res-reliability-markov](https://github.com/kwwaleszczynski-del/pl-res-reliability-markov) (Markov weather
models, sequential Monte Carlo, ELCC of wind, PV and storage), which asks the adequacy question this project sets
against flexibility.

**How much storage.** For each day of the reference year a linear programme (HiGHS via SciPy) finds the smallest
storage power and, at that power, the smallest energy that keep all 15-minute, 1-hour and 3-hour ramps of the
residual load seen by the rest of the system inside a band, either the P5-P95 or the P1-P99 range of the reference
year's own ramps. With charge $`c_t`$, discharge $`d_t`$ and state of charge $`e_t`$:

```math
L'_t = L_t + c_t - d_t ,
\qquad
\underline{\Delta}_h \le L'_{t+h} - L'_t \le \overline{\Delta}_h ,
\qquad
e_t = e_{t-1} + \Delta t \left(\sqrt{\eta}\, c_t - d_t / \sqrt{\eta}\right)
```

with $`0 \le c_t, d_t \le P`$, $`0 \le e_t \le E`$, round-trip efficiency $`\eta = 0.85`$ and the state of charge
back at its starting level at the end of each day. Days are independent, so the largest daily power and the largest
daily energy together cover every day. The band stays fixed in the PV scenarios: it stands for the ramps the rest
of the system already handles.

**More PV.** The scenarios multiply the observed 15-minute PV profile of the reference year by 1.2 and 1.5 and keep
demand and wind as observed.

**Curtailment added back.** The PV and wind series are actual output, after PSE's non-market redispatch. A variant
of the reference-year analysis adds the redispatched volumes of the report `poze-redoze` (balancing and network
orders, 15 minutes) back to PV and wind before computing the residual load, the scenarios, the storage for the
observed P1-P99 band and IRRE ([`results/scenarios_curtailment_added.csv`](results/scenarios_curtailment_added.csv)).
Market-based curtailment, plants switching off at negative prices, is in no report and stays out.

**15-minute steps at full hours.** Until 30 September 2025 the day-ahead products were hourly, and unit schedules,
cross-border schedules and PSE's curtailment orders still change at full hours, so many large 15-minute changes are
steps from :45 to :00. The 15-minute statistics are also given without the steps that cross a full hour.

## Results

Snapshot of 21 October 2026 (data to the end of that day): hourly history from May 2020 (full years 2021-2025),
15-minute data from 14 June 2024, reference year for the 15-minute, IRRE and storage analysis 2025. All values are
on PSE's net basis (legacy history converted with $`\beta`$ = 7%, see [Method](#method)). All tables are in
[`results/`](results/).

### Ramps are getting steeper

| Hourly data | 2021 | 2022 | 2023 | 2024 | **2025** | 2026 (1 Jan-21 Oct) |
|---|---:|---:|---:|---:|---:|---:|
| PV share of demand | 2.8% | 5.7% | 8.4% | 10.9% | **12.1%** | 16.6% |
| Wind share of demand | 9.3% | 11.6% | 14.1% | 14.9% | **13.8%** | 12.8% |
| 1-hour rise, P99, GW | 2.38 | 2.35 | 2.45 | 2.83 | **3.17** | 3.46 |
| 1-hour fall, P1, GW | -1.62 | -1.68 | -1.88 | -2.24 | **-2.62** | -2.98 |
| 3-hour rise, P99, GW | 5.33 | 5.27 | 5.89 | 6.89 | **7.69** | 8.65 |
| Largest 3-hour rise, GW | 6.73 | 7.28 | 8.78 | 9.40 | **10.23** | 10.64 |
| Evening ramp (steepest 3-hour rise before sunset), mean of days, GW | 1.41 | 2.15 | 2.80 | 3.51 | **4.30** | 5.11 |
| Evening lift (midday minimum to evening peak), mean of days, GW | 2.06 | 3.66 | 5.16 | 6.44 | **7.42** | 9.13 |
| Midday minimum of the residual load, mean of days, GW | 17.0 | 14.8 | 12.4 | 11.1 | **10.5** | 8.9 |
| Days with a midday minimum below 5 GW | 0 | 0 | 13 | 25 | **34** | 56 |

**Between 2021 and 2025 the PV share of demand rose from 2.8% to 12.1%, and the ramps followed.** The P99 of hourly
rises grew by about 205 MW a year (OLS over the five full years), the P99 of 3-hour rises by about 630 MW a year, and
falls widened even faster than rises (the P1 of hourly changes by 255 MW a year): the morning drop as PV comes up is
now as much a flexibility task as the evening rise. The 2026 column covers only 1 January to 21 October, so it is not
comparable with full years; over the same window 2025 had a PV share of 14.3%, a 1-hour P99 of 3.21 GW, a mean
evening ramp of 4.68 GW, a lift of 8.30 GW, a mean midday minimum of 9.3 GW and 34 days below 5 GW, against 16.6%,
3.46 GW, 5.11 GW, 9.13 GW, 8.9 GW and 56 days in 2026 ([`results/same_window.csv`](results/same_window.csv)).

The gross-to-net conversion of the history matters for these numbers. With no correction the 2021-2023 values above
are those of a gross series, and the trends come out flatter: 175 MW a year for the hourly P99 and 555 MW a year
for the 3-hour P99. Over own-needs shares from 3.5% to 10% the slopes are 190-220 and 595-670 MW a year; the level
figures move more and are given below.

On 15-minute data, 2025 had rises of up to **2.39 GW in 15 minutes**, **4.84 GW in one hour** (both starting on
Sunday 21 September 2025 at 15:45) and **10.51 GW in three hours** (from 14:00 on 20 March 2025); the P99 values
were 1.00 GW, 3.24 GW and 7.79 GW. The largest 15-minute changes are mostly steps at full hours: all 20 largest
rises start at :45, as do 64% of the 350 largest, and 43% of those 350 are the step from 05:45 to 06:00 on
weekdays. On 21 September 2025 at 16:00, for example, both PSE's curtailment orders for PV and wind and the
cross-border schedule changed in one step. Without the steps across a full hour, the 15-minute P99 is 0.90 GW
instead of 1.00 GW and the largest rise 1.46 GW. The largest 15-minute fall, 2.77 GW from 17:45 on 19 June 2025
(Corpus Christi, a public holiday), is wind output jumping by 3.95 GW at 18:00, the hour at which the day-ahead price
turned positive: plants that had switched off at negative prices came back. The next largest fall is 1.78 GW.
Hourly averaging hides only a little of the 1-hour ramps: the 1-hour P99 on 15-minute data is 2% higher than on
hourly means, the largest 1-hour rise 5% higher.

![monthly ramp percentiles](docs/img/ramp_trend.png)

With **20% or 50% more PV** (2025 profiles, everything else fixed) the 1-hour P99 rises from 3.24 GW to 3.70 GW and
4.42 GW, the 3-hour P99 from 7.79 GW to 9.04 GW and 10.91 GW, and the largest 3-hour rise from 10.5 GW to 14.7 GW.
With PSE's non-market redispatch of 2025 (1.38 TWh of PV and wind) added back, the 3-hour P99 is 8.44 GW as built and
11.88 GW with 50% more PV.

![ramp distributions](docs/img/ramp_distributions.png)

### The evening ramp

The mean evening ramp about tripled between 2021 and 2025 (1.41 GW to 4.30 GW, about +715 MW a year) and the lift
from the midday minimum to the evening peak more than tripled (2.1 GW to 7.4 GW, +1.35 GW a year). The largest day
of 2025 needed 10.2 GW more residual load within three hours before sunset. On 15-minute data the 2025 mean evening
ramp is 5.15 GW (the hourly grid has fewer possible start times); with +50% PV it would be 7.33 GW, with a lift of
11.2 GW on an average day.

![evening ramp](docs/img/evening_ramp.png)

### The midday minimum and the must-run floor

The mean midday minimum of the residual load fell from 17.0 GW in 2021 to 10.5 GW in 2025, about 1.7 GW a year; its
lowest hourly value so far was 1.27 GW (Sunday 8 October 2023, 12:00), and on 15-minute data 2.19 GW (24 August
2025, 09:45). Conventional and other non-PV, non-wind generation did not go as far: at the daily midday minimum it
averaged 16.6 GW in 2021 and 12.0 GW in 2025, and its lowest hourly value in a year only went from 8.4 GW to 6.8 GW.
Until 2023 the two moved together (within 0.5 GW on average); since 2024 the conventional fleet stays above the
residual load at midday, by 1.2 GW on average in 2024, 1.5 GW in 2025 and 2.5 GW in 2026 so far, and the surplus is
exported (net export at that moment 1.0 GW in 2025 and 1.75 GW in 2026; the identity demand = generation + net
import holds in these reports only to within a few hundred MW). This is consistent with must-run pressure: units
kept online for the evening peak and for system services, together with combined heat and power, set a floor that
the midday residual load now regularly undercuts.

The days below 5 GW in 2023 and 2024 depend on the gross-to-net conversion: 7 and 20 without it, 8 and 24 with
3.5%, 18 and 30 with 10%. The decline of the midday minimum is 2.0 GW a year without the correction and 1.5 GW a
year with 10%.

![midday minimum](docs/img/midday_minimum.png)

With 50% more PV the 2025 residual load would fall below zero in 317 quarter-hours (to -3.9 GW) and the midday
minimum would drop below 5 GW on 180 days instead of 37. Both counts are on 15-minute data, where a short dip below
5 GW counts; on hourly means, as in the table above, 2025 has 34 such days. With PSE's non-market redispatch added
back, 2025 as built already has 67 days below 5 GW and a lowest residual load of 0.34 GW instead of 2.19 GW, and with
50% more PV the residual load falls below zero in 1,071 quarter-hours.

![duration curves](docs/img/duration_curves.png)

### IRRE on the RTS test system

| IRRE, % of upward ramps (expected hours a year) | 1 h | 2 h | 3 h | mean of 15 min-8 h |
|---|---:|---:|---:|---:|
| RTS-96 data, 2025 net load as built | 0.4 (16) | 11.2 (457) | 2.8 (115) | **1.02** |
| RTS-96 data, PV +20% | 1.2 (48) | 14.3 (578) | 5.8 (232) | 1.66 |
| RTS-96 data, PV +50% | 2.8 (113) | 19.1 (755) | 10.6 (415) | **2.84** |
| nuclear must-run, as built / PV +50% | 0.4 / 4.3 | 12.0 / 23.0 | 3.4 / 13.7 | 1.14 / 3.80 |
| RTS-96 data + storage (182 / 416 MW), as built / PV +50% | 0.0 / 0.0 | 2.2 / 1.8 | 0.4 / 1.2 | 0.12 / 0.17 |
| RTS-96 data, redispatch added back, as built / PV +50% | | 12.6 / 21.8 | | 1.26 / 3.59 |

The RTS fleet, dispatched in merit order against the Polish 2025 net-load shape, runs short mainly at the 1.25-3 hour
horizons and almost never beyond 3.5 hours. The single highest value, 11% of the upward ramps at exactly 2 hours,
is a knife edge: it sits at the start-up time of the oil steam units, which add nothing at that horizon and their
full output 15 minutes later, so at 2.25 hours IRRE is 0.5%. Shifting all start-up times by -30 to +30 minutes moves
the peak to 1.5-2.5 hours and its height from 4.7% to 17.6%; with the units starting 15 or 30 minutes earlier, IRRE
at 2 hours is 0.16%. Averaged over all horizons, IRRE is 1.02% as built (0.28-2.27% across the start-up shifts,
0.53-1.71% with the net load scaled by 0.9-1.1) and 2.84% with 50% more PV (1.21-5.01% and 1.82-4.05%). **More PV
raises the share of upward ramps the fleet cannot meet by a factor of 2.2 to 4.3 under every assumption tried; how
large that share is at any one horizon is set by the assumed start-up times.** The deficits fall in two windows: the
morning rise (ramps starting at 04:00-05:00) and the afternoon-to-evening rise (starting 12:00-17:00); none at
night. Storage at the power found below (the P1-P99 band, scaled to the RTS system: 182 MW as built, 416 MW with
+50% PV) removes most of the deficit.

The same fleet with each year's net-load shape (hourly data, horizons 1-8 hours) shows the difference between
adequacy and flexibility that motivated the thesis chapter, and how much of it depends on the scaling:

| Scaling of each year's net load | | 2021 | 2022 | 2023 | 2024 | 2025 |
|---|---|---:|---:|---:|---:|---:|
| peak demand = 2850 MW | LOLE, h/year | 9.4 | 6.7 | 5.0 | 1.8 | 2.4 |
| | IRRE, mean of 1-8 h, % | 0.50 | 0.43 | 0.69 | 0.97 | 1.67 |
| P99.9 demand = 2850 MW | LOLE, h/year | 11.5 | 8.2 | 6.5 | 2.7 | 4.6 |
| | IRRE, mean of 1-8 h, % | 0.52 | 0.47 | 0.77 | 1.11 | 2.01 |
| mean demand = 1751 MW (RTS-79 energy) | LOLE, h/year | 0.32 | 0.22 | 0.35 | 0.23 | 0.21 |
| | IRRE, mean of 1-8 h, % | 0.14 | 0.12 | 0.23 | 0.55 | 0.89 |

**IRRE rose between 2021 and 2025 under all three scalings, by a factor of 3.4 to 6.6. The fall of LOLE depends on
the scaling:** about three quarters with the peak scaling, 60% with the P99.9 scaling, and none with the RTS-79
energy, where LOLE stays below 0.4 hours a year in every year. Renewables put load into the ramps that drive IRRE in
every case; whether they also take it off the peak hours that drive LOLE depends on how a single peak hour is
treated.

![IRRE](docs/img/irre.png)

### How much storage

Storage that keeps every 15-minute, 1-hour and 3-hour ramp of 2025 inside the band of 2025 itself (worst day of the
year; in brackets the 95th percentile of the days):

| Band kept | PV as built | PV +20% | PV +50% |
|---|---:|---:|---:|
| P1-P99: power, GW | **1.67** (0.98) | 2.53 (1.73) | **3.82** (2.93) |
| P1-P99: energy, GWh | **2.16** (1.12) | 3.67 (2.65) | **7.91** (5.41) |
| P5-P95: power, GW | 2.67 (1.98) | 3.58 (2.78) | 4.96 (4.07) |
| P5-P95: energy, GWh | 4.92 (3.73) | 11.12 (6.26) | 20.56 (12.06) |
| Energy discharged in the year, P1-P99 / P5-P95, TWh | 0.14 / 0.93 | 0.44 / 1.82 | 1.42 / 3.76 |

The bands are those of 2025: 15 minutes -0.81 to +1.00 GW (P1-P99) or -0.55 to +0.64 GW (P5-P95), 1 hour -2.73 to
+3.24 GW or -1.83 to +2.26 GW, 3 hours -6.53 to +7.79 GW or -4.53 to +5.66 GW. **Cutting off the top and bottom
percent of 2025's ramps would have needed about 1.7 GW and 2.2 GWh of storage; with 50% more PV the same band needs
3.8 GW and 7.9 GWh**, and holding the tighter P5-P95 band with 50% more PV about 5 GW and 21 GWh. Energy grows faster
than power because with more PV the excess ramps last longer: the ratio of the largest daily energy to the largest
daily power rises from 1.3-1.8 hours as built to 2.1-4.1 hours with +50% PV. With PSE's non-market redispatch of 2025
added back, the same P1-P99 band of the observed ramps needs 1.94 GW and 2.98 GWh as built and 3.97 GW and 10.85 GWh
with 50% more PV.

![storage](docs/img/storage.png)

### Context: the PSE flexibility needs assessment

In July 2026 PSE published the first national flexibility needs assessment under Article 19e of Regulation (EU)
2019/943 (approved by the President of URE; ERAA 2024 data, hourly, 36 weather years x 15 outage draws). Its
Table 16 gives the hourly change of the residual load for 2030 and 2035. Compared with what was observed (MW/h):

| Hourly change of residual load | PSE 2030 | PSE 2035 | observed 2025 (hourly) | observed 2025 (15-minute data) | 2025 with PV +50% (hourly) |
|---|---:|---:|---:|---:|---:|
| P1 | -4,056 | -5,371 | -2,618 | -2,729 | -3,828 |
| P5 | -2,624 | -3,421 | -1,741 | -1,828 | |
| P95 | 3,165 | 3,937 | 2,212 | 2,257 | |
| P99 | 4,567 | 5,744 | 3,170 | 3,244 | 4,313 |
| maximum | 12,351 | 17,602 | 4,628 | 4,841 | 6,127 |

The observed 2025 P99 is about 70% of PSE's 2030 value, and 2025 with 50% more PV comes close to it. PSE's maxima
are far larger, as expected from 540 simulated years with forced outages and from a residual load that subtracts all
non-dispatchable generation, not only PV and wind, so the comparison is indicative. Other findings of the assessment
for scale: no uncovered downward ramping needs, uncovered upward ramping needs of about 6 GWh a year in 2030 and
56 GWh in 2035, RES curtailment of 0.81 TWh (2030) and 3.28 TWh (2035), and about 16 GWh of storage (roughly 8 GW of
2-hour, 4 GW of 4-hour or 2 GW of 8-hour storage) to reach the 2035 renewables target in all weather years. PSE
notes itself that hourly resolution underestimates ramping needs compared with 15 minutes; the observed difference
in 2025 is small for the P99 (2%) and larger for the extremes (5%). These values are copied from the report and
should be checked against its current version
([PSE, 29 July 2026](https://www.pse.pl/-/sprawozdanie-na-temat-szacowanych-potrzeb-w-zakresie-elastycznosci)).

The [dashboard](https://kwwaleszczynski-del.github.io/pl-flexibility-ramps/) shows all charts interactively in light
and dark mode, including a month-by-time-of-day map of when the system ramps, with annual and monthly tables and CSV
downloads.

## Limitations

- **Observed, not required.** The ramps are those the system actually ran, after exports, imports, curtailment and
  balancing actions; they describe the flexibility that was used, not the flexibility that would have been needed
  without those actions. Net exchange is shown at the midday minimum. PSE's non-market redispatch is added back in a
  variant for 2025 (1.38 TWh); market-based curtailment at negative prices is in no report and stays in the data, as
  on 19 June 2025.
- **Hourly history.** Before 14 June 2024 only hourly values exist, so 15-minute ramps cover two years and a bit.
  Hourly means smooth the steepest changes: in the reference year the largest 1-hour rise is about 5% higher on
  15-minute data than on hourly means.
- **Data definitions.** PSE reports PV and wind as totals of units on and off the balancing market; how the output
  of small distributed units is estimated is not documented in the reports. The legacy export is gross and the API
  net of the power plants' own needs, with no overlapping day; the legacy part is converted with one share of
  conventional generation for all of 2020-2024 (7%), which ignores changes in the fuel mix and in own-needs rates.
  The level statistics of 2021-2024 move with that share (see the results); the 2025 reference year does not.
- **Evening and midday windows.** Fixed windows (four hours before sunset, 10:00-16:00) and one sunset time for the
  whole country.
- **IRRE is a test-system exercise.** The fleet is the IEEE RTS, not the Polish fleet, and the merit-order dispatch
  is non-chronological, without reserves, minimum up and down times, ramp limits in the dispatch itself or
  interconnectors. Hot start-up times are used for every offline unit. The hydro units' headroom counts in full
  although their energy is limited, and storage in the IRRE variant is assumed available at any moment. The peaks of
  the IRRE curve sit at the start-up times of the oil steam units (2 h) and the smaller coal units (3 h), as the
  paper's test system shows peaks at its units' start-up times; their height depends on these assumptions, so the
  horizon mean and the start-up sensitivity carry the conclusions. Scaling the Polish net load to the RTS system
  keeps its shape, not the size ratio between ramps and units of the real system, and LOLE depends strongly on the
  scaling chosen.
- **15-minute steps.** Many of the largest 15-minute ramps are steps at full hours, where hourly schedules change;
  they are real changes of the residual load that some resource has to follow, but they say as much about market and
  scheduling granularity as about weather.
- **Storage sizing.** One day at a time with perfect foresight and the state of charge back at its start every
  day; no grid constraints, no market behaviour and no other flexibility reacting. The band is a choice (P5-P95 or
  P1-P99 of the reference year), not a technical limit of the Polish fleet. The worst day sets the requirement, so
  the power and energy figures are driven by a few extreme days; the P95 of the days is given as well.
- **More PV.** The scenarios scale the observed PV profile (same weather, same mix of orientations and the same
  curtailment pattern) and keep demand, wind and everything else fixed.

Grid codes, market rules and the planning documents quoted here change often and should be checked against current
sources before reusing these results.

## Data source and terms of use

All data are public information of **PSE S.A.** (Polskie Sieci Elektroenergetyczne, the Polish transmission system
operator), downloaded without a key:

| Source | Report / fields | Period | Meaning |
|---|---|---|---|
| reports API `https://api.raporty.pse.pl/api` | `his-wlk-cal`: `demand` | from 14 Jun 2024, 15 min | demand of the national power system, MW |
| | `pv`, `wi` | | total generation of PV and wind sources (units on and off the balancing market), MW |
| | `jg`, `jnwrb` | | generation of units active / not active on the balancing market; their sum is total domestic generation |
| | `swm_p`, `swm_np` | | balance of synchronous and asynchronous cross-border exchange, + = import |
| legacy CSV export `https://www.pse.pl/getcsv/-/export/csv/<report>/data_od/<from>/data_do/<to>` | `PL_WYK_KSE`: national demand, generation of JWCD and nJWCD units, exchange balances | hourly, until 13 Jun 2024 | |
| | `PL_GEN_WIATR`: generation of wind and PV sources | hourly, PV from 2020 | |
| reports API | `poze-redoze`: `pv_red_balance`, `pv_red_network`, `wi_red_balance`, `wi_red_network` | from 24 Sep 2024, 15 min | non-market redispatch (curtailment) of PV and wind for balancing and network constraints, MW |

Both sources are read with [pse-opendata](https://pypi.org/project/pse-opendata/). In the API `dtime_utc` is the
**end** of each 15-minute interval; the library converts it to the interval start. The legacy export serves local
dates and hours 1-24 (the spring day has no hour 2, the extra autumn hour is `2A`); every row is placed by its hour
label, and the export is requested one month at a time with a pause, because the server answers HTTP 429 to quick
series of requests. The download is about 17 MB and is cached as monthly Parquet files in `data/`, which is not part
of the repository.

**Terms of use.** PSE publishes conditions for re-using public sector information
([www.pse.pl, BIP, "Ponowne wykorzystywanie informacji sektora publicznego"](https://www.pse.pl/bip/ponowne-wykorzystanie-informacji-publicznej),
checked on 21 October 2026).
They allow commercial and non-commercial re-use of information published on www.pse.pl free of charge, on condition
that the user names the source and the date the information was obtained, removes the PSE logo, and, when the
information has been processed, tells recipients that it was changed and how, without misleading them. PSE accepts
no liability for processed information and notes that some materials may be protected by copyright or database
rights. The conditions are written for www.pse.pl; this project applies them to the reports API of the same operator
as well. Attribution as required:

> Information obtained from www.pse.pl (PSE S.A. reports `his-wlk-cal`, `PL_WYK_KSE` and `PL_GEN_WIATR`, state as
> of 31 October 2026; `poze-redoze`, state as of 2 December 2026). The information has been processed in whole or in
> part: residual load computed, converted from gross to net, aggregated to daily, monthly and annual statistics,
> combined across reports and used in models. It is not an official PSE publication.

The repository contains no raw PSE data, only derived statistics in `results/` and `docs/`.

## Usage

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"      # Linux/macOS: .venv/bin/python

python -m flex_ramps fetch                            # download the PSE data into data/ (the legacy part takes ~1-2 h)
python -m flex_ramps report                           # tables in results/, README figures in docs/img/
python -m flex_ramps dashboard --out docs             # static page docs/index.html
python -m flex_ramps report --offline --today 2026-10-21 --base-year 2025   # rebuild from the cache
pytest -q                                             # synthetic data, no network
```

```
src/flex_ramps/
  pse_api.py      his-wlk-cal through pse-opendata, data status
  pse_legacy.py   legacy CSV export through pse-opendata (PL_WYK_KSE, PL_GEN_WIATR), hourly history
  data.py         15-minute and hourly analysis frames
  ramps.py        residual load, ramps, duration curves, sunset, evening ramp, midday minima
  rts.py          IEEE RTS fleet, merit-order dispatch, IRRE, LOLE
  storage.py      daily linear programme for storage power and energy
  context.py      values quoted from the PSE flexibility needs assessment
  analysis.py     one pass of everything above, summary for results/summary.json
  figures.py      README figures (matplotlib)
  dashboard.py    static HTML page (Plotly.js), light and dark theme
  cli.py          fetch | report | dashboard
```

**GitHub Pages.** `docs/` holds a committed snapshot of the dashboard, so Pages can serve it directly
(Settings > Pages > Deploy from a branch, `main`, `/docs`). To keep it up to date, switch the Pages source to
GitHub Actions and set the repository variable `DASHBOARD_SCHEDULE` to `on`: the workflow
[`dashboard.yml`](.github/workflows/dashboard.yml) then rebuilds the page from PSE data every Monday (and on
Thursdays, which keeps its data cache from expiring); it can also be started by hand. The schedule is off by
default. A run that cannot complete the data deploys nothing and the next run resumes the download.

## References

- E. Lannoye, D. Flynn, M. O'Malley, "Evaluation of Power System Flexibility", *IEEE Transactions on Power Systems*
  27(2), 922-931, 2012, doi:10.1109/TPWRS.2011.2177280.
- E. Lannoye, D. Flynn, M. O'Malley, "Assessment of Power System Flexibility: A High-Level Approach", *IEEE PES
  General Meeting*, 2012, doi:10.1109/PESGM.2012.6345435.
- IEEE Subcommittee on the Application of Probability Methods, "IEEE Reliability Test System", *IEEE Transactions on
  Power Apparatus and Systems* PAS-98(6), 2047-2054, 1979.
- C. Grigg et al., "The IEEE Reliability Test System-1996", *IEEE Transactions on Power Systems* 14(3), 1010-1020,
  1999 (unit data tables at the [University of Washington PSTCA archive](https://adapt.ee.washington.edu/research/pstca/rts/pg_tcarts.htm)).
- C. Barrows et al., "The IEEE Reliability Test System: A Proposed 2019 Update", *IEEE Transactions on Power Systems*
  35(1), 119-127, 2020.
- R. Billinton, R. N. Allan, *Reliability Evaluation of Power Systems*, 2nd ed., Plenum, 1996.
- PSE S.A., *Sprawozdanie na temat szacowanych potrzeb w zakresie elastyczności w odniesieniu do lat 2030 i 2035 dla
  Krajowego Systemu Elektroenergetycznego*, 29 July 2026, [pse.pl](https://www.pse.pl/-/sprawozdanie-na-temat-szacowanych-potrzeb-w-zakresie-elastycznosci).
- NOAA Global Monitoring Laboratory, *General Solar Position Calculations* (sunset equations).

## License

Code: MIT, see [LICENSE](LICENSE). Data: PSE S.A. public information, see [Data source and terms of use](#data-source-and-terms-of-use).
