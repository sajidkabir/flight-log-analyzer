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
