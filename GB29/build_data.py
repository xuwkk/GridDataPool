"""Build 2020-2024 GSP net load, screen quality and aggregate selected GSPs to GB29."""

import argparse
import zipfile
from pathlib import Path
from urllib.request import urlretrieve

import numpy as np
import pandas as pd

from build_case import read_bus_coordinates

ROOT = Path(__file__).resolve().parent
SOURCES = ROOT / "sources"
# These are publication years containing later RF/DF revisions of 2020-2024 data.
PUBLICATION_YEARS = range(2021, 2027)


# Download
def download(url, target):
    if target.exists():
        print(f"Using cached {target.name}", flush=True)
        return

    # Rename only after completion so interrupted downloads are not reused.
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".part")
    print(f"Downloading {target.name}", flush=True)
    try:
        urlretrieve(url, temporary)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def download_sources():
    for year in PUBLICATION_YEARS:
        name = f"GP9_{year}.zip"
        download(f"https://elexon-open-data.s3.amazonaws.com/{name}", SOURCES / "gp9" / name)


# Read and reconcile GP9 for each GSP half-hour net load in 2020 - 2024
def read_gp9():
    # Obtain 87696 half-hour slots
    days = pd.date_range("2020-01-01", "2025-01-01", freq="D", tz="Europe/London")
    utc = days.tz_convert("UTC") # UTC half-hours; clock-change days have 46 or 50 settlement periods.
    day_keys = days[:-1].strftime("%Y%m%d").astype(int)
    starts = dict(zip(day_keys, ((utc[:-1] - utc[0]) / pd.Timedelta(minutes=30)).astype(int)))
    lengths = dict(zip(day_keys, ((utc[1:] - utc[:-1]) / pd.Timedelta(minutes=30)).astype(int)))
    times = pd.date_range(utc[0], utc[-1], freq="30min", inclusive="left", name="time_utc")
    
    states = {}
    columns = [
        "Settlement Date", "Settlement Period", "GSP Id", "Settlement Run Type",
        "Date of Aggregation", "CDCA Run Number", "Flow Run Date",
        "Meter Volume", "Import/Export Indicator", "Estimate Indicator",
    ]

    # Read monthly CSVs directly from ZIPs, in chunks.
    for year in PUBLICATION_YEARS:
        with zipfile.ZipFile(SOURCES / "gp9" / f"GP9_{year}.zip") as archive:
            members = sorted(name for name in archive.namelist() if name.endswith(".csv"))
            for number, member in enumerate(members, 1):
                print(f"Reading {member} ({number}/{len(members)} in {year})", flush=True)
                with archive.open(member) as stream:
                    for frame in pd.read_csv(stream, usecols=columns, chunksize=500_000):
                        # Select settlement dates and final reconciliation runs.
                        frame = frame.loc[
                            frame["Settlement Date"].between(20200101, 20241231)
                            & frame["Settlement Run Type"].isin(["RF", "DF"])
                        ].copy()
                        if frame.empty:
                            continue

                        # Validate fields and assign each record to its UTC half-hour.
                        period = frame["Settlement Period"]
                        if (frame.isna().any().any() or not period.eq(period.round()).all()
                                or not period.between(1, frame["Settlement Date"].map(lengths)).all()):
                            raise ValueError(f"Missing field or invalid settlement period in {member}")
                        frame["slot"] = (frame["Settlement Date"].map(starts) + period - 1).astype(int)

                        # Preserve source precision as signed integer kWh.
                        volume = frame["Meter Volume"].to_numpy()
                        kwh = np.rint(volume * 1000)
                        if (not (np.isfinite(volume) & (volume >= 0)).all()
                                or not np.allclose(kwh, volume * 1000, atol=1e-5, rtol=0)
                                or not (kwh <= np.iinfo(np.int32).max).all()
                                or not frame["Import/Export Indicator"].isin(["I", "E"]).all()
                                or not frame["Estimate Indicator"].isin(["T", "F"]).all()):
                            raise ValueError(f"Invalid meter volume or flag in {member}")
                        frame["kwh"] = (kwh * np.where(frame["Import/Export Indicator"] == "I", 1, -1)).astype(np.int32)
                        frame["estimated"] = frame["Estimate Indicator"] == "T"
                        frame["run"] = frame["Settlement Run Type"].map({"RF": 1, "DF": 2}).astype(np.uint8)

                        # Revision order: aggregation date, CDCA run, then publication date.
                        run = frame["CDCA Run Number"]
                        if not (run.between(0, 99) & run.eq(run.round())).all():
                            raise ValueError(f"Invalid CDCA run number in {member}")
                        frame["version"] = (
                            (frame["Date of Aggregation"].astype(np.uint64) * 100 + run.astype(np.uint64))
                            * 100000000 + frame["Flow Run Date"].astype(np.uint64)
                        )

                        # Deduplicate shared group totals; conflicting copies are invalid.
                        key = ["GSP Id", "slot", "version"]
                        values = ["kwh", "estimated", "run"]
                        duplicates = frame.loc[frame.duplicated(key, keep=False)]
                        if not duplicates.empty and (duplicates.groupby(key)[values].nunique() > 1).any().any():
                            raise ValueError(f"Conflicting same-version records in {member}")
                        latest = frame.sort_values("version").drop_duplicates(["GSP Id", "slot"], keep="last")

                        # Keep the latest revision across chunks and archives.
                        for gsp, part in latest.groupby("GSP Id", sort=False):
                            if gsp not in states:
                                states[gsp] = {
                                    "version": np.zeros(len(times), dtype=np.uint64),
                                    "kwh": np.zeros(len(times), dtype=np.int32),
                                    "estimated": np.zeros(len(times), dtype=bool),
                                    "run": np.zeros(len(times), dtype=np.uint8),
                                }
                            state = states[gsp]
                            slots = part["slot"].to_numpy(dtype=int)
                            version = part["version"].to_numpy(dtype=np.uint64)
                            equal = version == state["version"][slots]
                            newer = version > state["version"][slots]
                            for field in values:
                                value = part[field].to_numpy()
                                if not np.array_equal(state[field][slots[equal]], value[equal]):
                                    raise ValueError(f"Conflicting retained {field} for {gsp} in {member}")
                                state[field][slots[newer]] = value[newer]
                            state["version"][slots[newer]] = version[newer]
    if not states:
        raise ValueError("No RF/DF records found for 2020-2024")
    return times, dict(sorted(states.items()))


# Match coordinates
def match_fes(states):
    # Exact IDs only; no aliases or borrowed coordinates.
    fes = pd.read_csv(SOURCES / "fes2024_gsp_info.csv", encoding="utf-8-sig",
                      usecols=["GSP ID", "Name", "Latitude", "Longitude"], dtype={"GSP ID": str})
    if fes["GSP ID"].isna().any() or not fes["GSP ID"].is_unique:
        raise ValueError("FES GSP IDs must be present and unique")
    # Keep unmatched GSPs with empty metadata.
    coordinates = fes.set_index("GSP ID").reindex(sorted(states)).rename(columns={
        "Name": "name", "Latitude": "latitude", "Longitude": "longitude",
    }).rename_axis("gsp_id")
    coordinates["fes_matched"] = coordinates.index.isin(fes["GSP ID"])

    # Matched coordinates must be valid.
    matched = coordinates.loc[coordinates["fes_matched"]]
    if not (matched["latitude"].between(-90, 90) & matched["longitude"].between(-180, 180)).all():
        raise ValueError("Matched FES coordinates are missing or invalid")
    print(f"FES coordinates: {len(matched)}/{len(states)} GSPs matched; all GSPs remain in the summary.", flush=True)
    return coordinates


def longest_run(mask):
    # False padding includes runs at either end.
    edges = np.diff(np.r_[False, mask, False].astype(np.int8))
    lengths = np.flatnonzero(edges == -1) - np.flatnonzero(edges == 1)
    return int(lengths.max(initial=0))


# Measure quality and select GSPs
def build_coverage(times, states, coordinates, max_zero_hours=24, max_constant_hours=24, max_estimated_pct=100):
    coverage = coordinates.copy()
    coverage["expected_periods"] = len(times)
    coverage["present_periods"] = [np.count_nonzero(states[g]["version"]) for g in coverage.index]
    coverage["missing_periods"] = len(times) - coverage["present_periods"]

    # Missing records break runs and do not count as zeros.
    quality = []
    for gsp in coverage.index:
        state = states[gsp]
        available = state["version"] != 0
        kwh = state["kwh"]
        count = coverage.at[gsp, "present_periods"]
        estimated_pct = 100 * np.count_nonzero(available & state["estimated"]) / count if count else np.nan
        zero_hours = longest_run(available & (kwh == 0)) / 2
        same = available[1:] & available[:-1] & (kwh[1:] == kwh[:-1]) & (kwh[1:] != 0)
        pairs = longest_run(same)
        # n equal adjacent pairs span n + 1 periods.
        constant_hours = (pairs + 1) / 2 if pairs else 0
        quality.append((estimated_pct, zero_hours, constant_hours))
    coverage[["estimated_pct", "longest_zero_hours", "longest_constant_nonzero_hours"]] = quality

    # Keep every row; mark those passing all five rules.
    coverage["selected"] = (
        coverage["fes_matched"]
        & coverage["missing_periods"].eq(0)
        & coverage["estimated_pct"].le(max_estimated_pct)
        & coverage["longest_zero_hours"].lt(max_zero_hours)
        & coverage["longest_constant_nonzero_hours"].lt(max_constant_hours)
    )
    # Round only after selection.
    coverage["estimated_pct"] = coverage["estimated_pct"].round(6)
    return coverage


# Map to GB29
def map_gb29(coverage):
    # Sort bus IDs to resolve exact distance ties consistently.
    buses = pd.DataFrame(read_bus_coordinates()).set_index("bus_id").sort_index()
    selected = coverage["selected"]
    gsp = np.radians(coverage.loc[selected, ["latitude", "longitude"]].to_numpy())
    bus = np.radians(buses[["latitude", "longitude"]].to_numpy())

    # Haversine distance in km.
    delta = gsp[:, None, :] - bus[None, :, :]
    a = (np.sin(delta[:, :, 0] / 2) ** 2
         + np.cos(gsp[:, None, 0]) * np.cos(bus[None, :, 0]) * np.sin(delta[:, :, 1] / 2) ** 2)
    distances = 2 * 6371.0088 * np.arcsin(np.sqrt(np.clip(a, 0, 1)))
    nearest = distances.argmin(axis=1)

    # Only selected GSPs receive a mapping.
    coverage = coverage.copy()
    coverage["gb29_bus_id"] = pd.Series(pd.NA, index=coverage.index, dtype="Int64")
    coverage["distance_km"] = np.nan
    coverage.loc[selected, "gb29_bus_id"] = buses.index.to_numpy()[nearest]
    coverage.loc[selected, "distance_km"] = distances[np.arange(len(nearest)), nearest].round(3)

    # Include empty buses in the printed summary.
    counts = coverage.loc[selected].groupby("gb29_bus_id").agg(
        gsp_count=("distance_km", "size"), max_distance_km=("distance_km", "max"))
    report = buses[["name"]].join(counts)
    report["gsp_count"] = report["gsp_count"].fillna(0).astype(int)
    print("GB29 geographic assignments (selected GSPs only):", flush=True)
    print(report.to_string(), flush=True)
    return coverage


# Aggregate net load
def aggregate_gb29(power, coverage):
    mapping = coverage.loc[coverage["selected"], "gb29_bus_id"].astype(int)
    selected = power.loc[:, mapping.index]
    if not np.isfinite(selected.to_numpy()).all():
        raise ValueError("Selected GSP series contain missing or non-finite values")
    gb29 = selected.T.groupby(mapping).sum().T.reindex(columns=range(1, 30))

    # Require every bus and preserve total MW at each time.
    if (not np.isfinite(gb29.to_numpy()).all()
            or not np.allclose(gb29.sum(axis=1), selected.sum(axis=1), rtol=0, atol=1e-8)):
        raise ValueError("GB29 aggregation has an empty bus or does not preserve total net load")
    return gb29


# Build and save tables
def save_data(times, states, coordinates, max_zero_hours=24, max_constant_hours=24, max_estimated_pct=100):
    coverage = build_coverage(times, states, coordinates, max_zero_hours, max_constant_hours, max_estimated_pct)
    coverage = map_gb29(coverage)

    # Intermediate GSP tables include all FES matches, even if screening rejects them.
    states = {g: states[g] for g in coverage.index[coverage["fes_matched"]]}
    # Average MW = signed kWh / 500; keep missing records blank.
    present = pd.DataFrame({g: s["version"] != 0 for g, s in states.items()}, index=times)
    power = pd.DataFrame({g: s["kwh"] / 500 for g, s in states.items()}, index=times).where(present)
    estimated = pd.DataFrame({g: s["estimated"].astype(np.int8) for g, s in states.items()}, index=times).where(present)

    gb29 = aggregate_gb29(power, coverage)

    # A shared tag links each selection, mapping and aggregate.
    limits = [str(float(value)).removesuffix(".0")
              for value in (max_zero_hours, max_constant_hours, max_estimated_pct)]
    tag = f"zero{limits[0]}h_constant{limits[1]}h_est{limits[2]}pct"

    selected = coverage.index[coverage["selected"]]
    for name, table, precision in [
        ("intermediate/net_load_2020_2024.csv.gz", power, "%.3f"),
        ("intermediate/estimated_2020_2024.csv.gz", estimated, "%.0f"),
        (f"intermediate/net_load_selected_2020_2024_{tag}.csv.gz", power[selected], "%.3f"),
        (f"intermediate/estimated_selected_2020_2024_{tag}.csv.gz", estimated[selected], "%.0f"),
        (f"gsp_coverage_2020_2024_{tag}.csv", coverage, None),
    ]:
        target = ROOT / name
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + ".part")
        compression = {"method": "gzip", "compresslevel": 6, "mtime": 0} if name.endswith(".gz") else None
        print(f"Writing {name}", flush=True)
        # Replace each file only after writing it successfully.
        try:
            table.to_csv(temporary, float_format=precision, compression=compression)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)

    # Save one half-hourly net-load CSV per bus, using the weather ZIP's filenames.
    target = ROOT / f"gb29_net_load_2020_2024_{tag}.zip"
    temporary = target.with_suffix(".zip.part")
    print(f"Writing {target.name}", flush=True)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for bus_id, series in gb29.items():
                archive.writestr(
                    f"bus_{bus_id:02d}.csv",
                    series.rename("net_load_mw").to_csv(
                        float_format="%.3f", date_format="%Y-%m-%dT%H:%M:%SZ"),
                )
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"Build complete ({tag}): {len(times):,} half-hour rows, {len(states)} FES-matched series, "
          f"{len(selected)} selected and aggregated to {gb29.shape[1]} buses; "
          f"{len(coverage)} GSPs in the summary.", flush=True)


# Command-line options
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-zero-hours", type=float, default=24, metavar="HOURS",
                        help="Exclude GSPs with a zero run of HOURS or longer (default: 24).")
    parser.add_argument("--max-constant-hours", type=float, default=24, metavar="HOURS",
                        help="Exclude GSPs with identical nonzero values for HOURS or longer (default: 24).")
    parser.add_argument("--max-estimated-pct", type=float, default=100, metavar="PCT",
                        help="Maximum estimated percentage, inclusive (0-100; default: 100 disables this filter).")
    args = parser.parse_args()
    if not all(np.isfinite(value) and value > 0 for value in (args.max_zero_hours, args.max_constant_hours)):
        parser.error("Run limits must be positive, finite numbers of hours.")
    if not np.isfinite(args.max_estimated_pct) or not 0 <= args.max_estimated_pct <= 100:
        parser.error("Estimated percentage must be a finite number from 0 to 100.")

    download_sources()
    times, states = read_gp9()
    coordinates = match_fes(states)
    save_data(times, states, coordinates, args.max_zero_hours, args.max_constant_hours, args.max_estimated_pct)
