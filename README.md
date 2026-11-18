# Grid Data Pool

**Power networks and operating data, connected in space and time.**

## Motivation

Realistic power-system experiments depend on **where power is consumed and produced, and how those locations vary together over time**. Network models and operational records are often available separately; finding time series that correspond to the network's nodes is much harder.

A common workaround is to rescale profiles from unrelated sources and assign them to a test network (for example an IEEE standard testbed). This can match power levels, but arbitrary bus assignments disconnect the profiles' spatial relationships from the network's geography and topology. Correlations between time series may survive scaling while losing their physical meaning at the assigned locations. That mismatch matters because the location and coincidence of demand peaks or renewable shortfalls shape power flows, congestion and resource needs.

## Boundary

**Grid Data Pool connects public network models with operational records and weather data from the same geographic region.** We prioritize real operating patterns, retain source locations and common time references, and document how measurements are selected, mapped and aggregated to model buses. Each case makes the spatial correspondence and its assumptions explicit, providing a reproducible foundation for studies that need both a network and spatiotemporal data.

Each regional case pairs a network model with operational and weather data mapped to its buses. GB29 currently provides a standalone PYPOWER case, net load and weather; its build validates the reference case with DC optimal power flow.

## Coverages

The first case, **[GB29](GB29/README.md)**, combines a reduced Great Britain network in PYPOWER format, **2020–2024 net load geographically mapped to 29 buses**, and hourly ERA5 weather reanalysis. 

Further regional cases can follow the same approach.

## Installation

Git and Conda are required.

Clone the repository (replace `OWNER/REPOSITORY` with its GitHub path):

```bash
git clone https://github.com/OWNER/REPOSITORY.git GridDataPool
cd GridDataPool
```

Create a Conda environment and install the dependencies:

```bash
conda env create -n grid-data-pool -f environment.yml
conda activate grid-data-pool
```

For an existing environment, use `conda env update -n YOUR_ENV -f environment.yml` instead, then activate it.

## Build GB29

The repository includes code and small reference inputs. **Net-load and weather datasets are not included and must be generated locally.**

Before downloading weather, configure your [CDS API key](https://cds.climate.copernicus.eu/how-to-api) in `~/.cdsapirc` and accept the [ERA5 dataset licence](https://cds.climate.copernicus.eu/datasets/reanalysis-era5-single-levels-timeseries?tab=download).

From the repository root, run:

```bash
cd GB29
python build_case.py
python build_data.py
python build_weather.py
```

The data builders download the required source data and reuse local caches. The PYPOWER case, net-load table and weather ZIP are saved in `GB29/`. See the [GB29 README](GB29/README.md) for options and output formats.
