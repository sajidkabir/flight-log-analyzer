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
    ("max_altitude_m", "Max altitude", "{:.1f} m"),
    ("distance_m", "Distance travelled", "{:.0f} m"),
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
    ("max_current_a", "Peak current", "{:.1f} A"),
    ("hover_power_w", "Hover power (est.)", "{:.0f} W"),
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
