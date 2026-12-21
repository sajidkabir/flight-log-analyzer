"""Parse drone flight log CSVs and produce a plain-English health report.

Supported exports (CSV only): PX4 ulog2csv, DJI flight record CSV,
Betaflight blackbox CSV, and generic CSVs with obvious headers.
Column detection is case-insensitive and tolerant of missing channels:
every metric is reported only when the data to compute it exists.
Pure standard library, no dependencies.
"""

import csv
import io
import math
import re
import statistics

# ---------------------------------------------------------------------------
# Column detection
# ---------------------------------------------------------------------------

def _norm(header):
    return re.sub(r"[^a-z0-9]", "", header.lower())


# Ordered alias lists per channel, matched against the normalised header.
# Substring rules come after exact aliases.
_ALIASES = {
    "time": ["time", "timestamp", "flytime", "osdflytime", "times",
             "timesec", "timeseconds", "elapsed", "elapsedtime", "t"],
    "altitude": ["altitude", "alt", "height", "osdheight", "osdaltitude",
                 "relativealtitude", "altitudem", "heightm", "altm",
                 "baroalt", "gpsaltitude", "osdheightm"],
    "speed": ["speed", "hspeed", "osdhspeed", "groundspeed", "velocity",
              "speedms", "hspeedms", "osdhspeedms"],
    "voltage": ["voltage", "vbat", "batteryvoltage", "battvoltage", "volt",
                "voltagev", "batteryvoltagev", "osdbatteryvoltage"],
    "current": ["current", "amps", "currenta", "batterycurrent", "amperage"],
    "batt_pct": ["batterypercent", "battpercent", "battery", "batterylevel",
                 "batterypct", "chargepercent", "osdbatterypercent"],
    "lat": ["latitude", "lat", "osdlatitude", "gpslat", "gpslatitude"],
    "lon": ["longitude", "lon", "lng", "osdlongitude", "gpslon",
            "gpslongitude"],
    "x": ["x", "localx", "positionx"],
    "y": ["y", "localy", "positiony"],
    "sats": ["satellites", "satellite", "satcount", "numsat", "numsats",
             "numsv", "gpsnum", "gpssatellites", "satellitesused",
             "osdgpsnum", "gpsnumsat"],
    "hdop": ["hdop", "gpshdop", "osdhdop"],
    "eph": ["eph", "gpseph", "hacc", "horizontalaccuracy"],
}

# PX4 ulog2csv headers, e.g. vehicle_local_position_0_x,
# battery_status_0_voltage_v, actuator_outputs_0_output[0]
_PX4_PATTERNS = [
    ("x", re.compile(r"vehiclelocalposition\d*x$")),
    ("y", re.compile(r"vehiclelocalposition\d*y$")),
    ("altitude", re.compile(r"vehiclelocalposition\d*z$")),  # NED: alt = -z
    ("voltage", re.compile(r"batterystatus\d*voltage")),
    ("current", re.compile(r"batterystatus\d*current")),
    ("batt_pct", re.compile(r"batterystatus\d*remaining")),
    ("sats", re.compile(r"(vehiclegpsposition|gpsposition)\d*satellitesused")),
    ("eph", re.compile(r"(vehiclegpsposition|gpsposition)\d*eph$")),
    ("hdop", re.compile(r"(vehiclegpsposition|gpsposition)\d*hdop$")),
]

_MOTOR_RE = re.compile(
    r"(motor|actuatoroutputs?\d*output|actuatormotors?\d*control|output)"
    r"\[?(\d+)\]?$"
)
_ACCEL_RE = re.compile(r"(accel|accsmooth|acc|accelerometer)(?:eration)?\[?([xyz012])\]?$")


def detect_columns(headers):
    """Map channel name -> original header, for the channels found.

    Motors and accel axes map to lists under "motors" and "accel".
    Also returns "format_hint" and "altitude_negated" metadata.
    """
    normed = {h: _norm(h) for h in headers}
    found = {}
    used = set()

    # PX4 patterns first: they are unambiguous.
    altitude_negated = False
    for header, n in normed.items():
        for channel, pattern in _PX4_PATTERNS:
            if channel not in found and pattern.search(n):
                found[channel] = header
                used.add(header)
                if channel == "altitude":
                    altitude_negated = True
                break

    for channel, aliases in _ALIASES.items():
        if channel in found:
            continue
        for alias in aliases:
            match = next(
                (h for h, n in normed.items() if n == alias and h not in used),
                None,
            )
            if match is not None:
                found[channel] = match
                used.add(match)
                break

    # Substring fallbacks for decorated headers like "OSD.height [m]".
    fallbacks = [
        ("time", ("flytime", "timestamp")),
        ("altitude", ("height", "altitude")),
        ("speed", ("hspeed", "groundspeed")),
        ("voltage", ("voltage", "vbat")),
        ("current", ("current",)),
        ("lat", ("latitude",)),
        ("lon", ("longitude",)),
        ("sats", ("satellite", "satcount", "gpsnum")),
        ("hdop", ("hdop",)),
    ]
    for channel, needles in fallbacks:
        if channel in found:
            continue
        for needle in needles:
            match = next(
                (h for h, n in normed.items()
                 if needle in n and h not in used),
                None,
            )
            if match is not None:
                found[channel] = match
                used.add(match)
                break

    motors = {}
    accel = {}
    for header, n in normed.items():
        if header in used:
            continue
        m = _MOTOR_RE.search(n)
        if m and ("motor" in n or "actuator" in n):
            motors[int(m.group(2))] = header
            continue
        a = _ACCEL_RE.search(n)
        if a:
            axis = a.group(2)
            axis = {"0": "x", "1": "y", "2": "z"}.get(axis, axis)
            accel[axis] = header

    if motors:
        found["motors"] = [motors[k] for k in sorted(motors)]
    if len(accel) >= 2:
        found["accel"] = [accel[k] for k in sorted(accel)]

    joined = " ".join(normed.values())
    if "vehiclelocalposition" in joined or "batterystatus" in joined:
        hint = "PX4 ulog2csv"
    elif "osd" in joined or "flytime" in joined:
        hint = "DJI CSV export"
    elif "accsmooth" in joined or "gyroadc" in joined or "loopiteration" in joined:
        hint = "Betaflight blackbox CSV"
    else:
        hint = "generic CSV"
    found["format_hint"] = hint
    found["altitude_negated"] = altitude_negated
    return found


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def _float(value):
    try:
        return float(str(value).strip().strip('"'))
    except (TypeError, ValueError):
        return None


def parse_csv(text):
    """Parse CSV text into {channel: [float|None, ...]} plus metadata."""
    # Skip comment lines some exporters prepend.
    lines = [ln for ln in text.splitlines()
             if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        raise ValueError("empty log: no rows found")
    reader = csv.DictReader(io.StringIO("\n".join(lines)))
    if not reader.fieldnames:
        raise ValueError("empty log: no header row found")
    headers = [h for h in reader.fieldnames if h is not None]
    columns = detect_columns(headers)
    rows = list(reader)
    if not rows:
        raise ValueError("log has a header but no data rows")

    series = {}
    for channel, header in columns.items():
        if channel in ("format_hint", "altitude_negated"):
            continue
        if isinstance(header, list):
            series[channel] = [
                [_float(row.get(h)) for row in rows] for h in header
            ]
        else:
            series[channel] = [_float(row.get(header)) for row in rows]

    if columns.get("altitude_negated") and "altitude" in series:
        series["altitude"] = [
            None if v is None else -v for v in series["altitude"]
        ]
    series["_format_hint"] = columns["format_hint"]
    series["_columns"] = {
        k: v for k, v in columns.items()
        if k not in ("format_hint", "altitude_negated")
    }
    _normalise_units(series)
    return series


def _clean(values):
    return [v for v in values if v is not None]


def _normalise_units(series):
    """Scale time to seconds and voltage to volts, in place."""
    if "time" in series:
        vals = _clean(series["time"])
        if len(vals) >= 2:
            span = max(vals) - min(vals)
            # PX4 timestamps are microseconds since boot or epoch;
            # Betaflight blackbox time is microseconds; some exports ms.
            if span > 1e7 or (vals[0] > 1e12):
                factor = 1e6
            elif span > 360000:  # > 100 hours in seconds: must be ms
                factor = 1e3
            else:
                factor = 1.0
            if factor != 1.0:
                series["time"] = [
                    None if v is None else v / factor
                    for v in series["time"]
                ]
    if "voltage" in series:
        vals = _clean(series["voltage"])
        if vals:
            med = statistics.median(vals)
            # Betaflight blackbox vbat is centivolts (1680 = 16.80 V).
            if med > 100:
                series["voltage"] = [
                    None if v is None else v / 100.0
                    for v in series["voltage"]
                ]
    if "batt_pct" in series:
        vals = _clean(series["batt_pct"])
        # PX4 remaining is a 0-1 fraction.
        if vals and max(vals) <= 1.0:
            series["batt_pct"] = [
                None if v is None else v * 100.0
                for v in series["batt_pct"]
            ]


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------

def _haversine_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _paired(a, b):
    return [(x, y) for x, y in zip(a, b) if x is not None and y is not None]


def analyze(series):
    """Compute metrics and verdicts from a parsed series dict."""
    n = max(
        (len(v) for k, v in series.items() if not k.startswith("_")),
        default=0,
    )
    time = series.get("time") or [float(i) for i in range(n)]
    tvals = _clean(time)
    duration = (max(tvals) - min(tvals)) if len(tvals) >= 2 else 0.0
    t0 = min(tvals) if tvals else 0.0
    rel_time = [None if t is None else t - t0 for t in time]

    metrics = {
        "format_hint": series.get("_format_hint", "generic CSV"),
        "samples": n,
        "duration_s": round(duration, 1),
        "channels_found": sorted(
            k for k in series if not k.startswith("_")
        ),
    }
    verdicts = []

    def verdict(level, text):
        verdicts.append({"level": level, "text": text})

    # Altitude
    alt = _clean(series.get("altitude") or [])
    if alt:
        metrics["max_altitude_m"] = round(max(alt), 1)
        metrics["min_altitude_m"] = round(min(alt), 1)

    # Flight phases and vertical rates. Airborne means at least 2 m
    # above the lowest altitude in the log, which works for both
    # relative altitude and GPS altitude exports.
    alt_series = series.get("altitude") or []
    if alt and len(alt_series) == len(rel_time):
        ground = min(alt)
        airborne = [
            (t, a) for t, a in zip(rel_time, alt_series)
            if t is not None and a is not None and a - ground >= 2.0
        ]
        if airborne:
            metrics["takeoff_time_s"] = round(airborne[0][0], 1)
            metrics["landing_time_s"] = round(airborne[-1][0], 1)
            # Integrate time spent airborne, sample by sample, so a
            # log with a long ground idle does not inflate flight time.
            air_time = 0.0
            pairs_ta = [(t, a) for t, a in zip(rel_time, alt_series)
                        if t is not None and a is not None]
            for i in range(len(pairs_ta) - 1):
                dt = pairs_ta[i + 1][0] - pairs_ta[i][0]
                if 0 < dt < 60 and pairs_ta[i][1] - ground >= 2.0:
                    air_time += dt
            metrics["airborne_time_s"] = round(air_time, 1)
        # Vertical rate from a short centred difference (about 2 s
        # each side when the sample rate allows) to damp baro noise.
        pairs_ta = [(t, a) for t, a in zip(rel_time, alt_series)
                    if t is not None and a is not None]
        rates = []
        for i in range(len(pairs_ta)):
            j = i
            while j + 1 < len(pairs_ta) and pairs_ta[j + 1][0] - pairs_ta[i][0] <= 2.0:
                j += 1
            if j > i:
                dt = pairs_ta[j][0] - pairs_ta[i][0]
                if dt >= 0.5:
                    rates.append((pairs_ta[j][1] - pairs_ta[i][1]) / dt)
        if rates:
            metrics["max_climb_ms"] = round(max(rates), 1)
            metrics["max_descent_ms"] = round(abs(min(rates)), 1)

    # Distance and derived speed
    distance = None
    if "lat" in series and "lon" in series:
        pts = [(la, lo) for la, lo in zip(series["lat"], series["lon"])
               if la is not None and lo is not None
               and abs(la) > 0.001 and abs(lo) > 0.001]
        if len(pts) >= 2:
            distance = sum(
                _haversine_m(*pts[i], *pts[i + 1])
                for i in range(len(pts) - 1)
            )
    if distance is None and "x" in series and "y" in series:
        pts = _paired(series["x"], series["y"])
        if len(pts) >= 2:
            distance = sum(
                math.hypot(pts[i + 1][0] - pts[i][0],
                           pts[i + 1][1] - pts[i][1])
                for i in range(len(pts) - 1)
            )
    if distance is not None:
        metrics["distance_m"] = round(distance, 1)

    # Farthest point from the first recorded position (home proxy).
    max_range = None
    if "lat" in series and "lon" in series:
        pts = [(la, lo) for la, lo in zip(series["lat"], series["lon"])
               if la is not None and lo is not None
               and abs(la) > 0.001 and abs(lo) > 0.001]
        if len(pts) >= 2:
            max_range = max(_haversine_m(pts[0][0], pts[0][1], la, lo)
                            for la, lo in pts)
    if max_range is None and "x" in series and "y" in series:
        pts = _paired(series["x"], series["y"])
        if len(pts) >= 2:
            max_range = max(math.hypot(x - pts[0][0], y - pts[0][1])
                            for x, y in pts)
    if max_range is not None:
        metrics["max_range_from_home_m"] = round(max_range, 1)

    # GPS health: satellite count and dilution / accuracy, when logged.
    sats = [v for v in _clean(series.get("sats") or []) if v > 0]
    if sats:
        metrics["sats_min"] = int(min(sats))
        metrics["sats_median"] = int(statistics.median(sats))
        if min(sats) < 7:
            verdict("bad", "GPS dropped to %d satellites (under 7). "
                    "Position hold is unreliable down there; check "
                    "antenna placement and shielding." % min(sats))
        elif statistics.median(sats) < 10:
            verdict("warn", "GPS median %d satellites is thin (under "
                    "10). Fine in open sky, risky near buildings or "
                    "trees." % statistics.median(sats))
        else:
            verdict("ok", "GPS held %d satellites at worst, %d "
                    "typical. Healthy lock."
                    % (min(sats), statistics.median(sats)))
    hdop = [v for v in _clean(series.get("hdop") or []) if v > 0]
    if hdop:
        metrics["hdop_median"] = round(statistics.median(hdop), 2)
        metrics["hdop_max"] = round(max(hdop), 2)
        if max(hdop) > 2.5:
            verdict("warn", "HDOP peaked at %.2f (over 2.5). GPS "
                    "position was sloppy at that point in the flight."
                    % max(hdop))
        else:
            verdict("ok", "HDOP stayed at or under %.2f. GPS geometry "
                    "was good." % max(hdop))
    eph = [v for v in _clean(series.get("eph") or []) if v > 0]
    if eph:
        metrics["eph_median_m"] = round(statistics.median(eph), 2)
        metrics["eph_max_m"] = round(max(eph), 2)

    speed = _clean(series.get("speed") or [])
    if speed:
        metrics["max_speed_ms"] = round(max(speed), 1)
        metrics["avg_speed_ms"] = round(statistics.fmean(speed), 1)
    elif distance is not None and duration > 0:
        metrics["avg_speed_ms"] = round(distance / duration, 1)

    # Battery
    volt = series.get("voltage") or []
    vvals = _clean(volt)
    current = series.get("current") or []
    cvals = _clean(current)
    if vvals:
        head = _clean(volt[: max(1, len(volt) // 20)]) or vvals[:1]
        tail = _clean(volt[-max(1, len(volt) // 20):]) or vvals[-1:]
        metrics["voltage_start_v"] = round(statistics.median(head), 2)
        metrics["voltage_end_v"] = round(statistics.median(tail), 2)
        metrics["voltage_min_v"] = round(min(vvals), 2)
        # Sag: resting-ish voltage (lowest-current quartile) minus the
        # lowest voltage seen under heavy load (top current quartile).
        sag = None
        pairs = _paired(volt, current)
        if len(pairs) >= 8:
            currents_sorted = sorted(c for _, c in pairs)
            lo = currents_sorted[len(currents_sorted) // 4]
            hi = currents_sorted[3 * len(currents_sorted) // 4]
            rest = [v for v, c in pairs if c <= lo]
            load = [v for v, c in pairs if c >= hi]
            if rest and load:
                sag = statistics.median(rest) - min(load)
        if sag is None:
            sag = metrics["voltage_start_v"] - min(vvals)
        metrics["max_sag_v"] = round(sag, 2)
        cells = max(1, round(metrics["voltage_start_v"] / 4.2))
        metrics["cells_estimate"] = cells
        per_cell_sag = sag / cells
        if per_cell_sag < 0.25:
            verdict("ok", "Battery sag %.2f V (%.2f V per cell) is healthy "
                    "(under 0.25 V per cell)." % (sag, per_cell_sag))
        elif per_cell_sag < 0.45:
            verdict("warn", "Battery sag %.2f V (%.2f V per cell) is "
                    "noticeable (0.25 to 0.45 V per cell). The pack may "
                    "be ageing or undersized for this load."
                    % (sag, per_cell_sag))
        else:
            verdict("bad", "Battery sag %.2f V (%.2f V per cell) is severe "
                    "(over 0.45 V per cell). Retire or downrate this pack; "
                    "it risks a brownout under punch-out."
                    % (sag, per_cell_sag))
        end_per_cell = metrics["voltage_end_v"] / cells
        if end_per_cell < 3.3:
            verdict("bad", "Landed at %.2f V per cell, below the 3.3 V "
                    "floor. Flying packs this low shortens their life."
                    % end_per_cell)
        elif end_per_cell < 3.5:
            verdict("warn", "Landed at %.2f V per cell, under the 3.5 V "
                    "comfort line. Land a little earlier."
                    % end_per_cell)
        else:
            verdict("ok", "Landed at %.2f V per cell, above the 3.5 V "
                    "comfort line." % end_per_cell)

    pct = _clean(series.get("batt_pct") or [])
    if pct:
        metrics["battery_start_pct"] = round(pct[0], 0)
        metrics["battery_end_pct"] = round(pct[-1], 0)

    # Charge and power
    if cvals and duration > 0:
        pairs = _paired(rel_time, current)
        mah = 0.0
        for i in range(len(pairs) - 1):
            dt = pairs[i + 1][0] - pairs[i][0]
            if 0 < dt < 60:
                mah += 0.5 * (pairs[i][1] + pairs[i + 1][1]) * dt / 3.6
        metrics["charge_used_mah"] = round(mah, 0)
        metrics["max_current_a"] = round(max(cvals), 1)
        if duration > 0:
            metrics["charge_per_min_mah"] = round(mah / (duration / 60.0), 0)
    if vvals and cvals and duration > 0:
        # Energy used: integrate V*I over time (trapezoid).
        triples = [(t, v, c) for t, v, c in zip(rel_time, volt, current)
                   if t is not None and v is not None and c is not None]
        watt_seconds = 0.0
        for i in range(len(triples) - 1):
            dt = triples[i + 1][0] - triples[i][0]
            if 0 < dt < 60:
                p0 = triples[i][1] * triples[i][2]
                p1 = triples[i + 1][1] * triples[i + 1][2]
                watt_seconds += 0.5 * (p0 + p1) * dt
        if watt_seconds > 0:
            metrics["energy_used_wh"] = round(watt_seconds / 3600.0, 2)
            metrics["avg_power_w"] = round(watt_seconds / duration, 0)

    # Battery internal resistance from current steps. When current
    # jumps between neighbouring samples, the instant voltage change
    # is mostly ohmic: R = -dV/dI. The median over many steps is far
    # more robust than a V-I regression, which the falling state of
    # charge contaminates. Reported per cell; pack size matters, so
    # treat the verdict bands as a guide, not a lab measurement.
    if vvals and cvals and "cells_estimate" in metrics:
        steps = []
        triples = [(t, v, c) for t, v, c in zip(rel_time, volt, current)
                   if t is not None and v is not None and c is not None]
        for i in range(len(triples) - 1):
            dt = triples[i + 1][0] - triples[i][0]
            di = triples[i + 1][2] - triples[i][2]
            dv = triples[i + 1][1] - triples[i][1]
            if 0 < dt <= 2.0 and abs(di) >= 3.0:
                r = -dv / di
                if 0 < r < 0.2:
                    steps.append(r)
        if len(steps) >= 5:
            r_total = statistics.median(steps)
            per_cell_mohm = r_total * 1000.0 / metrics["cells_estimate"]
            metrics["internal_resistance_mohm"] = round(r_total * 1000.0, 1)
            metrics["internal_resistance_per_cell_mohm"] = round(
                per_cell_mohm, 1)
            metrics["ir_step_count"] = len(steps)
            if per_cell_mohm < 8.0:
                verdict("ok", "Battery internal resistance about %.1f "
                        "mOhm per cell (from %d current steps), in the "
                        "healthy range for a flight pack."
                        % (per_cell_mohm, len(steps)))
            elif per_cell_mohm < 15.0:
                verdict("warn", "Battery internal resistance about "
                        "%.1f mOhm per cell (from %d current steps) "
                        "is elevated. The pack is ageing or small for "
                        "this load; watch it across flights."
                        % (per_cell_mohm, len(steps)))
            else:
                verdict("bad", "Battery internal resistance about %.1f "
                        "mOhm per cell (from %d current steps) is "
                        "high. Expect heavy sag and short flights; "
                        "plan to retire this pack."
                        % (per_cell_mohm, len(steps)))
    if vvals and cvals:
        # Hover power: mean V*I at low speed while airborne; fall back to
        # all samples near median current when speed/altitude are absent.
        speeds = series.get("speed") or [None] * n
        alts = series.get("altitude") or [None] * n
        hover = [
            v * c for v, c, s, a in zip(volt, current, speeds, alts)
            if v is not None and c is not None and c > 0
            and (s is None or s <= 2.0) and (a is None or a >= 2.0)
        ]
        if len(hover) < 5:
            med_c = statistics.median(cvals)
            hover = [v * c for v, c in _paired(volt, current)
                     if 0.7 * med_c <= c <= 1.3 * med_c]
        if hover:
            metrics["hover_power_w"] = round(statistics.fmean(hover), 0)

    # Motors
    motors = series.get("motors") or []
    if len(motors) >= 2:
        means = []
        for motor in motors:
            vals = _clean(motor)
            # Ignore idle/disarm samples: keep the top 80% of the range.
            if vals:
                floor = min(vals) + 0.2 * (max(vals) - min(vals))
                active = [v for v in vals if v >= floor] or vals
                means.append(statistics.fmean(active))
        if len(means) >= 2 and statistics.fmean(means) > 0:
            overall = statistics.fmean(means)
            metrics["motor_means"] = [round(m, 1) for m in means]
            worst = max(
                range(len(means)),
                key=lambda i: abs(means[i] - overall) / overall,
            )
            deviation = abs(means[worst] - overall) / overall * 100
            metrics["motor_worst_deviation_pct"] = round(deviation, 1)
            if deviation > 10:
                verdict("warn", "Motor %d averages %.1f%% away from the "
                        "others (flag threshold 10%%). Check that motor, "
                        "its prop, and the frame arm for damage or a "
                        "bent shaft." % (worst + 1, deviation))
            else:
                verdict("ok", "Motors are balanced: worst motor is %.1f%% "
                        "from the average (flag threshold 10%%)."
                        % deviation)

    # Vibration proxy from accelerometer variance
    accel = series.get("accel") or []
    if len(accel) >= 2:
        mags = []
        for row in zip(*accel):
            if all(v is not None for v in row):
                mags.append(math.sqrt(sum(v * v for v in row)))
        if len(mags) >= 10:
            med = statistics.median(mags)
            # Betaflight accSmooth is raw counts (about 512 per g on many
            # boards); rescale to m/s2 when the magnitude says so.
            scale = 9.81 / med if med > 100 else 1.0
            spread = statistics.pstdev([m * scale for m in mags])
            metrics["vibration_proxy_ms2"] = round(spread, 2)
            if spread < 2.0:
                verdict("ok", "Vibration proxy %.2f m/s2 is low (under "
                        "2.0). Props and frame look smooth." % spread)
            elif spread < 5.0:
                verdict("warn", "Vibration proxy %.2f m/s2 is moderate "
                        "(2.0 to 5.0). Balance props and check motor "
                        "screws." % spread)
            else:
                verdict("bad", "Vibration proxy %.2f m/s2 is high (over "
                        "5.0). Something is loose, bent, or badly out of "
                        "balance." % spread)

    if not verdicts:
        verdict("warn", "Not enough channels in this log for a health "
                "verdict. Voltage, current, motor, or accel columns "
                "would unlock the checks.")

    return {"metrics": metrics, "verdicts": verdicts}


def analyze_file(path):
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return analyze(parse_csv(fh.read()))


# ---------------------------------------------------------------------------
# Text report
# ---------------------------------------------------------------------------

_LABELS = [
    ("format_hint", "Log format (detected)", "{}"),
    ("samples", "Samples", "{}"),
    ("duration_s", "Duration", "{:.1f} s"),
    ("airborne_time_s", "Airborne time", "{:.1f} s"),
    ("takeoff_time_s", "Takeoff at", "{:.1f} s"),
    ("landing_time_s", "Landing at", "{:.1f} s"),
    ("max_altitude_m", "Max altitude", "{:.1f} m"),
    ("max_climb_ms", "Max climb rate", "{:.1f} m/s"),
    ("max_descent_ms", "Max descent rate", "{:.1f} m/s"),
    ("distance_m", "Distance travelled", "{:.0f} m"),
    ("max_range_from_home_m", "Max range from home", "{:.0f} m"),
    ("sats_median", "GPS satellites (typical)", "{}"),
    ("sats_min", "GPS satellites (worst)", "{}"),
    ("hdop_median", "HDOP (typical)", "{:.2f}"),
    ("hdop_max", "HDOP (worst)", "{:.2f}"),
    ("eph_median_m", "GPS horiz. accuracy (typical)", "{:.2f} m"),
    ("eph_max_m", "GPS horiz. accuracy (worst)", "{:.2f} m"),
    ("max_speed_ms", "Max speed", "{:.1f} m/s"),
    ("avg_speed_ms", "Average speed", "{:.1f} m/s"),
    ("voltage_start_v", "Battery start", "{:.2f} V"),
    ("voltage_end_v", "Battery end", "{:.2f} V"),
    ("voltage_min_v", "Lowest voltage", "{:.2f} V"),
    ("max_sag_v", "Max sag under load", "{:.2f} V"),
    ("cells_estimate", "Cells (estimated)", "{}S"),
    ("battery_start_pct", "Battery start", "{:.0f}%"),
    ("battery_end_pct", "Battery end", "{:.0f}%"),
    ("charge_used_mah", "Charge used (est.)", "{:.0f} mAh"),
    ("charge_per_min_mah", "Charge rate", "{:.0f} mAh/min"),
    ("energy_used_wh", "Energy used (est.)", "{:.2f} Wh"),
    ("avg_power_w", "Average power", "{:.0f} W"),
    ("max_current_a", "Peak current", "{:.1f} A"),
    ("hover_power_w", "Hover power (est.)", "{:.0f} W"),
    ("internal_resistance_per_cell_mohm", "Internal resistance / cell",
     "{:.1f} mOhm"),
    ("motor_means", "Motor averages", "{}"),
    ("motor_worst_deviation_pct", "Worst motor deviation", "{:.1f}%"),
    ("vibration_proxy_ms2", "Vibration proxy", "{:.2f} m/s2"),
]


def format_report(result, source="flight log"):
    metrics = result["metrics"]
    lines = ["Flight log report: %s" % source, "=" * 60]
    for key, label, fmt in _LABELS:
        if key in metrics:
            lines.append("%-26s %s" % (label + ":", fmt.format(metrics[key])))
    lines.append("")
    lines.append("Health verdicts")
    lines.append("-" * 60)
    marks = {"ok": "[ok]  ", "warn": "[warn]", "bad": "[bad] "}
    for v in result["verdicts"]:
        lines.append("%s %s" % (marks[v["level"]], v["text"]))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Multi-log trend
# ---------------------------------------------------------------------------

# Metrics tracked across flights, with the direction that means the
# aircraft or pack is getting worse and a per-flight change large
# enough to call a trend rather than noise.
_TREND_METRICS = [
    ("max_sag_v", "Battery sag (V)", +1, 0.03),
    ("internal_resistance_per_cell_mohm",
     "Internal resistance / cell (mOhm)", +1, 0.5),
    ("motor_worst_deviation_pct", "Worst motor deviation (%)", +1, 0.5),
    ("vibration_proxy_ms2", "Vibration proxy (m/s2)", +1, 0.2),
    ("hover_power_w", "Hover power (W)", +1, 5.0),
    ("voltage_end_v", "Landing voltage (V)", -1, 0.05),
    ("sats_min", "Worst GPS satellites", -1, 0.5),
]


def _slope(values):
    """Least-squares slope of values against flight index 0, 1, 2..."""
    n = len(values)
    if n < 2:
        return 0.0
    xs = list(range(n))
    mx = statistics.fmean(xs)
    my = statistics.fmean(values)
    denom = sum((x - mx) ** 2 for x in xs)
    if denom == 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, values)) / denom


def analyze_many(paths):
    """Analyze several logs in the order given and trend the health
    metrics across them. Order matters: pass logs oldest first.
    Returns per-flight results plus trend verdicts. A single bad
    flight is noise; a metric moving the wrong way flight after
    flight is the pack ageing, a motor tiring, or a frame loosening,
    and that is what this catches."""
    flights = []
    for path in paths:
        result = analyze_file(path)
        flights.append({"source": str(path),
                        "metrics": result["metrics"],
                        "verdicts": result["verdicts"]})
    trends = []
    verdicts = []
    for key, label, worse_sign, noise_floor in _TREND_METRICS:
        values = [f["metrics"][key] for f in flights
                  if key in f["metrics"]]
        if len(values) < 3:
            continue
        slope = _slope(values)
        trend = {
            "metric": key,
            "label": label,
            "values": values,
            "first": values[0],
            "last": values[-1],
            "change_per_flight": round(slope, 4),
            "flights": len(values),
        }
        trends.append(trend)
        worsening = slope * worse_sign
        if worsening > noise_floor:
            verdicts.append({
                "level": "warn",
                "text": "%s is getting worse across %d flights: "
                        "%.2f to %.2f, about %+.2f per flight. "
                        "One flight is noise, a steady drift is a "
                        "part wearing out."
                        % (label, len(values), values[0], values[-1],
                           slope),
            })
        elif worsening < -noise_floor:
            verdicts.append({
                "level": "ok",
                "text": "%s is improving across %d flights: %.2f "
                        "to %.2f, about %+.2f per flight."
                        % (label, len(values), values[0], values[-1],
                           slope),
            })
        else:
            verdicts.append({
                "level": "ok",
                "text": "%s is stable across %d flights (%.2f to "
                        "%.2f, no steady drift)."
                        % (label, len(values), values[0], values[-1]),
            })
    if not verdicts:
        verdicts.append({
            "level": "warn",
            "text": "Not enough shared metrics across these logs to "
                    "trend anything. Three or more logs with voltage "
                    "and current would unlock the battery trend.",
        })
    totals = {
        "flights": len(flights),
        "total_airborne_s": round(sum(
            f["metrics"].get("airborne_time_s",
                             f["metrics"].get("duration_s", 0))
            for f in flights), 1),
        "total_distance_m": round(sum(
            f["metrics"].get("distance_m", 0) for f in flights), 1),
        "total_charge_mah": round(sum(
            f["metrics"].get("charge_used_mah", 0) for f in flights), 0),
    }
    return {"flights": flights, "trends": trends,
            "verdicts": verdicts, "totals": totals}


def format_trend_report(result):
    lines = ["Flight log trend: %d flights" % result["totals"]["flights"],
             "=" * 60]
    for i, flight in enumerate(result["flights"], 1):
        m = flight["metrics"]
        bits = []
        if "duration_s" in m:
            bits.append("%.0f s" % m["duration_s"])
        if "max_altitude_m" in m:
            bits.append("max %.0f m" % m["max_altitude_m"])
        if "max_sag_v" in m:
            bits.append("sag %.2f V" % m["max_sag_v"])
        if "internal_resistance_per_cell_mohm" in m:
            bits.append("IR %.1f mOhm/cell"
                        % m["internal_resistance_per_cell_mohm"])
        if "motor_worst_deviation_pct" in m:
            bits.append("motor dev %.1f%%"
                        % m["motor_worst_deviation_pct"])
        if "vibration_proxy_ms2" in m:
            bits.append("vib %.2f" % m["vibration_proxy_ms2"])
        lines.append("%2d. %s: %s" % (i, flight["source"],
                                      ", ".join(bits) or "no metrics"))
    totals = result["totals"]
    lines.append("")
    lines.append("Totals: %.1f s airborne, %.0f m travelled, "
                 "%.0f mAh used across these flights."
                 % (totals["total_airborne_s"],
                    totals["total_distance_m"],
                    totals["total_charge_mah"]))
    lines.append("")
    lines.append("Trend verdicts (oldest to newest, in the order given)")
    lines.append("-" * 60)
    marks = {"ok": "[ok]  ", "warn": "[warn]", "bad": "[bad] "}
    for v in result["verdicts"]:
        lines.append("%s %s" % (marks[v["level"]], v["text"]))
    return "\n".join(lines)
