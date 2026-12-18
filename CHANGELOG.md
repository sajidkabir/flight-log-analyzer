# Changelog

All notable changes to this project are documented here. The format
follows [Keep a Changelog](https://keepachangelog.com/), and versions
follow [Semantic Versioning](https://semver.org/).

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
