"""Retrieve single-point ERA5 time series and convert them to the project weather features."""

import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
import xarray as xr

DATASET = "reanalysis-era5-single-levels-timeseries"

# NetCDF names and CDS request names.
VARIABLES = {
    "t2m": "2m_temperature",
    "d2m": "2m_dewpoint_temperature",
    "u10": "10m_u_component_of_wind",
    "v10": "10m_v_component_of_wind",
    "u100": "100m_u_component_of_wind",
    "v100": "100m_v_component_of_wind",
    "ssrd": "surface_solar_radiation_downwards",
    "tcc": "total_cloud_cover",
    "tp": "total_precipitation",
    "sp": "surface_pressure",
    "blh": "boundary_layer_height",
}

# Output units and time definitions.
FEATURES = {
    "temperature_2m": ("degC", "instant"),
    "relative_humidity_2m": ("%", "instant"),
    "shortwave_radiation": ("W/m2", "preceding_hour_mean"),
    "wind_u_100m": ("m/s", "instant"),
    "wind_v_100m": ("m/s", "instant"),
    "wind_speed_10m": ("m/s", "instant"),
    "cloud_cover": ("%", "instant"),
    "precipitation": ("mm", "preceding_hour_sum"),
    "surface_pressure": ("hPa", "instant"),
    "boundary_layer_height": ("m", "instant"),
}


# Convert source variables
def make_features(raw):
    temperature = raw["t2m"] - 273.15
    dewpoint = raw["d2m"] - 273.15
    # Relative humidity over water, using the ERA Explorer Magnus formula.
    humidity = 100 * np.exp(
        17.625 * dewpoint / (243.04 + dewpoint)
        - 17.625 * temperature / (243.04 + temperature)
    )
    return pd.DataFrame({
        "temperature_2m": temperature,
        "relative_humidity_2m": humidity,
        # ERA5 accumulations cover the preceding hour; no differencing is needed.
        "shortwave_radiation": raw["ssrd"] / 3600,
        "wind_u_100m": raw["u100"],
        "wind_v_100m": raw["v100"],
        "wind_speed_10m": np.hypot(raw["u10"], raw["v10"]),
        "cloud_cover": raw["tcc"] * 100,
        "precipitation": raw["tp"] * 1000,
        "surface_pressure": raw["sp"] / 100,
        "boundary_layer_height": raw["blh"],
    }, index=raw.index)


# Read the point time series
def read_data(path):
    with xr.open_dataset(path) as dataset:
        time_name = "time" if "time" in dataset.coords else "valid_time"
        times = pd.DatetimeIndex(pd.to_datetime(dataset[time_name].values, utc=True),
                                 name="time_utc")
        grid = np.array([dataset[axis].item() for axis in ["latitude", "longitude"]])
        grid[1] = (grid[1] + 180) % 360 - 180
        values = {
            short: dataset[short if short in dataset else long].squeeze(drop=True).values.astype(float)
            for short, long in VARIABLES.items()
        }
    return make_features(pd.DataFrame(values, index=times)), grid


def download_point(target, site, start_date, end_date):
    """Cache the CDS point NetCDF for an inclusive date range."""
    if target.is_file():
        return target

    import cdsapi

    request = {
        "variable": list(VARIABLES.values()),
        "date": [start_date, end_date],
        "location": {"latitude": site["latitude"], "longitude": site["longitude"]},
        "data_format": "netcdf",
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as folder:
        raw = Path(folder) / "download"
        cdsapi.Client(quiet=True, progress=False).retrieve(DATASET, request, str(raw))
        if zipfile.is_zipfile(raw):
            with zipfile.ZipFile(raw) as archive:
                member, = [name for name in archive.namelist() if name.endswith(".nc")]
                content = archive.read(member)
            raw.write_bytes(content)
        raw.replace(target)
    return target
