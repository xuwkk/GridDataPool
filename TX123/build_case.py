"""Build the TX123 DC study case from the public network tables."""

from pathlib import Path
from tempfile import TemporaryDirectory

import gridforge as gf
import numpy as np
import pandas as pd
from pypower import idx_brch as br, idx_bus as bu, idx_cost as co, idx_gen as ge
from pypower.api import ppoption, rundcopf

ROOT = Path(__file__).resolve().parent
BASE_MVA = 100.0
SOURCE = "https://doi.org/10.6084/m9.figshare.22144616.v6"


def read_case():
    # Read source tables in source-ID order.
    buses = pd.read_csv(ROOT / "sources/Bus_data.csv").sort_values("Bus Number")
    lines = pd.read_csv(ROOT / "sources/Line_data.csv").sort_values("line_num")
    units = pd.read_excel(ROOT / "sources/Generator_data.xlsx", sheet_name="Gen data")
    # Wind and solar will enter through net-load time series, not dispatchable units.
    units = units.loc[~units["Fuel type"].isin(["Wind", "Solar"])].sort_values("Gen Number")

    # Buses: no load snapshot is supplied; demand stays zero until data are attached.
    # bu. is the column index
    # bu.PQ = 1, bu.PV = 2, bu.REF = 3
    bus = np.zeros((len(buses), bu.VMIN + 1))
    bus[:, bu.BUS_I] = buses["Bus Number"]
    bus[:, bu.BASE_KV] = buses["Nominal Voltage (KV)"]
    bus[:, [bu.BUS_TYPE, bu.BUS_AREA, bu.ZONE, bu.VM]] = 1
    bus[:, [bu.VMAX, bu.VMIN]] = [1.06, 0.94]
    bus[np.isin(bus[:, bu.BUS_I], units["Bus Number"]), bu.BUS_TYPE] = bu.PV       # generator bus
    bus[bus[:, bu.BUS_I] == units.iloc[0]["Bus Number"], bu.BUS_TYPE] = bu.REF     # slack bus 

    # Branches: preserve parallel lines and source per-unit R/X/B on a 100 MVA base.
    branch = np.zeros((len(lines), br.ANGMAX + 1))
    for column, source in {
        br.F_BUS: "From Bus Number", br.T_BUS: "To Bus Number",
        br.BR_R: "R, pu", br.BR_X: "X, pu", br.BR_B: "B, pu",
        br.RATE_A: "Capacity (MW)",
    }.items():
        branch[:, column] = lines[source]
    # Source MW ratings are used for DC flow limits; TAP=0 means a unity ratio.
    branch[:, br.BR_STATUS] = 1
    branch[:, [br.ANGMIN, br.ANGMAX]] = [-360, 360]

    # Generators: retain source limits and ramp rates without rescaling.
    # excluding wind and solar generator
    gen = np.zeros((len(units), ge.APF + 1))
    for column, source in {
        ge.GEN_BUS: "Bus Number", ge.PMAX: "Pmax (MW)", ge.PMIN: "Pmin (MW)",
        ge.QMAX: "Qmax (MVar)", ge.QMIN: "Qmin (MVar)",
        ge.RAMP_AGC: "Ramping Rate(MW/min)",
    }.items():
        gen[:, column] = units[source]
    gen[:, [ge.VG, ge.GEN_STATUS]] = 1
    gen[:, ge.MBASE] = BASE_MVA
    gen[:, ge.RAMP_10] = 10 * gen[:, ge.RAMP_AGC]
    gen[:, ge.RAMP_30] = 30 * gen[:, ge.RAMP_AGC] # not that the ramp limits need to be aligned with the dispatch horizon

    # Costs: C1 * P + C0; the author treats C0 as a fixed hourly no-load cost.
    # quadratic term is 0
    gencost = np.zeros((len(units), co.COST + 3))
    gencost[:, co.MODEL] = co.POLYNOMIAL
    gencost[:, co.NCOST] = 3
    gencost[:, co.STARTUP] = units["Csu($)"]
    gencost[:, co.COST + 1] = units["C1($/MWh)"]
    gencost[:, co.COST + 2] = units["C0($/MWh)"]
    return gf.load_case({
        "version": "2", "baseMVA": BASE_MVA,
        "bus": bus, "branch": branch, "gen": gen, "gencost": gencost,
    })


def validate_static(case):
    # GridForge checks references, connectivity and the DC matrix solve.
    dc = case.dc_model()
    ppc = case.to_pypower()
    gen, branch = ppc["gen"], ppc["branch"]
    if not all(np.isfinite(ppc[key]).all() for key in ("bus", "branch", "gen", "gencost")):
        raise ValueError("Case contains non-finite parameters")
    if (np.any(gen[:, ge.PMIN] > gen[:, ge.PMAX])
            or np.any(gen[:, ge.QMIN] > gen[:, ge.QMAX])
            or np.any(gen[:, ge.RAMP_AGC] < 0)
            or np.any(branch[:, br.RATE_A] <= 0)):
        raise ValueError("Invalid generator limits, ramp rates or branch ratings")

    # Use a separate synthetic snapshot for the test; it is never exported.
    ppc["bus"][:, bu.PD] = 0.5 * gen[:, ge.PMAX].sum() / len(ppc["bus"])
    solved = rundcopf(ppc, ppoption(OPF_ALG_DC=200, VERBOSE=0, OUT_ALL=0))
    if not solved["success"] or not np.isfinite(solved["f"]):
        raise ValueError("Synthetic static DC-OPF failed")

    # Check power balance, limits and agreement with GridForge's PTDF flows.
    power = solved["gen"][:, ge.PG]
    flows = solved["branch"][:, br.PF]
    injection = -solved["bus"][:, bu.PD].copy()
    positions = pd.Index(dc.bus_ids).get_indexer(solved["gen"][:, ge.GEN_BUS])
    np.add.at(injection, positions, power)
    error = max(abs(injection.sum()), np.max(np.abs(dc.ptdf @ injection - flows)))
    violation = max(np.max(gen[:, ge.PMIN] - power), np.max(power - gen[:, ge.PMAX]),
                    np.max(np.abs(flows) - branch[:, br.RATE_A]))
    if error > 1e-5 or violation > 1e-5:
        raise ValueError("DC-OPF balance, flow or limit check failed")
    return error


def main():
    case = read_case()
    with TemporaryDirectory() as folder:
        # Export and reload through GridForge before publishing the final file.
        path = case.to_python(Path(folder) / "case_tx123.py")
        path.write_text(
            "# TX-123BT: Jin Lu et al., CC BY 4.0.\n"
            f"# Source: {SOURCE}\n"
            "# DC study template: demand and dispatch are zero placeholders.\n"
            "# Set bus PD from net-load data before solving; see README.md.\n\n"
            + path.read_text()
        )
        error = validate_static(gf.load_case(path))
        output = ROOT / "case_tx123.py"
        output.write_bytes(path.read_bytes())
    print(f"Built TX123: {len(case['bus'])} buses, {len(case['branch'])} branches, "
          f"{len(case['gen'])} conventional generators")
    print(f"Synthetic DC-OPF passed; maximum balance/PTDF error: {error:.3e} MW")
    print(f"Case: {output}")


if __name__ == "__main__":
    main()
