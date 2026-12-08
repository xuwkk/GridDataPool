# Grid Data Pool

[![Version](https://img.shields.io/github/v/tag/xuwkk/GridDataPool?sort=semver&label=version)](https://github.com/xuwkk/GridDataPool/tags)
[![Case validation](https://github.com/xuwkk/GridDataPool/actions/workflows/case-validation.yml/badge.svg?branch=master)](https://github.com/xuwkk/GridDataPool/actions/workflows/case-validation.yml)

**An open-source collection linking power grid models, operating data, and weather in space and time for research in optimization and learning.**

## Motivation

Realistic power-system experiments depend on **where power is consumed and produced, and how those locations vary together over time**. Network models and operational records are often available separately; finding time series that correspond to the network's nodes is much harder.

Here are a few situations where you might need them.

1. **Power forecasting with spatial information.** You want to forecast wind generation or net load at a given location. Can weather and power data from neighboring locations improve your forecast? To test that idea, you need to know where each series comes from and how the sites vary together.

2. **Data-driven grid optimization.** You are building a data-driven AC optimal power flow solver. You can train it on independently sampled bus loads, but how well will it perform when demand rises across several nearby buses at the same time? Bus-level profiles let you test the solver under those conditions.

3. **Grid expansion and data-center siting.** You are choosing where to connect a new data center. Two candidate buses may have similar local demand, yet adding the same load at each can put pressure on different transmission lines. Replaying demand and renewable generation across the network over years helps you identify which site would require fewer upgrades and where reinforcement would be needed.

4. **Decision-focused learning.** You are building a net-load forecaster and want to know how its errors affect dispatch costs. Underestimating demand by 10 MW at a congested bus can cost more than making the same error elsewhere. Linking forecasts and realized demand to the same network lets you measure that difference.

A common workaround is to rescale profiles from other regions and assign them to the buses of a standard test system. This can match the system’s demand level and preserve correlations between the original series. With arbitrary bus assignments, however, those correlations lose their geographic meaning. Two loads that peak together because they experience the same weather may end up on opposite sides of the model network.

## Boundary

**Grid Data Pool connects public network models with operational records and weather data from the same geographic region.** We prioritize real operating patterns, retain source locations and common time references, and document how measurements are selected, mapped and/or aggregated to model buses. Each case makes the spatial correspondence and its assumptions explicit, providing a reproducible foundation for grid optimization and learning research.

Each completed dataset uses the same three scripts. Power ZIPs contain one time-series CSV per bus. Weather CSVs use bus IDs for GB29 and TX123, and load-zone and wind-farm IDs for IL200.

| Script | What it builds |
| --- | --- |
| `build_case.py` | Converts the source network to a standalone PYPOWER case |
| `build_data.py` | Assigns power profiles (load, solar, wind) to buses |
| `build_weather.py` | Collects historical weather features at the case's weather locations |

## Coverage

- **[GB29](GB29/README.md)** models the reduced Great Britain network with 29 buses, 99 branches and 66 generators. For 2020–2024, it pairs half-hourly Elexon net load mapped geographically to each bus with hourly ERA5 weather reanalysis.
- **[TX123](TX123/README.md)** models a synthetic Texas network with 123 buses, 255 branches and 138 conventional generators. For 2017–2021, it pairs separate hourly load, wind and solar profiles at each bus with hourly NLDAS-2 weather data.
- **[IL200](IL200/README.md)** models a synthetic Illinois network with 200 buses, 245 branches, 38 synchronous generators and 11 wind generators. It pairs 2017 hourly bus loads allocated from six zones and available wind power derived from PNNL profiles with ERA5 weather at the six zone centers and six wind farms.

## Data sources and licences

| Case | Source and licence overview |
| --- | --- |
| [GB29](GB29/README.md#data-sources-and-licences) | PyPSA-GB network, Elexon settlement data, NESO coordinates and ERA5 weather. Licence terms vary by input. |
| [TX123](TX123/README.md#data-sources-and-licences) | The TX-123BT v6 release includes the synthetic network, power profiles and historical weather under CC BY 4.0. |
| [IL200](IL200/README.md#data-sources-and-licences) | ACTIVSg200 network and zonal loads, CURENT wind variant, ACTIVSg200r commitment parameters, PNNL wind profiles and ERA5 weather. |

## Installation

All cases use the same Conda environment. With Git and Conda (e.g. Miniconda) installed, run:

```bash
git clone https://github.com/xuwkk/GridDataPool.git
cd GridDataPool
conda env create -n grid-data-pool -f environment.yml
conda activate grid-data-pool
```

To install a specific release, replace the `git clone` line above with the following command with selected tag, then follow the same Conda steps. 

```bash
git clone --branch v0.1.0 https://github.com/xuwkk/GridDataPool.git
```

To generate the power and weather ZIPs locally, follow the build instructions for your case. For GB29 and IL200 weather downloads, first configure a Copernicus Climate Data Store (CDS) API token and accept the ERA5 dataset licence. [GB29 build](GB29/README.md) · [TX123 build](TX123/README.md#build-case) · [IL200 weather build and CDS setup](IL200/README.md#build-weather)
