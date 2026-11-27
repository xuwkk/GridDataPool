"""Build the GB29 reference case with GridForge and a minimal static DC check."""

import csv
import hashlib
import json
import re
from collections import Counter
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent
COMMIT = "8e084afe4fb2d4be86f270d3f12ad3315eee2a3a"
SOURCE_URL = f"https://github.com/andrewlyden/PyPSA-GB/blob/{COMMIT}/data/network/reduced_network"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_bus_coordinates():
    # Read the literature-checked ID/name lookup; its source is documented in README.
    with (ROOT / "sources/bus_names.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    bus_names = {int(row["bus_id"]): row["name"] for row in rows}
    require(len(rows) == len(bus_names) == 29 and set(bus_names) == set(range(1, 30)), "Bus mapping must contain IDs 1-29 exactly once")

    # Match coordinates by name, independently of either CSV's row order.
    with (ROOT / "sources/buses_wgs84_backup.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    coords = {row["name"]: row for row in rows}
    require(len(rows) == len(coords) == len(bus_names) and set(coords) == set(bus_names.values()), "Bus names do not match")
    buses = []
    for bus_id, name in sorted(bus_names.items()):
        lon, lat = float(coords[name]["x"]), float(coords[name]["y"])
        require(-9 < lon < 2 and 49 < lat < 61, f"Invalid GB coordinates: {name}")
        buses.append({"bus_id": bus_id, "name": name, "longitude": lon, "latitude": lat})
    return buses


def validate_static(case_path):
    import gridforge as gf
    from pypower.api import ppoption, rundcopf
    from pypower.idx_bus import GS, PD
    from pypower.idx_gen import PG

    # Load the exported file; GridForge checks structure and DC network validity.
    case = gf.load_case(case_path)
    case.dc_model()
    # Solve the original demand and check generation = demand + shunt consumption.
    # using pypower's built-in dcopf
    solved = rundcopf(case.to_pypower(), ppoption(VERBOSE=0, OUT_ALL=0))
    require(solved["success"] and isfinite(solved["f"]), "Static DC-OPF failed")
    balance_error = float(abs(solved["gen"][:, PG].sum() - solved["bus"][:, [PD, GS]].sum()))
    require(balance_error < 1e-5, "DC-OPF power balance error exceeds 1e-5 MW")
    return float(solved["f"]), balance_error


def update_map(case, metadata, case_sha256):
    # Keep the existing page layout, controls and geographic outlines.
    path = ROOT / "figures/uk-reduced-network-map.html"
    html = path.read_text()
    match = re.search(r'(<script type="application/json" id="gb-network-data">)(.*?)(</script>)', html, re.S)
    require(match is not None, "Missing embedded map data in uk-reduced-network-map.html")
    data = json.loads(match[2])

    # Refresh network data from the current case and coordinates.
    # Use case voltages; the coordinate source's v_nom belongs to another variant.
    voltages = case["bus"].set_index("BUS_IDX")["BASEKV"]
    nodes = [{"id": r["bus_id"], "name": r["name"], "lon": r["longitude"], "lat": r["latitude"], "voltage": float(voltages[r["bus_id"]])} for r in metadata]
    endpoints = case["branch"][["F_BUS_IDX", "T_BUS_IDX"]].itertuples(index=False, name=None)
    pairs = Counter(tuple(sorted(pair)) for pair in endpoints)
    data.update({
        "nodes": nodes,
        "edges": [{"a": a, "b": b, "count": count} for (a, b), count in sorted(pairs.items())],
        "sourceCommit": COMMIT,
        "electricalSource": "GBreducednetwork.m",
        "caseSha256": case_sha256,
    })
    payload = json.dumps(data, separators=(",", ":"), ensure_ascii=True).replace("<", "\\u003c")
    return path, html[:match.start(2)] + payload + html[match.end(2):]


def main():
    import gridforge as gf

    # Load and export through GridForge.
    case = gf.load_case(ROOT / "sources/GBreducednetwork.m")
    metadata = read_bus_coordinates()
    require(set(case["bus"]["BUS_IDX"]) == {bus["bus_id"] for bus in metadata}, "Bus IDs do not match the location mapping")
    with TemporaryDirectory() as folder:
        # gridforge to_python function
        case_path = case.to_python(Path(folder) / "case_gb29.py")
        # Keep dataset credits with the standalone file.
        credits = (
            "# GB29 data: Manolis Belivanis, University of Strathclyde.\n"
            "# MATPOWER adaptation: W. A. Bukhsh, October 2012.\n"
            f"# Source: {SOURCE_URL}/GBreducednetwork.m\n\n"
        )
        case_path.write_text(credits + case_path.read_text())
        objective, balance_error = validate_static(case_path)
        case_bytes = case_path.read_bytes()
    map_path, map_html = update_map(case, metadata, hashlib.sha256(case_bytes).hexdigest())

    # Write outputs after validation passes.
    (ROOT / "case_gb29.py").write_bytes(case_bytes)
    map_path.write_text(map_html)
    print(f"Built GB29: {len(case['bus'])} buses, {len(case['branch'])} branches, {len(case['gen'])} generators; DC-OPF objective {objective:.6f}")
    print(f"Power balance error: {balance_error:.3e} MW")
    print(f"Network map: {map_path}")


if __name__ == "__main__":
    main()
