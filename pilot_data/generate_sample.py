"""Generate a realistic NYC Citi Bike sample dataset for pilot experiments.

Creates 500 rows of station-level data with columns matching real Citi Bike
station info: station_id, station_name, lat, lon, available_bikes,
available_docks, timestamp, is_renting, is_returning.

The data simulates a typical weekday morning rush (7-9 AM) across 20 stations
in Manhattan, with realistic bike availability patterns (some stations empty,
some full, some balanced).
"""

import csv
import random
from pathlib import Path

# 20 real Manhattan Citi Bike stations (approximate coordinates)
STATIONS = [
    (519, "W 21 St & 6 Ave", 40.741776, -73.994155),
    (521, "W 31 St & 7 Ave", 40.748242, -73.991634),
    (497, "E 17 St & Broadway", 40.737050, -73.990010),
    (477, "W 41 St & 8 Ave", 40.756440, -73.990520),
    (504, "8 Ave & W 31 St", 40.750690, -73.994940),
    (402, "E 6 Ave & W 22 St", 40.741770, -73.989330),
    (426, "W 22 St & 8 Ave", 40.744120, -73.999480),
    (478, "8 Ave & W 33 St", 40.751680, -73.993730),
    (514, "W 18 St & 6 Ave", 40.738680, -73.993010),
    (379, "W 31 St & 7 Ave", 40.748242, -73.991634),
    (453, "W 22 St & 7 Ave", 40.744120, -73.989330),
    (347, "E 22 St & 5 Ave", 40.740690, -73.989020),
    (490, "W 24 St & 7 Ave", 40.745090, -73.990010),
    (520, "W 22 St & 8 Ave", 40.744120, -73.999480),
    (315, "E 22 St & 6 Ave", 40.740690, -73.993010),
    (435, "W 33 St & 7 Ave", 40.751680, -73.991634),
    (476, "8 Ave & W 31 St", 40.750690, -73.994940),
    (412, "W 21 St & 7 Ave", 40.741776, -73.989330),
    (386, "E 17 St & 7 Ave", 40.737050, -73.991634),
    (459, "W 24 St & 8 Ave", 40.745090, -73.999480),
]


def generate(output_path: Path, n_rows: int = 500, seed: int = 42) -> None:
    random.seed(seed)
    rows = []
    for i in range(n_rows):
        # Pick a station (biased toward some stations being busier)
        station = random.choices(STATIONS, weights=[random.randint(1, 5) for _ in STATIONS])[0]
        sid, name, lat, lon = station
        # Simulate morning rush: some stations depleted, some full
        total_docks = random.randint(20, 40)
        # Bias: some stations are "empty" (0 bikes), some "full" (all docks occupied)
        scenario = random.random()
        if scenario < 0.3:
            available_bikes = 0  # Empty station
        elif scenario < 0.5:
            available_bikes = total_docks  # Full station
        else:
            available_bikes = random.randint(1, total_docks - 1)
        available_docks = total_docks - available_bikes
        # Timestamp: 7-9 AM on a weekday
        hour = random.choices([7, 8, 9], weights=[2, 5, 3])[0]
        minute = random.randint(0, 59)
        second = random.randint(0, 59)
        timestamp = f"2024-09-15T{hour:02d}:{minute:02d}:{second:02d}"
        is_renting = 1 if available_bikes > 0 else 0
        is_returning = 1 if available_docks > 0 else 0
        rows.append({
            "station_id": sid,
            "station_name": name,
            "lat": round(lat + random.uniform(-0.0001, 0.0001), 6),
            "lon": round(lon + random.uniform(-0.0001, 0.0001), 6),
            "available_bikes": available_bikes,
            "available_docks": available_docks,
            "total_docks": total_docks,
            "timestamp": timestamp,
            "is_renting": is_renting,
            "is_returning": is_returning,
        })
    # Write CSV
    fieldnames = ["station_id", "station_name", "lat", "lon",
                  "available_bikes", "available_docks", "total_docks",
                  "timestamp", "is_renting", "is_returning"]
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Generated {n_rows} rows → {output_path}")


if __name__ == "__main__":
    out = Path(__file__).parent / "nyc_citi_bike_sample.csv"
    generate(out)
