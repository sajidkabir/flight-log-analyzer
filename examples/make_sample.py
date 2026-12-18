"""Generate the synthetic sample flight log (examples/sample_flight.csv).

SYNTHETIC DATA: a simulated 4-minute quadcopter flight, not a real log.
Deterministic (seeded) so tests and README numbers stay stable.
Run: python examples/make_sample.py
"""

import csv
import math
import os
import random

random.seed(42)
ROWS = []
DURATION = 240  # seconds, 1 Hz
LAT0, LON0 = 23.8103, 90.4125  # Dhaka, arbitrary start point

for t in range(DURATION + 1):
    # Altitude profile: climb to 60 m, cruise, descend at the end.
    if t < 20:
        alt = 60.0 * t / 20.0
    elif t > 215:
        alt = 60.0 * (DURATION - t) / 25.0
    else:
        alt = 60.0 + 4.0 * math.sin(t / 25.0)
    # Circular cruise path, radius 120 m, one lap about every 75 s.
    angle = 2 * math.pi * t / 75.0
    radius = 120.0 * min(1.0, t / 30.0)
    dx = radius * math.cos(angle)
    dy = radius * math.sin(angle)
    lat = LAT0 + dy / 111320.0
    lon = LON0 + dx / (111320.0 * math.cos(math.radians(LAT0)))
    speed = 10.0 * min(1.0, t / 30.0) if t < 215 else 3.0
    # Battery: 4S, 16.8 V down to about 14.9 V, sag grows with throttle.
    charge = t / DURATION
    throttle = 0.45 + 0.1 * math.sin(t / 9.0) + (0.25 if 100 <= t <= 110 else 0)
    current = 6.0 + 22.0 * throttle + random.uniform(-0.4, 0.4)
    rest_v = 16.8 - 1.7 * charge
    voltage = rest_v - 0.045 * current + random.uniform(-0.02, 0.02)
    pct = max(5.0, 100.0 - 68.0 * charge)
    base = 1050 + 650 * throttle
    motors = [
        base + random.uniform(-15, 15),
        base + random.uniform(-15, 15),
        base * 1.04 + random.uniform(-15, 15),  # motor 3 works a bit harder
        base + random.uniform(-15, 15),
    ]
    accel = [
        random.gauss(0, 0.7),
        random.gauss(0, 0.7),
        9.81 + random.gauss(0, 0.9),
    ]
    ROWS.append([
        t, round(alt, 2), round(speed, 2), round(voltage, 3),
        round(current, 2), round(pct, 1), round(lat, 7), round(lon, 7),
        *[round(m) for m in motors], *[round(a, 3) for a in accel],
    ])

HEADER = ["time_s", "altitude_m", "speed_ms", "voltage_v", "current_a",
          "battery_percent", "latitude", "longitude",
          "motor[0]", "motor[1]", "motor[2]", "motor[3]",
          "accel_x", "accel_y", "accel_z"]

if __name__ == "__main__":
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "sample_flight.csv")
    with open(out, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(HEADER)
        writer.writerows(ROWS)
    print("wrote", out, len(ROWS), "rows (synthetic)")
