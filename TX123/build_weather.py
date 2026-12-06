"""Build hourly TX123 weather by bus and interpolate the missing 2020-12-31."""

from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import pandas as pd
from tqdm import tqdm

from build_data import ROOT, SOURCES, RAW, download, extract

FEATURES = {
    "Temperature (k)": "temperature_k",
    "Shortwave Radiation (w/m2)": "shortwave_w_m2",
    "Longwave Radiation (w/m2)": "longwave_w_m2",
    "Zonal Wind Speed (m/s)": "wind_u_m_s",
    "Meridional Wind Speed (m/s)": "wind_v_m_s",
    "Wind Speed (m/s)": "wind_speed_m_s",
}
GAP_DATE = pd.Timestamp("2020-12-31") # with missing value


def read_day(path, bus_ids):
    # Read weather: the .csv files are actually Excel workbooks with 24 sheets.
    with path.open("rb") as stream:
        sheets = pd.read_excel(stream, sheet_name=None, engine="openpyxl")
    if set(sheets) != {f"Hour {hour}" for hour in range(1, 25)}:
        raise ValueError(f"Expected sheets Hour 1-24 in {path}")
    blocks = []
    for hour in range(1, 25):
        frame = sheets[f"Hour {hour}"].set_index("Bus")
        if not frame.index.is_unique or set(frame.index) != set(bus_ids):
            raise ValueError(f"Invalid bus IDs in {path}, Hour {hour}")
        # Match by bus ID, independently of worksheet row order.
        blocks.append(frame.loc[bus_ids, list(FEATURES)].to_numpy(dtype=float))
    values = np.stack(blocks) # (24, no_bus, no_feature)
    if not np.isfinite(values).all():
        raise ValueError(f"Missing or non-finite weather values in {path}")
    return values


def build():
    bus_ids = pd.read_csv(SOURCES / "Bus_data.csv")["Bus Number"].sort_values().to_numpy()
    if not np.array_equal(bus_ids, np.arange(1, 124)):
        raise ValueError("Expected bus IDs 1-123 exactly once")
    days = pd.date_range("2017-01-01", "2021-12-31", freq="D")
    values = np.empty((len(days), 24, len(bus_ids), len(FEATURES)))
    missing = None

    # Read the full calendar; only the known missing day may be interpolated.
    for index, date in enumerate(tqdm(days, desc="Read weather", unit="day")):
        path = (RAW / "Climate_5y" / f"Climate_annual_{date.year}"
                / f"climate_{date.year}_Day{date.day_of_year}.csv")
        if date == GAP_DATE and not path.is_file():
            missing = index
            continue
        values[index] = read_day(path, bus_ids) # (no_day, 24, no_bus, no_feature)

    # Interpolate each feature at the same hour on the previous and following days.
    if missing is not None:
        values[missing] = (values[missing - 1] + values[missing + 1]) / 2
        print("Interpolated 2020-12-31 from matching hours on 2020-12-30 and 2021-01-01.", flush=True)
    if not np.isfinite(values).all():
        raise ValueError("Weather contains missing or non-finite values after interpolation")

    # time = source date + (hour - 1) hours, matching the power ZIP without a timezone.
    values = values.reshape(-1, len(bus_ids), len(FEATURES)) # (no_day * 24, no_bus, no_feature)
    times = days.repeat(24) + pd.to_timedelta(np.tile(np.arange(24), len(days)), unit="h")
    labels = pd.DataFrame({"time": times})
    target = ROOT / "tx123_weather_2017_2021.zip"
    temporary = target.with_suffix(".zip.part")
    try:
        # Write one CSV per bus; replace the output only after the ZIP is complete.
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
            for index, bus_id in enumerate(tqdm(bus_ids, desc="Write weather", unit="bus")):
                frame = labels.copy()
                frame[list(FEATURES.values())] = values[:, index, :]
                archive.writestr(f"bus_{bus_id:03d}.csv", frame.to_csv(
                    index=False, float_format="%.6f", date_format="%Y-%m-%d %H:%M:%S"))
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"Built weather: {len(bus_ids)} buses x {len(labels):,} hours; "
          f"{24 if missing is not None else 0} interpolated hours per bus")
    print(f"Weather data: {target}")


if __name__ == "__main__":
    # Reuse the official archive downloader; no power build is required first.
    download()
    extract(("Climate_5y",))
    build()
