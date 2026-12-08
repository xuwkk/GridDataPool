"""Build hourly load and available wind power for the 200 IL200 buses in 2017."""

import gzip
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import pandas as pd
from pypower.idx_bus import BUS_I, PD, ZONE
from pypower.idx_gen import GEN_BUS, PMAX
from remotezip import RemoteZip

from case_il200 import case_il200

ROOT = Path(__file__).resolve().parent
SOURCES = ROOT / "sources"
PNNL_URL = "https://zenodo.org/api/records/8393319/files/tgw-gen-historical.zip/content"
WIND_MEMBER = "tgw-gen-historical/wind/historical/wind_gen_cf_2017.csv"
WIND_CACHE = SOURCES / "wind_gen_cf_2017.csv.gz"
OUTPUT = ROOT / "il200_power_2017.zip"


def read_zonal_load():
    # Each MATPOWER row gives the total active load for one zone and hour.
    source = SOURCES / "scenarios_ACTIVSg200.m"
    table = source.read_text().split("chgtab = [", 1)[1].split("];", 1)[0]
    rows = []
    for line in table.strip().splitlines():
        hour, _prob, _table, zone, _column, _change, mw = line.strip().removesuffix(";").split()
        rows.append((int(hour), int(zone), float(mw)))

    load = pd.DataFrame(rows, columns=["hour_index", "zone", "mw"])
    # Put each zone's hourly series in its own column.
    return load.pivot(index="hour_index", columns="zone", values="mw").sort_index()


def bus_load_shares(bus):
    buses = pd.DataFrame({"bus_id": bus[:, BUS_I].astype(int),
                          "zone": bus[:, ZONE].astype(int), "base_pd": bus[:, PD]})
    # Repeat each zone's base demand on every bus row in that zone.
    zone_total = buses.groupby("zone")["base_pd"].transform("sum")
    buses["share"] = buses.base_pd / zone_total
    return buses


def download_wind():
    # Fetch only the 2017 wind CSV from the multi-year ZIP. Reuse it on later builds.
    if WIND_CACHE.is_file():
        return
    print("Downloading PNNL 2017 wind profiles ...", flush=True)
    with TemporaryDirectory(dir=SOURCES) as folder:
        path = Path(folder) / WIND_CACHE.name
        with RemoteZip(PNNL_URL, timeout=60) as archive:
            with archive.open(WIND_MEMBER) as source, gzip.open(path, "wb", compresslevel=1) as target:
                copyfileobj(source, target)
        path.replace(WIND_CACHE)


def read_wind(gen, hours):
    mapping = pd.read_csv(SOURCES / "wind_bus_mapping.csv", dtype={"plant_code_unique": str})
    profiles = mapping.set_index("bus_id")["plant_code_unique"]
    factors = pd.read_csv(
        WIND_CACHE, usecols=["datetime", *profiles.unique()], index_col="datetime", parse_dates=["datetime"]
    ) # (time, unique plant code)

    # Assume load hour 1 ends at 01:00 UTC on January 1, then advance one hour per label.
    timestamps = pd.Timestamp("2017-01-01", tz="UTC") + pd.to_timedelta(hours, unit="h")
    factors = factors.loc[timestamps].set_axis(hours)
    pmax = pd.Series(gen[:, PMAX], index=gen[:, GEN_BUS].astype(int))
    
    # (8760, 11)
    return pd.DataFrame({bus_id: factors[profile] * pmax.at[bus_id] for bus_id, profile in profiles.items()})


def build():
    download_wind()
    case = case_il200()
    zonal_load = read_zonal_load()
    buses = bus_load_shares(case["bus"])
    wind = read_wind(case["gen"], zonal_load.index)
    with TemporaryDirectory(dir=ROOT) as folder:
        path = Path(folder) / OUTPUT.name
        with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
            for bus in buses.itertuples(index=False):
                data = pd.DataFrame({
                    "load_mw": zonal_load[bus.zone] * bus.share,
                    "wind_available_mw": wind.get(bus.bus_id, 0.0),
                })
                archive.writestr(f"bus_{bus.bus_id:03d}.csv", data.to_csv())
        path.replace(OUTPUT)
    print(f"Built {OUTPUT.name}: {len(buses)} buses × {len(zonal_load):,} hours.")


if __name__ == "__main__":
    build()
