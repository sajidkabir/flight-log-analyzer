# Changelog

All notable changes to this project are documented here. The format
follows [Keep a Changelog](https://keepachangelog.com/), and versions
follow [Semantic Versioning](https://semver.org/).

## [0.2.0] - 2026-12-21

### Added

- Multi-log trend mode: pass several CSVs oldest first and battery
  sag, internal resistance, motor deviation, vibration, hover
  power, landing voltage, and worst satellite count are trended
  flight to flight with stable, improving, or getting worse
  verdicts, plus totals for airborne time, distance, and charge.
- GPS health: satellite count, HDOP, and PX4 eph detection
  (including vehicle_gps_position columns) with lock verdicts.
- Flight phases: airborne time, takeoff and landing points, max
  climb and descent rates, and max range from home.
- Energy used in Wh, average power, and charge rate in mAh/min.
- Battery internal resistance estimate in mOhm per cell from
  voltage steps at current jumps, reported only when at least
  5 usable steps exist.

## [0.1.0] - 2026-12-18

### Added

- CSV flight log parsing with automatic column detection for PX4
  ulog2csv, DJI CSV export, Betaflight blackbox CSV, and generic CSV.
- Metrics: duration, max altitude, distance (GPS haversine or local
  xy), speed, battery start/end/min voltage, sag under load, charge
  used, hover power estimate, motor imbalance, vibration proxy.
- Plain-English health verdicts with stated thresholds, text and
  `--json` output, `flight-log-analyzer` and `fla` commands.
- Synthetic sample flight in `examples/` and a browser version in
  `web/` that parses CSVs locally with drag and drop.
