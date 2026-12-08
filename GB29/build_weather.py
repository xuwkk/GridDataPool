"""Download hourly ERA5 at GB29 coordinates and build ten weather features."""

import argparse
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from tqdm import tqdm

from build_case import read_bus_coordinates

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
from era5 import DATASET, FEATURES, VARIABLES, download_point, read_data

CACHE = ROOT / "sources" / "era5"


def download_data(bus, start_year, end_year):
    target = CACHE / f"bus_{bus['bus_id']:02d}_{start_year}_{end_year}.nc"
    return download_point(target, bus, f"{start_year}-01-01", f"{end_year}-12-31")


def grid_distance(bus, grid):
    lat1, lon1, lat2, lon2 = np.radians([bus["latitude"], bus["longitude"], *grid])
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return float(2 * 6371.0088 * np.arcsin(np.sqrt(np.clip(a, 0, 1))))


# Build the data package
def build(start_year=2020, end_year=2024):
    buses = read_bus_coordinates()
    target = ROOT / f"gb29_weather_era5_{start_year}_{end_year}.zip"
    temporary = target.with_suffix(".zip.part")
    coordinates, sources = [], []

    try:
        with (zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive,
              tqdm(buses, desc="ERA5 buses", unit="bus") as progress):
            for bus in progress:
                progress.set_postfix(bus=bus["bus_id"])
                path = download_data(bus, start_year, end_year)
                frame, grid = read_data(path)
                sources.append(path.relative_to(ROOT).as_posix())
                # Keep hourly timestamps and derived values without screening or clipping.
                archive.writestr(
                    f"bus_{bus['bus_id']:02d}.csv",
                    frame.to_csv(float_format="%.6f", date_format="%Y-%m-%dT%H:%M:%SZ"),
                )
                coordinates.append({
                    **bus, "era5_latitude": grid[0], "era5_longitude": grid[1],
                    "distance_km": grid_distance(bus, grid), "hours": len(frame),
                    "start_utc": frame.index[0].isoformat(), "end_utc": frame.index[-1].isoformat(),
                })

            archive.writestr("bus_metadata.csv", pd.DataFrame(coordinates).to_csv(index=False, float_format="%.6f"))
            metadata = {
                "dataset": DATASET,
                "source_url": f"https://cds.climate.copernicus.eu/datasets/{DATASET}",
                "doi": "10.24381/1cf1ad76", "licence": "CC-BY-4.0",
                "provider": "Copernicus Climate Change Service / ECMWF CDS",
                "built_at_utc": datetime.now(timezone.utc).isoformat(),
                "requested_years": [start_year, end_year], "buses": len(buses),
                "features": {name: {"unit": unit, "time_support": support}
                             for name, (unit, support) in FEATURES.items()},
                "source_variables": list(VARIABLES.values()), "raw_files": sources,
                "spatial_method": "Nearest 0.25-degree ERA5 grid point; no elevation correction.",
                "time_utc": "ERA5 validity time. Instant fields are at t; radiation and precipitation cover (t-1h, t].",
                "processing": "Kelvin to degC; Pa to hPa; cloud fraction to percent; hourly J/m2 to W/m2; m to mm. RH = 100*exp(17.625*Td/(243.04+Td)-17.625*T/(243.04+T)), T and Td in degC. Wind speed = hypot(u10,v10). No screening, filling, interpolation or clipping. CSV values rounded to six decimals.",
                "limitations": "Reanalysis, not an archived operational forecast. Bus weather is a geographic proxy for its contributing GSPs. Account for differing time support when joining weather to half-hour net load.",
            }
            archive.writestr("metadata.json", json.dumps(metadata, indent=2) + "\n")

        # Replace the output only after the ZIP has been written.
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)

    print(f"Saved {target.name}: {len(buses)} buses, {len(FEATURES)} features.", flush=True)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-year", type=int, default=2020)
    parser.add_argument("--end-year", type=int, default=2024)
    args = parser.parse_args()
    if args.start_year > args.end_year:
        parser.error("Start year must not exceed end year.")
    build(args.start_year, args.end_year)
