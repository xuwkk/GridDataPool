# GB29 model, net load and weather

Build a reduced Great Britain 29-bus testbed with geographically mapped net-load and weather time series. This README covers setup, commands and outputs; [Details.md](Details.md) explains the data sources and methods.

![GB29 overview: power network, Elexon net load and ERA5 weather](figures/griddatapool_overview.png)

> GB29 is a legacy static testbed. Gird-supply-point (GSP)-to-bus mapping is geographic and does not establish electrical connectivity; selected GSPs cover only part of GB demand. Bus weather is a geographic proxy for its assigned GSPs. ERA5 and revised settlement data provide retrospective information, so experiments must account for what was available at the historical decision time.

The dataset combines:

- **Network:** 29 buses, 99 branches and 66 generators from the reduced network distributed with [PyPSA-GB](https://github.com/andrewlyden/PyPSA-GB/tree/8e084afe4fb2d4be86f270d3f12ad3315eee2a3a/data/network/reduced_network).
- **Net load:** 2020–2024 half-hourly average MW derived from [Elexon GP9](https://www.elexon.co.uk/bsc/data/open-settlement-data/) based on quality, with positive values for net import and negative values for net export.
- **Spatial mapping:** GSP IDs are matched to coordinates in [NESO FES 2024](https://www.neso.energy/data-portal/regional-breakdown-fes-data-electricity/fes_2024_grid_supply_point_info). Selected GSPs are assigned to the nearest GB29 bus using Haversine distance and their time series are summed.
- **Weather:** 2020–2024 hourly ERA5 reanalysis from the [Climate Data Store](https://cds.climate.copernicus.eu/datasets/reanalysis-era5-single-levels-timeseries), using the nearest weather grid point to each 29 bus.

Start with these bundled files:

```text
GB29/
├── README.md
├── Details.md
├── figures/
│   ├── griddatapool_overview.png
│   └── uk-reduced-network-map.html
├── build_case.py
├── build_data.py
├── build_weather.py
├── case_gb29.py                 # Bundled case
└── sources/
    ├── GBreducednetwork.m      # Network parameters
    ├── bus_names.csv          # Literature-checked bus ID/name mapping
    ├── buses_wgs84_backup.csv # GB29 bus coordinates
    └── fes2024_gsp_info.csv    # GSP coordinates
```

Follow the [installation instructions](../README.md#installation) in the root README.

If you need weather downloads, follow the [CDS setup instructions](https://cds.climate.copernicus.eu/how-to-api), store the key in `~/.cdsapirc`, and accept the [dataset licence](https://cds.climate.copernicus.eu/datasets/reanalysis-era5-single-levels-timeseries?tab=download).

Run the following commands from the `GB29` directory. Each build can run independently.

## build_case.py

```bash
python build_case.py
```

Exports `case_gb29.py` through GridForge and updates the required base map at [`figures/uk-reduced-network-map.html`](figures/uk-reduced-network-map.html). It checks the reference case with PYPOWER's static DC optimal power flow (`rundcopf`). All builds use the same bus ID/name lookup and coordinates. See [Electrical model and limits](Details.md#electrical-model-and-limits).

## build_data.py

```bash
python build_data.py
```

Reads GP9 records, converts energy to average MW, selects GSPs and aggregates their time series to GB29. Among the **369 observed GSP IDs**, **356** match FES exactly, and **349 of those** have complete 2020–2024 coverage. The default quality limits retain **296 GSPs**.

You can also control the selected GSPs by

| Option | Default | Selection rule |
|---|---:|---|
| `--max-zero-hours` | 24 | Longest continuous zero run is strictly shorter than this many hours. |
| `--max-constant-hours` | 24 | Longest continuous run of identical nonzero values is strictly shorter than this many hours. |
| `--max-estimated-pct` | 100 | Estimated share of present records is at most this percentage; 100 disables this filter. |

An **exact GSP ID match to FES** and complete five-year coverage are always required. Run lengths include estimated records; identical nonzero values can be positive or negative. Use, for example, `--max-estimated-pct 1` to allow at most 1% estimated records.

Output filenames encode the three limits in `{tag}`. With defaults, `{tag}` is `zero24h_constant24h_est100pct`.

- `gb29_net_load_2020_2024_{tag}.zip` contains **29 CSVs**, `bus_01.csv` … `bus_29.csv`, matching the case bus IDs. Each contains `time_utc` and `net_load_mw`: **87,696 half-hourly rows**, MW rounded to three decimals and no missing values. Timestamps are UTC interval starts. No rescaling is applied. The default total net load averages **23.005 GW** and peaks at **40.702 GW**.
- `gsp_coverage_2020_2024_{tag}.csv` describes **all 369 GSPs**, sorted by ID, including those excluded from the aggregate. It has the following columns:

| Columns | Meaning |
|---|---|
| `gsp_id`, `name` | GP9 ID and FES name, matched by ID; unmatched names are blank. |
| `latitude`, `longitude`, `fes_matched` | FES coordinates and exact-ID match flag; unmatched coordinates are blank. |
| `expected_periods`, `present_periods`, `missing_periods` | Expected count (87,696), observed count and difference; recorded zeros count as present. |
| `estimated_pct` | Estimated share of present records, in percent; blank when no records are present. |
| `longest_zero_hours`, `longest_constant_nonzero_hours` | Longest continuous runs in hours; identical nonzero runs require at least two periods and include negative values. |
| `selected` | Whether coordinate matching, completeness and all three quality rules pass. |
| `gb29_bus_id`, `distance_km` | Nearest GB29 bus and distance; blank for unselected GSPs. |

See [GP9 processing](Details.md#gp9) and [GSP-to-GB29 mapping](Details.md#mapping-gsp-net-load-to-gb29) for the methods.

Read a bus directly from the ZIP without extracting it:

```python
from zipfile import ZipFile
import pandas as pd

with ZipFile("gb29_net_load_2020_2024_zero24h_constant24h_est100pct.zip") as archive:
    with archive.open("bus_01.csv") as stream:
        net_load = pd.read_csv(stream, parse_dates=["time_utc"])
# net_load columns: time_utc, net_load_mw
```

## build_weather.py

```bash
python build_weather.py
```

Creates `gb29_weather_era5_2020_2024.zip` with ten hourly weather features for each aggregated 29 bus. It downloads ERA5 through CDS and reuses cached NetCDF files. Values are retained without manual quality screening. Use `--start-year` and `--end-year` to choose another period. See [Weather methodology](Details.md#weather).

| File inside ZIP | Contents |
|---|---|
| `bus_01.csv` … `bus_29.csv` | One file per GB29 bus ID: `time_utc` plus ten weather features. The default 2020–2024 output has **43,848 hourly rows** per bus. |
| `bus_metadata.csv` | Bus ID/name, bus and ERA5 grid coordinates, distance in km, row count and actual start/end timestamps. |
| `metadata.json` | Data source and licence, requested years, feature units, time definitions and processing notes. |

## Files after running

Final datasets remain at the top level, GSP intermediate tables in `intermediate/`, and original inputs in `sources/`:

```text
GB29/
├── README.md
├── Details.md
├── build_case.py, build_data.py, build_weather.py
├── case_gb29.py
├── figures/
│   ├── griddatapool_overview.png
│   └── uk-reduced-network-map.html
├── gb29_net_load_2020_2024_{tag}.zip
├── gsp_coverage_2020_2024_{tag}.csv
├── gb29_weather_era5_2020_2024.zip
├── intermediate/          # GSP power and estimate-flag tables
└── sources/               # Network, FES, GP9 and ERA5 source files
```

> Net-load timestamps label half-hour interval starts. Weather timestamps are hourly validity times; radiation and precipitation describe the preceding hour. Account for these different time conventions when joining the datasets.

## GSP-level outputs

The tables in `intermediate/` retain individual GSP time series for other spatial aggregations or targeted power system testbeds.

| Filename | Contents |
|---|---|
| `net_load_2020_2024.csv.gz` | MW for all 356 FES-matched GSPs over the years; gaps are retained. |
| `estimated_2020_2024.csv.gz` | Aligned flags: 1 = estimated, 0 = not flagged as estimated, blank = missing. |
| `net_load_selected_2020_2024_{tag}.csv.gz` | MW for selected GSPs; 296 GSP columns with defaults. |
| `estimated_selected_2020_2024_{tag}.csv.gz` | Aligned estimate flags for the selected GSPs. |

Each table has 87,696 rows, with `time_utc` followed by sorted GSP IDs. Each power/flag pair has identical timestamps and columns. For example, the all-matched power table starts as follows (`—` represents a blank CSV cell):

| time_utc | ABHA1 | AXMI_H | BUSH_1 |
|---|---:|---:|---:|
| 2020-01-01 00:00:00+00:00 | 142.180 | — | 48.060 |
| 2020-01-01 00:30:00+00:00 | 149.080 | — | 51.890 |

For example, you can directly use these data for forecasting task; map and recale to a standard IEEE testbed. But keep in mind, if you do it, you may not have the spatio correlation kept.

## Data sources and licences

| Input | Original source | Published licence or attribution |
| --- | --- | --- |
| network | Manolis Belivanis, University of Strathclyde. W. A. Bukhsh prepared the MATPOWER case, distributed via PyPSA-GB. [Original archive](https://webhomes.maths.ed.ac.uk/OptEnergy/NetworkData/reducedGB/) | PyPSA-GB lists the reduced network as **GPL-3.0**. The original case header requests credit to Belivanis and Strathclyde. [PyPSA-GB data sources](https://pypsa-gb.readthedocs.io/en/latest/reference/data/data_sources.html#comprehensive-data-sources-table) |
| bus locations | [PyPSA-GB coordinate file](https://github.com/andrewlyden/PyPSA-GB/blob/8e084afe4fb2d4be86f270d3f12ad3315eee2a3a/data/network/reduced_network/buses_wgs84_backup.csv) and our [bus ID/name lookup](Details.md#electrical-model-and-limits) | No separate licence identified for the coordinate CSV. |
| net load | Elexon [GP9 settlement energy](https://www.elexon.co.uk/bsc/data/open-settlement-data/), aggregated to model buses | Contains BSC information licensed under the [BSC Open Data Licence](https://www.elexon.co.uk/bsc/data/open-data-requests/bsc-open-data-licence/). See the [GP9 field classification](Details.md#gp9). |
| GSP locations | NESO [FES 2024 Grid Supply Point Info](https://www.neso.energy/data-portal/regional-breakdown-fes-data-electricity/fes_2024_grid_supply_point_info) | [NESO Open Data Licence v1.0](https://www.neso.energy/data-portal/neso-open-licence). Supported by National Energy SO Open Data. |
| weather | [ERA5 hourly time series](https://doi.org/10.24381/1cf1ad76), produced by ECMWF for the Copernicus Climate Change Service. We sample bus locations and derive hourly features. | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), as recorded in the [CDS catalogue](https://cds.climate.copernicus.eu/api/catalogue/v1/collections/reanalysis-era5-single-levels-timeseries). |
