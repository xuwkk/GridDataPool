"""Build 2017 hourly ERA5 weather for IL200 load zones and wind farms."""

import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import pandas as pd
from tqdm import tqdm

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
from era5 import download_point, read_data

CACHE = ROOT / "sources" / "era5"
OUTPUT = ROOT / "il200_weather_era5_2017.zip"


def download_site(site):
    target = CACHE / f"{site['latitude']:.6f}_{site['longitude']:.6f}_2017.nc"
    # Include the next day to get the final hour ending at midnight UTC.
    return download_point(target, site, "2017-01-01", "2018-01-01")


def build():
    sites = pd.read_csv(ROOT / "sources/weather_sites.csv").to_dict("records")
    hours = pd.date_range("2017-01-01 01:00", "2018-01-01 00:00", freq="h", tz="UTC")
    with TemporaryDirectory(dir=ROOT) as folder:
        target = Path(folder) / OUTPUT.name
        with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive, ThreadPoolExecutor(max_workers=3) as pool:
            downloads = zip(sites, pool.map(download_site, sites))
            for site, path in tqdm(downloads, total=len(sites), desc="ERA5 weather", unit="site"):
                weather, _ = read_data(path)
                # Keep the UTC hour ends used by the IL200 power data.
                frame = weather.loc[hours].rename_axis("time_utc").reset_index()
                frame.insert(0, "hour_index", range(1, len(hours) + 1))
                filename = f"{site['site_type']}_{site['source_id']}.csv"
                csv = frame.to_csv(index=False, float_format="%.6f", date_format="%Y-%m-%dT%H:%M:%SZ")
                archive.writestr(filename, csv)
        target.replace(OUTPUT)
    print(f"Built {OUTPUT.name}: {len(sites)} sites × {len(hours):,} hours.")


if __name__ == "__main__":
    build()
