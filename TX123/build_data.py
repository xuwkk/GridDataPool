"""Download TX123 power data and build separate hourly load, wind and solar by bus."""

from pathlib import Path
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import pandas as pd
from tqdm import tqdm

ROOT = Path(__file__).resolve().parent
SOURCES = ROOT / "sources"
RAW = SOURCES / "Data_public_5year"
URL = "https://ndownloader.figshare.com/files/44942761"  # Dataset version 6.
ARCHIVE = SOURCES / "tx123bt_2017_2021.zip"
POWER_FOLDERS = ("Load_5y", "Wind_5y", "Solar_5y")


def download():
    # Download: reuse the completed ZIP and keep interrupted transfers separate.
    if ARCHIVE.is_file():
        print(f"Using cached {ARCHIVE.name}", flush=True)
        return
    SOURCES.mkdir(parents=True, exist_ok=True)
    temporary = ARCHIVE.with_suffix(".zip.part")
    try:
        with urlopen(URL, timeout=60) as response, temporary.open("wb") as stream:
            size = int(response.headers.get("Content-Length", 0))
            with tqdm(total=size or None, unit="B", unit_scale=True, desc="Download") as progress:
                for chunk in iter(lambda: response.read(1024 * 1024), b""):
                    stream.write(chunk)
                    progress.update(len(chunk))
        if size and temporary.stat().st_size != size:
            raise ValueError("Incomplete download; run again to retry")
        temporary.replace(ARCHIVE)
    finally:
        temporary.unlink(missing_ok=True)


def extract(folders=POWER_FOLDERS):
    # Extract requested folders and reuse files of the expected size.
    prefixes = tuple(f"Data_public_5year/{name}/" for name in folders)
    extracted = 0
    with ZipFile(ARCHIVE) as archive:
        members = [m for m in archive.infolist() if not m.is_dir() and m.filename.startswith(prefixes)]
        for member in tqdm(members, desc="Extract", unit="file"):
            target = SOURCES / member.filename
            if target.is_file() and target.stat().st_size == member.file_size:
                continue
            try:
                archive.extract(member, SOURCES)
            except BaseException:
                target.unlink(missing_ok=True)
                raise
            extracted += 1
    print(f"Extracted {extracted} files; reused {len(members) - extracted}")
    print(f"Raw inputs: {RAW}")


def read_mappings():
    # Map source plant IDs to generator IDs, then to bus IDs.
    bus_ids = pd.read_csv(SOURCES / "Bus_data.csv")["Bus Number"].sort_values().to_numpy()
    if not np.array_equal(bus_ids, np.arange(1, 124)):
        raise ValueError("Load columns require bus IDs 1-123 exactly once")
    sheets = pd.read_excel(SOURCES / "Generator_data.xlsx", sheet_name=None)
    generators = sheets["Gen data"]
    plants = {}
    for kind in ("wind", "solar"):
        label = f"{kind.title()} Plant Number"
        # build the mapping: plant idx -> generator idx -> bus idx
        table = sheets[label].sort_values(label).merge(
            generators, left_on="Generator Number", right_on="Gen Number",
            how="left", validate="one_to_one", sort=False,
        )
        expected = generators.loc[generators["Fuel type"] == kind.title(), "Gen Number"]
        if (not np.array_equal(table[label], np.arange(1, len(table) + 1))
                or set(table["Generator Number"]) != set(expected)
                or not table["Bus Number"].isin(bus_ids).all()):
            raise ValueError(f"Incomplete {kind} plant-to-bus mapping")
        plants[kind] = table
    return bus_ids, plants


def read_matrix(path, shape):
    # Missing files or invalid values stop the build; they are never replaced by zeros.
    values = np.loadtxt(path, ndmin=2)
    if values.shape != shape or not np.isfinite(values).all() or (values < 0).any():
        raise ValueError(f"Invalid power data in {path}; expected shape {shape}")
    return values


def build():
    bus_ids, plants = read_mappings() # bus_ids = [1, 2, ..., 123]; plants = {"wind": table, "solar": table}
    positions = {kind: pd.Index(bus_ids).get_indexer(table["Bus Number"])
                 for kind, table in plants.items()} # the bus index of each plant
    peaks = {kind: np.zeros(len(table)) for kind, table in plants.items()} # peak power of each plant
    days = pd.date_range("2017-01-01", "2021-12-31", freq="D")
    values = np.zeros((len(days) * 24, len(bus_ids), 3))
    max_error = 0.0

    # Read each source day in calendar order, including leap day and 2020-12-31.
    for index, date in enumerate(tqdm(days, desc="Read power", unit="day")):
        year, day = date.year, date.day_of_year
        hours = slice(index * 24, (index + 1) * 24)
        # Load
        path = RAW / "Load_5y" / f"Load_annual_{year}" / f"load_annual_D{day}.txt"
        values[hours, :, 0] = read_matrix(path, (24, len(bus_ids)))
        # Solar and wind
        for column, kind in enumerate(("wind", "solar"), start=1):
            path = RAW / f"{kind.title()}_5y" / f"{kind}_{year}" / f"{kind}_annual_D{day}.txt"
            power = read_matrix(path, (len(plants[kind]), 24)) # (no_solar, 24)
            # Sum all plants of this type at each bus; buses without plants stay zero.
            grouped = np.zeros((len(bus_ids), 24))
            np.add.at(grouped, positions[kind], power)
            error = float(np.max(np.abs(grouped.sum(axis=0) - power.sum(axis=0))))
            if error > 1e-8:
                raise ValueError(f"{kind} aggregation does not preserve total power on {date.date()}")
            max_error = max(max_error, error)
            values[hours, :, column] = grouped.T
            peaks[kind] = np.maximum(peaks[kind], power.max(axis=1))

    # Report capacity exceedances without clipping or rescaling the source profiles.
    for kind, table in plants.items():
        count = np.count_nonzero(peaks[kind] > table["Pmax (MW)"].to_numpy() + 0.01)
        print(f"{kind.title()}: {len(table)} plants at {table['Bus Number'].nunique()} buses; "
              f"{count} plants exceed source Pmax by more than 0.01 MW (values retained)")

    # time = source date + (hour - 1) hours; use a timezone-naive hourly index.
    times = days.repeat(24) + pd.to_timedelta(np.tile(np.arange(24), len(days)), unit="h")
    labels = pd.DataFrame({"time": times})
    target = ROOT / "tx123_power_2017_2021.zip"
    temporary = target.with_suffix(".zip.part")
    try:
        # Write one CSV per bus and publish only after the ZIP is complete.
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
            for index, bus_id in enumerate(tqdm(bus_ids, desc="Write power", unit="bus")):
                frame = labels.copy()
                frame[["load_mw", "wind_mw", "solar_mw"]] = values[:, index, :]
                archive.writestr(f"bus_{bus_id:03d}.csv", frame.to_csv(
                    index=False, float_format="%.3f", date_format="%Y-%m-%d %H:%M:%S"))
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"Built {len(bus_ids)} buses x {len(labels):,} hours; "
          f"maximum aggregation error: {max_error:.3e} MW")
    print(f"Power data: {target}")


if __name__ == "__main__":
    download()
    extract()
    build()
