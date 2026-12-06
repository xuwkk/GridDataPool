# Data sources and methods

This document explains the sources and methods behind the [GB29 builds](README.md).

- **GSP (Grid Supply Point)** is a [connection between transmission and distribution networks](https://www.elexon.co.uk/bsc/glossary/grid-supply-point/). Metering at this boundary supports electricity settlement; its net flow reflects downstream demand offset by embedded generation (e.g., the net load).
- **Elexon** [administers the Balancing and Settlement Code](https://www.elexon.co.uk/about/about-ELEXON/), reconciling traded and actual electricity volumes to settle differences. Its open [GP9 (GSP Period Data)](https://www.elexon.co.uk/bsc/data/open-settlement-data/) provides historical GSP settlement energy, including estimates and later revisions.
- **FES (Future Energy Scenarios)** is [NESO's annual energy scenario analysis](https://www.neso.energy/publications/future-energy-scenarios-fes). It explores pathways to 2050 to inform energy policy and network investment. Its regional data includes GSP IDs and approximate coordinates.

## Electrical model and limits

`build_case.py` uses GridForge's `load_case()` and `to_python()` with two bundled [PyPSA-GB sources at commit 8e084afe](https://github.com/andrewlyden/PyPSA-GB/tree/8e084afe4fb2d4be86f270d3f12ad3315eee2a3a/data/network/reduced_network):

- `sources/GBreducednetwork.m`: electrical parameters, preserved except for the deprecated `areas` field.
- `sources/buses_wgs84_backup.csv`: names and WGS84 coordinates (`x` = longitude, `y` = latitude); its voltage column is unused.

`sources/bus_names.csv` is a project-maintained lookup with two columns, `bus_id` and `name`, and 29 rows. Its ID/name pairs were checked against **Shihao Zhou (2025), _Overload Rotation to Increase Capacity of Transmission Boundaries_, Table 1, pp. 78–79** ([source](https://pure.manchester.ac.uk/ws/portalfiles/portal/1644278999/FULL_TEXT.PDF#page=78)). The names link the coordinate table to the case bus IDs.

The reference case has **29 buses, 99 branches and 66 generators**. It includes demand, shunts, voltage limits, generator limits/costs, branch impedances/ratings, taps and phase shifts. Base power is **100 MVA**; nominal voltages are **132/275/400 kV**; the reference bus is **27 (Sellindge)**. Active/reactive power uses MW/MVAr, `r/x/b` uses per-unit values, branch ratings use MVA and angles use degrees. The build checks DC-OPF feasibility at the reference demand of **56,325.86 MW**; this check concerns the static reference operating point.

## GP9

Elexon's CDCA-I030 table classifies the GSP ID, meter volume, import/export indicator, estimate flag and settlement-period fields used here as **Open**. Elexon approved P114 licences by data item, so this attribution is specific to the GP9 inputs. Contains BSC information licensed under the [BSC Open Data Licence](https://www.elexon.co.uk/bsc/data/open-data-requests/bsc-open-data-licence/). See the [field classifications](https://www.elexon.co.uk/bsc/consultation/data-release-consultation-p114-data-items/) and the [approval record, p. 8](https://www.elexon.co.uk/bsc/documents/groups/bcb/bcb-slides-7/#page=8).

[GP9](https://www.elexon.co.uk/bsc/data/open-settlement-data/) records half-hourly energy at each GSP, reflecting downstream demand after accounting for embedded generation. Raw CSVs have **12 columns**; the key fields are:

| Field | Meaning |
|---|---|
| `GSP Id` | Individual GSP identifier |
| `Settlement Date`, `Settlement Period` | Date and half-hour interval the energy relates to; normally 48 periods per day |
| `Meter Volume` | Energy in **MWh**, without a sign |
| `Import/Export Indicator` | `I` = import; `E` = export |
| `Estimate Indicator` | `T` = estimated; `F` = not flagged as estimated |
| `Settlement Run Type` | **RF** = final reconciliation; **DF** = dispute final, for later corrections |

`build_data.py` processes these records as follows:

1. **Select records.** Keep 2020–2024 settlement dates and RF/DF versions. Read the 2021–2026 publication archives to include possible later revisions. The 2020–2024 period provides five complete settlement years; the retained archive snapshot lacks complete RF coverage for 2025.
2. **Keep the latest revision.** The same GSP and half-hour may appear several times as settlement data are corrected. **CDCA (Central Data Collection Agent)** collects and aggregates metering data; `CDCA Run Number` identifies a processing run.

   We keep the record with the latest `Date of Aggregation` (when the data were aggregated). If two records for the same GSP and half-hour have the same aggregation date, we choose the larger `CDCA Run Number`. If both fields match, we choose the latest `Flow Run Date` (when the data flow was generated). This leaves one record per GSP and half-hour. Identical copies are kept once; if copies of the same version disagree, the build stops with an error.

3. **Convert energy to average power.** Net import from the transmission network is positive; net export to it is negative. Calculate `MW = signed MWh / 0.5`. Internally, energy is stored as integer kWh to preserve precision, so this becomes `MW = signed kWh / 500`.
4. **Align time and retain quality flags.** Use UTC interval-start timestamps, preserving leap days and the 46/50-period days at daylight-saving changes. Keep missing values blank and retain estimate flags for later screening.

See Elexon's [field definitions](https://www.elexon.co.uk/bsc/documents/data/open-settlement-data/data-item-descriptions/) and [settlement-period definition](https://www.elexon.co.uk/bsc/glossary/settlement-period/).

## Mapping GSP net load to GB29

We link historical GSP net-load series to the GB29 testbed by grouping selected GSPs around the **29 fixed bus locations**, using geographic proximity.

**Coordinate data.** Elexon GP9 supplies the GSP IDs and half-hourly energy records. We obtain GSP coordinates by matching those IDs exactly to the [NESO FES 2024 table](https://www.neso.energy/data-portal/regional-breakdown-fes-data-electricity/fes_2024_grid_supply_point_info). GB29 coordinates come from [PyPSA-GB's reduced-network coordinate table](https://github.com/andrewlyden/PyPSA-GB/blob/8e084afe4fb2d4be86f270d3f12ad3315eee2a3a/data/network/reduced_network/buses_wgs84_backup.csv), linked to case bus IDs through the project's ID/name lookup. Only GSPs passing coordinate matching, complete five-year coverage and the [configured quality limits](README.md#build_datapy) enter the mapping.

**Distance.** Let $(\phi_i,\lambda_i)$ be the latitude and longitude of GSP $i$, and $(\phi_b,\lambda_b)$ those of bus $b$, with all angles in radians. We use the **Haversine distance**, the shortest distance along a spherical Earth's surface:

$$
\begin{aligned}
a_{ib} &= \sin^2\!\left(\frac{\phi_i-\phi_b}{2}\right)
+\cos\phi_i\cos\phi_b\,
\sin^2\!\left(\frac{\lambda_i-\lambda_b}{2}\right), \\
d_{ib} &= 2R\arcsin\!\left(\sqrt{a_{ib}}\right).
\end{aligned}
$$

where $R=6371.0088$ km is the Earth radius used in the calculation.

**Assignment.** Each selected GSP is assigned to its nearest GB29 bus:

$$
m(i)=\operatorname*{arg\,min}_{b\in\{1,\ldots,29\}} d_{ib}.
$$

**Aggregation.** For each half-hour $t$, the net load at bus $b$ is the sum of the net loads of its assigned GSPs:

$$
P_b(t)=\sum_{\substack{i\in\mathcal{S}\\m(i)=b}}p_i(t),
$$

where $\mathcal{S}$ is the selected GSP set and $p_i(t)$ is the signed half-hourly average power in MW. Each GSP contributes once, so aggregation preserves the selected GSPs' total net load at every time step, without rescaling.

> Note: This is a **geographic mapping** for constructing bus-level time series. It does not establish the GSPs' actual electrical connections or the buses' physical supply areas.

## Weather

**Source.** We use [ERA5 hourly time-series data on single levels](https://cds.climate.copernicus.eu/datasets/reanalysis-era5-single-levels-timeseries) from the Copernicus Climate Data Store (CDS) for **2020–2024**. Produced by ECMWF for the Copernicus Climate Change Service, ERA5 combines a weather model with observations to reconstruct historical atmospheric conditions. 

> Note: It is **retrospective reanalysis**, **not** a forecast available ahead of the target time.

**Spatial matching.** Each GB29 bus is represented by the nearest point on ERA5's **0.25° × 0.25° latitude–longitude grid**, selected by CDS using the bus coordinates.

**Features.** Eleven source variables are converted into ten features:

| Feature | Unit | Processing |
|---|---|---|
| `temperature_2m` | °C | Convert 2 m temperature from kelvin. |
| `relative_humidity_2m` | % | Derive from 2 m temperature and dewpoint using the [Magnus approximation over water](https://era-explorer.climate.copernicus.eu/notebooks/content/humidity/humidity_monthly_climatology.html). |
| `shortwave_radiation` | W/m² | Divide the preceding hour's downward solar energy (J/m²) by 3,600 seconds. |
| `wind_u_100m` | m/s | Retain the 100 m eastward wind component. |
| `wind_v_100m` | m/s | Retain the 100 m northward wind component. |
| `wind_speed_10m` | m/s | Magnitude of the 10 m eastward/northward components: $\sqrt{u_{10}^2+v_{10}^2}$. |
| `cloud_cover` | % | Convert total cloud fraction to percent. |
| `precipitation` | mm | Preceding-hour precipitation, including snow water equivalent; convert metres to millimetres. |
| `surface_pressure` | hPa | Convert surface pressure from Pa to hPa. |
| `boundary_layer_height` | m | Retain the atmospheric boundary-layer height. |

**Time convention.** Each bus has **43,848 hourly records**, from `2020-01-01 00:00 UTC` through `2024-12-31 23:00 UTC`. At the validity time `time_utc`, radiation is the **preceding-hour mean** and precipitation is the **preceding-hour total**; all other features describe that instant. For example, radiation and precipitation labelled `01:00 UTC` describe **00:00–01:00 UTC**. Source accumulations already cover individual hours, so no differencing is needed. See the [ERA5 time definitions](https://confluence.ecmwf.int/spaces/CKB/pages/76414402/ERA5%2Bdata%2Bdocumentation).

Weather remains hourly and net load remains half-hourly. The build does not interpolate, fill gaps or join the two datasets. Raw deature values are retained.
