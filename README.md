# flight-log-analyzer

[![CI](https://github.com/sajidkabir/flight-log-analyzer/actions/workflows/ci.yml/badge.svg)](https://github.com/sajidkabir/flight-log-analyzer/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/)

Every drone pilot has a folder of flight logs nobody reads. The
battery that sagged, the motor that worked harder than its brothers,
the vibration that was quietly eating a bearing: all of it is in the
log, buried in columns. flight-log-analyzer reads a flight log CSV
and answers in plain English: how long, how high, how far, and is
anything wrong?

Pure standard library, no dependencies. Works on PX4 ulog2csv
exports, DJI flight record CSVs, Betaflight blackbox CSVs, and any
generic CSV with obvious headers. Columns are detected automatically
and missing channels are tolerated: you get every metric your log
can support, and nothing invented.

## Install

```bash
pip install flight-log-analyzer
```

Debian/Ubuntu apt package: https://sajidkabir.github.io/apt/

Or from source:

```bash
git clone https://github.com/sajidkabir/flight-log-analyzer.git
cd flight-log-analyzer
pip install -e .
```

## Usage

```bash
flight-log-analyzer my-flight.csv
flight-log-analyzer my-flight.csv --json
fla my-flight.csv          # short alias

# Several logs, oldest first: trend health across flights
fla flight1.csv flight2.csv flight3.csv flight4.csv
```

Real output on the bundled sample (a synthetic 4-minute flight, see
`examples/`):

```text
Flight log report: examples/sample_flight.csv
============================================================
Log format (detected):     generic CSV
Samples:                   241
Duration:                  240.0 s
Airborne time:             239.0 s
Takeoff at:                1.0 s
Landing at:                239.0 s
Max altitude:              64.0 m
Max climb rate:            4.4 m/s
Max descent rate:          3.9 m/s
Distance travelled:        2310 m
Max range from home:       120 m
Max speed:                 10.0 m/s
Average speed:             8.6 m/s
Battery start:             15.99 V
Battery end:               14.35 V
Lowest voltage:            14.27 V
Max sag under load:        0.83 V
Cells (estimated):         4S
Battery start:             100%
Battery end:               32%
Charge used (est.):        1083 mAh
Charge rate:               271 mAh/min
Energy used (est.):        16.48 Wh
Average power:             247 W
Peak current:              20.6 A
Hover power (est.):        269 W
Motor averages:            [1377.2, 1374.8, 1430.7, 1374.5]
Worst motor deviation:     3.0%
Vibration proxy:           0.96 m/s2

Health verdicts
------------------------------------------------------------
[ok]   Battery sag 0.83 V (0.21 V per cell) is healthy (under 0.25 V per cell).
[ok]   Landed at 3.59 V per cell, above the 3.5 V comfort line.
[ok]   Motors are balanced: worst motor is 3.0% from the average (flag threshold 10%).
[ok]   Vibration proxy 0.96 m/s2 is low (under 2.0). Props and frame look smooth.
```

## What it checks

- Flight summary: duration, airborne time with takeoff and landing
  points, max altitude, climb and descent rates, distance travelled
  (GPS haversine when latitude/longitude exist, local xy integration
  otherwise), max range from home, max and average speed.
- GPS health when logged: worst and typical satellite count, HDOP,
  and PX4 horizontal accuracy (eph), with verdicts for thin locks.
- Battery: start/end/lowest voltage, estimated cell count, max sag
  under load (resting voltage minus lowest voltage at high current),
  charge used in mAh and hover power when current is logged.
  Verdict thresholds: sag under 0.25 V per cell healthy, 0.25 to
  0.45 ageing, over 0.45 retire the pack. Landing under 3.5 V per
  cell is flagged, under 3.3 V is a hard warning. Also energy used
  in Wh, charge rate in mAh per minute, and a battery internal
  resistance estimate in mOhm per cell, taken from the voltage step
  when current jumps between samples (median of at least 5 steps;
  no steps, no number). Under 8 mOhm per cell healthy, 8 to 15
  ageing, over 15 plan to retire. Pack size matters, so treat the
  bands as a guide and the trend across flights as the real signal.
- Motors: mean output per motor, flagging any motor averaging more
  than 10% away from the others (bent shaft, damaged prop, tired
  motor).
- Vibration: accelerometer magnitude spread as a proxy. Under
  2.0 m/s2 smooth, 2.0 to 5.0 moderate, over 5.0 something is loose
  or bent.
- Across flights: give several logs oldest first and the same
  metrics are trended flight to flight. Sag, internal resistance,
  motor deviation, vibration, hover power, landing voltage, and
  worst satellite count each get a stable, improving, or getting
  worse verdict, because one bad flight is noise and a steady
  drift is a part wearing out.

## Supported formats

| Source | How to get the CSV |
| --- | --- |
| PX4 | `ulog2csv` from pyulog, or Flight Review CSV download |
| DJI | Flight record CSV export (PhantomHelp, Airdata, DJI Fly export) |
| Betaflight | `blackbox_decode` from blackbox-tools |
| Generic | Any CSV with headers like time, altitude, speed, voltage, current |

Units are normalised automatically: PX4 and Betaflight microsecond
timestamps, Betaflight centivolt battery readings, PX4 NED altitude
sign, and 0-1 battery fraction are all handled.

## Web version

`web/flight-log-analyzer.html` is a single self-contained page: drag
a CSV onto it and get metric cards, altitude/voltage/speed charts,
and the same verdicts, parsed locally in your browser. Nothing is
uploaded anywhere. It includes a synthetic sample flight so it works
with no file at all.

## Limitations, honestly

- CSV only. Raw PX4 `.ulg`, ArduPilot `.bin`, and Betaflight `.bbl`
  files are not parsed yet; export to CSV first with the tools above.
- The bundled sample flight is synthetic, generated by
  `examples/make_sample.py`. It proves the pipeline, not real-world
  accuracy against your aircraft.
- Hover power is an estimate from low-speed airborne samples, and
  the vibration number is a proxy, not a spectrum analysis.
- Internal resistance needs current steps in the log. Smooth
  cruise logs may not have enough, and then it is simply absent.
  Trend order is the order you pass the files; the tool does not
  guess dates from filenames.
- Column detection is heuristic. Exotic headers may need renaming to
  something obvious (time, altitude, voltage, current).

## Development

```bash
pip install -e . pytest
pytest -q
```

## License

MIT. Built by Sajid Kabir Saji, aeronautical engineer. More tools at
[sajidkabir.com/tools](https://sajidkabir.com/tools).
