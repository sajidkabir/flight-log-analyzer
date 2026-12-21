import os

import pytest

from flight_log_analyzer import analyze, detect_columns, parse_csv
from flight_log_analyzer.analyzer import analyze_file

SAMPLE = os.path.join(os.path.dirname(__file__), "..", "examples",
                      "sample_flight.csv")


def test_detect_generic():
    cols = detect_columns(["time_s", "altitude_m", "voltage_v", "current_a",
                           "latitude", "longitude", "motor[0]", "motor[1]"])
    assert cols["time"] == "time_s"
    assert cols["altitude"] == "altitude_m"
    assert cols["voltage"] == "voltage_v"
    assert cols["motors"] == ["motor[0]", "motor[1]"]
    assert cols["format_hint"] == "generic CSV"


def test_detect_px4():
    cols = detect_columns([
        "timestamp", "vehicle_local_position_0_x",
        "vehicle_local_position_0_y", "vehicle_local_position_0_z",
        "battery_status_0_voltage_v", "battery_status_0_current_a",
        "battery_status_0_remaining",
        "actuator_outputs_0_output[0]", "actuator_outputs_0_output[1]",
    ])
    assert cols["format_hint"] == "PX4 ulog2csv"
    assert cols["altitude_negated"] is True
    assert cols["voltage"] == "battery_status_0_voltage_v"
    assert len(cols["motors"]) == 2


def test_detect_dji():
    cols = detect_columns(["OSD.flyTime", "OSD.height [m]", "OSD.hSpeed [m/s]",
                           "OSD.latitude", "OSD.longitude",
                           "BATTERY.voltage", "BATTERY.percent"])
    assert cols["format_hint"] == "DJI CSV export"
    assert cols["time"] == "OSD.flyTime"
    assert cols["altitude"] == "OSD.height [m]"
    assert cols["lat"] == "OSD.latitude"


def test_detect_betaflight():
    cols = detect_columns(["time", "loopIteration", "gyroADC[0]",
                           "accSmooth[0]", "accSmooth[1]", "accSmooth[2]",
                           "motor[0]", "motor[1]", "motor[2]", "motor[3]",
                           "vbat"])
    assert cols["format_hint"] == "Betaflight blackbox CSV"
    assert cols["voltage"] == "vbat"
    assert len(cols["motors"]) == 4
    assert len(cols["accel"]) == 3


def test_px4_units_and_altitude_sign():
    text = ("timestamp,vehicle_local_position_0_x,vehicle_local_position_0_y,"
            "vehicle_local_position_0_z,battery_status_0_voltage_v,"
            "battery_status_0_current_a,battery_status_0_remaining\n"
            "1000000,0,0,0,16.8,5,1.0\n"
            "61000000,30,40,-50,15.9,18,0.8\n")
    result = analyze(parse_csv(text))
    m = result["metrics"]
    assert m["duration_s"] == 60.0
    assert m["max_altitude_m"] == 50.0
    assert m["distance_m"] == 50.0
    assert m["battery_start_pct"] == 100.0


def test_betaflight_centivolts_and_microseconds():
    rows = ["time,vbat,motor[0],motor[1],accSmooth[0],accSmooth[1],accSmooth[2]"]
    for i in range(20):
        rows.append("%d,1680,1200,1200,0,0,512" % (i * 1000000))
    result = analyze(parse_csv("\n".join(rows)))
    m = result["metrics"]
    assert m["duration_s"] == 19.0
    assert m["voltage_start_v"] == 16.8


def test_known_metrics():
    # 10 s, constant 10 A at 16 V, straight line 100 m, alt peak 40 m.
    rows = ["time,altitude,speed,voltage,current,x,y"]
    for i in range(11):
        alt = 40 if i == 5 else 10
        rows.append("%d,%d,10,16.0,10,%d,0" % (i, alt, i * 10))
    m = analyze(parse_csv("\n".join(rows)))["metrics"]
    assert m["duration_s"] == 10.0
    assert m["max_altitude_m"] == 40.0
    assert m["distance_m"] == 100.0
    assert m["max_speed_ms"] == 10.0
    assert m["charge_used_mah"] == pytest.approx(27.8, abs=0.5)
    assert m["hover_power_w"] == 160.0


def test_gps_distance():
    rows = ["time,latitude,longitude",
            "0,23.8103,90.4125",
            "10,23.8193,90.4125"]  # about 1000 m north
    m = analyze(parse_csv("\n".join(rows)))["metrics"]
    assert m["distance_m"] == pytest.approx(1000, rel=0.02)


def test_verdict_bad_sag_and_low_landing():
    rows = ["time,voltage,current"]
    for i in range(40):
        current = 2 if i % 2 == 0 else 40
        voltage = 16.8 if i % 2 == 0 else 13.2
        if i >= 38:
            voltage, current = 12.8, 2  # landed flat
        rows.append("%d,%.2f,%d" % (i, voltage, current))
    verdicts = analyze(parse_csv("\n".join(rows)))["verdicts"]
    levels = [v["level"] for v in verdicts]
    assert "bad" in levels


def test_verdict_motor_imbalance_flagged():
    rows = ["time,motor[0],motor[1],motor[2],motor[3]"]
    for i in range(20):
        rows.append("%d,1200,1200,1600,1200" % i)
    result = analyze(parse_csv("\n".join(rows)))
    assert result["metrics"]["motor_worst_deviation_pct"] > 10
    assert any("Motor 3" in v["text"] for v in result["verdicts"])


def test_verdict_high_vibration():
    rows = ["time,accel_x,accel_y,accel_z"]
    for i in range(40):
        z = 9.81 + (8 if i % 2 == 0 else -8)
        rows.append("%d,0,0,%.2f" % (i, z))
    result = analyze(parse_csv("\n".join(rows)))
    assert any(v["level"] == "bad" and "Vibration" in v["text"]
               for v in result["verdicts"])


def test_missing_channels_graceful():
    result = analyze(parse_csv("time,altitude\n0,0\n5,20\n10,0\n"))
    assert result["metrics"]["max_altitude_m"] == 20.0
    assert result["verdicts"]  # explains what is missing


def test_empty_log_raises():
    with pytest.raises(ValueError):
        parse_csv("time,altitude\n")


def test_sample_file():
    result = analyze_file(SAMPLE)
    m = result["metrics"]
    assert m["duration_s"] == 240.0
    assert m["max_altitude_m"] == pytest.approx(64.0, abs=0.5)
    assert m["distance_m"] > 2000
    assert m["cells_estimate"] == 4
    assert all(v["level"] == "ok" for v in result["verdicts"])


def test_gps_health_channels_and_verdicts():
    rows = ["time,latitude,longitude,satellites,hdop"]
    for i in range(10):
        rows.append("%d,23.8103,90.4125,%d,%.2f"
                    % (i, 14 if i else 5, 0.8 if i else 3.1))
    result = analyze(parse_csv("\n".join(rows)))
    m = result["metrics"]
    assert m["sats_min"] == 5
    assert m["sats_median"] == 14
    assert m["hdop_max"] == pytest.approx(3.1)
    assert any(v["level"] == "bad" and "satellites" in v["text"]
               for v in result["verdicts"])


def test_px4_gps_columns_detected():
    cols = detect_columns([
        "timestamp", "vehicle_gps_position_0_satellites_used",
        "vehicle_gps_position_0_eph",
        "vehicle_gps_position_0_lat", "vehicle_gps_position_0_lon",
    ])
    assert cols["sats"] == "vehicle_gps_position_0_satellites_used"
    assert cols["eph"] == "vehicle_gps_position_0_eph"


def test_flight_phases_and_vertical_rates():
    # Ground idle, climb at 5 m/s to 50 m, hold, descend at 5 m/s.
    rows = ["time,altitude"]
    alts = [0, 0, 0] + [5 * i for i in range(1, 11)] + [50] * 5 \
        + [50 - 5 * i for i in range(1, 11)] + [0, 0]
    for i, alt in enumerate(alts):
        rows.append("%d,%d" % (i, alt))
    m = analyze(parse_csv("\n".join(rows)))["metrics"]
    assert m["takeoff_time_s"] == 3.0
    assert m["max_climb_ms"] == pytest.approx(5.0, abs=0.6)
    assert m["max_descent_ms"] == pytest.approx(5.0, abs=0.6)
    assert 20 < m["airborne_time_s"] < len(alts)


def test_max_range_from_home_xy():
    rows = ["time,x,y", "0,0,0", "1,30,40", "2,0,0"]
    m = analyze(parse_csv("\n".join(rows)))["metrics"]
    assert m["max_range_from_home_m"] == 50.0


def test_energy_and_charge_rate():
    # 16 V at 10 A for 60 s: 160 W, 2.67 Wh, 167 mAh.
    rows = ["time,voltage,current"]
    for i in range(61):
        rows.append("%d,16.0,10" % i)
    m = analyze(parse_csv("\n".join(rows)))["metrics"]
    assert m["energy_used_wh"] == pytest.approx(2.67, abs=0.05)
    assert m["avg_power_w"] == 160.0
    assert m["charge_per_min_mah"] == pytest.approx(167, abs=2)


def test_internal_resistance_from_current_steps():
    # True pack resistance 40 mOhm total on a 4S pack: 10 mOhm/cell.
    rows = ["time,voltage,current"]
    for i in range(60):
        current = 5 if i % 2 == 0 else 25
        voltage = 16.8 - 0.040 * current
        rows.append("%d,%.3f,%d" % (i, voltage, current))
    result = analyze(parse_csv("\n".join(rows)))
    m = result["metrics"]
    assert m["internal_resistance_mohm"] == pytest.approx(40.0, abs=1.0)
    assert m["internal_resistance_per_cell_mohm"] == pytest.approx(
        10.0, abs=0.5)
    assert any("internal resistance" in v["text"]
               for v in result["verdicts"])


def test_no_internal_resistance_without_steps():
    # Smooth current: no usable steps, so no invented number.
    rows = ["time,voltage,current"]
    for i in range(30):
        rows.append("%d,%.2f,%.1f" % (i, 16.8 - 0.01 * i, 10 + 0.1 * i))
    m = analyze(parse_csv("\n".join(rows)))["metrics"]
    assert "internal_resistance_mohm" not in m


def test_trend_flags_worsening_sag(tmp_path):
    from flight_log_analyzer import analyze_many
    paths = []
    for flight, sag in enumerate([0.4, 0.6, 0.8, 1.0]):
        rows = ["time,voltage,current"]
        for i in range(40):
            current = 2 if i % 2 == 0 else 30
            voltage = 16.8 if i % 2 == 0 else 16.8 - sag
            rows.append("%d,%.2f,%d" % (i, voltage, current))
        path = tmp_path / ("flight%d.csv" % flight)
        path.write_text("\n".join(rows))
        paths.append(str(path))
    result = analyze_many(paths)
    assert result["totals"]["flights"] == 4
    sag_trend = [t for t in result["trends"]
                 if t["metric"] == "max_sag_v"][0]
    assert sag_trend["change_per_flight"] == pytest.approx(0.2, abs=0.05)
    assert any(v["level"] == "warn" and "sag" in v["text"].lower()
               for v in result["verdicts"])


def test_trend_stable_pack_not_flagged(tmp_path):
    from flight_log_analyzer import analyze_many
    paths = []
    for flight in range(3):
        rows = ["time,voltage,current"]
        for i in range(40):
            current = 2 if i % 2 == 0 else 30
            voltage = 16.8 if i % 2 == 0 else 16.3
            rows.append("%d,%.2f,%d" % (i, voltage, current))
        path = tmp_path / ("stable%d.csv" % flight)
        path.write_text("\n".join(rows))
        paths.append(str(path))
    result = analyze_many(paths)
    assert not any(v["level"] in ("warn", "bad")
                   and "getting worse" in v["text"]
                   for v in result["verdicts"])
