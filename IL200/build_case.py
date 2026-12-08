"""Build the static IL200 wind case and its generator metadata."""

import re
from pathlib import Path
from tempfile import TemporaryDirectory

import gridforge as gf
import numpy as np
import pandas as pd
from pypower import idx_brch as br, idx_bus as bu, idx_gen as ge
from pypower.api import ppoption, rundcopf, runopf, runpf
from scipy.io import loadmat

ROOT = Path(__file__).resolve().parent
SOURCES = ROOT / "sources"
ORIGINAL_CASE = SOURCES / "case_ACTIVSg200.m"


def build_case():
    # CURENT supplies the electrical network. MATPOWER supplies the cost and UC data.
    sheets = pd.read_excel(SOURCES / "3.IL200_dyn_50wt.xlsx", sheet_name=None)
    original = gf.load_case(ORIGINAL_CASE)
    base_mva = original.base_mva

    bus = build_buses(sheets, base_mva)
    branch = build_branches(sheets["Line"], base_mva)
    gen, gencost, metadata = build_generators(sheets, original)
    case = gf.load_case({
        "version": "2", "baseMVA": base_mva,
        "bus": bus, "branch": branch, "gen": gen, "gencost": gencost,
    })
    return case, metadata


def build_buses(sheets, base_mva):
    buses = sheets["Bus"].set_index("idx")
    bus = np.zeros((len(buses), bu.VMIN + 1))
    bus[:, bu.BUS_I] = buses.index
    bus[:, bu.BASE_KV] = buses["Vn"]
    bus[:, bu.BUS_AREA] = buses["area"]
    bus[:, bu.ZONE] = buses["zone"]
    bus[:, bu.VM] = buses["v0"]
    bus[:, bu.VA] = np.degrees(buses["a0"])
    bus[:, [bu.VMIN, bu.VMAX]] = buses[["vmin", "vmax"]]

    # Sum each column separately at each bus, then convert per unit to MW or MVAr.
    load = sheets["PQ"].query("u == 1").groupby("bus")[["p0", "q0"]].sum()
    shunt = sheets["Shunt"].query("u == 1").groupby("bus")[["g", "b"]].sum()
    bus[:, [bu.PD, bu.QD]] = base_mva * load.reindex(buses.index, fill_value=0)
    bus[:, [bu.GS, bu.BS]] = base_mva * shunt.reindex(buses.index, fill_value=0)

    pv_buses = sheets["PV"].query("u == 1")["bus"]
    slack_buses = sheets["Slack"].query("u == 1")["bus"]
    bus[:, bu.BUS_TYPE] = bu.PQ
    bus[buses.index.isin(pv_buses), bu.BUS_TYPE] = bu.PV
    bus[buses.index.isin(slack_buses), bu.BUS_TYPE] = bu.REF
    return bus


def build_branches(lines, base_mva):
    # The Line sheet holds both lines and transformers on the system MVA base.
    if not lines["Sn"].eq(base_mva).all():
        raise ValueError("Branch and system MVA bases differ")
    if (lines[["g", "g1", "g2", "b1", "b2"]].to_numpy() != 0).any():
        raise ValueError("Expected only symmetric branch charging in b")

    branch = np.zeros((len(lines), br.ANGMAX + 1))
    branch[:, [br.F_BUS, br.T_BUS]] = lines[["bus1", "bus2"]]
    branch[:, [br.BR_R, br.BR_X, br.BR_B]] = lines[["r", "x", "b"]]
    branch[:, [br.RATE_A, br.RATE_B, br.RATE_C]] = lines[["rate_a", "rate_b", "rate_c"]]
    branch[:, br.BR_STATUS] = lines["u"]

    # In PYPOWER, ordinary lines use TAP = 0. Transformers keep the workbook tap.
    branch[:, br.TAP] = np.where(lines["trans"], lines["tap"], 0)
    branch[:, br.SHIFT] = np.degrees(lines["phi"])
    branch[:, [br.ANGMIN, br.ANGMAX]] = [-360, 360]
    return branch


def read_commitment_parameters():
    """Return the UC revision's generator parameters indexed by bus ID."""
    revised = gf.load_case(SOURCES / "case_ACTIVSg200r.m")
    hours = loadmat(SOURCES / "gendata_ACTIVSg200r.mat", squeeze_me=True)

    # All three UC inputs use the revised generator order. Attach bus IDs before matching.
    parameters = revised["gen"][["BUS_IDX", "RAMP_AGC", "RAMP_10", "RAMP_30", "RAMP_Q"]].copy()
    parameters[["STARTUP", "SHUTDOWN"]] = revised["gencost"][["STARTUP", "SHUTDOWN"]]
    parameters["min_up_hours"] = pd.array(hours["min_on"], dtype="Int64")
    parameters["min_down_hours"] = pd.array(hours["min_off"], dtype="Int64")
    return parameters.set_index("BUS_IDX")


def build_generators(sheets, original):
    # Stack PV and slack rows. One bus ID identifies one generator in IL200.
    units = pd.concat([sheets["PV"], sheets["Slack"]]).set_index("bus").sort_index()
    bus_ids = units.index
    synchronous_models = sheets["GENROU"].query("u == 1")
    wind_models = sheets["REGCA1"].query("u == 1")
    active_models = pd.concat([synchronous_models, wind_models]).set_index("bus")
    if not bus_ids.is_unique or not active_models["gen"].sort_index().equals(units["idx"]):
        raise ValueError("Dynamic machine references disagree with static generator IDs")
    is_wind = bus_ids.isin(wind_models["bus"])
    synchronous_buses = bus_ids[~is_wind]

    # Electrical parameters come from CURENT. 
    # Wind is also considered as generator, which can be curtailed to zero.
    gen = np.zeros((len(units), ge.APF + 1))
    gen[:, ge.GEN_BUS] = bus_ids
    gen[:, [ge.PG, ge.QG]] = original.base_mva * units[["p0", "q0"]]
    gen[:, [ge.PMIN, ge.PMAX]] = original.base_mva * units[["pmin", "pmax"]]
    gen[:, [ge.QMIN, ge.QMAX]] = original.base_mva * units[["qmin", "qmax"]]
    gen[:, ge.VG] = units["v0"]
    gen[:, ge.MBASE] = units["Sn"]
    gen[:, ge.GEN_STATUS] = units["u"]
    gen[is_wind, ge.PMIN] = 0

    # Keep the original quadratic operating costs. Replace only the commitment costs.
    original_buses = original["gen"]["BUS_IDX"].astype(int)
    costs = original["gencost"].set_index(original_buses).loc[bus_ids].copy()
    commitment = read_commitment_parameters().loc[synchronous_buses]
    costs.loc[synchronous_buses, ["STARTUP", "SHUTDOWN"]] = commitment[["STARTUP", "SHUTDOWN"]]
    costs.loc[is_wind, ["STARTUP", "SHUTDOWN"]] = 0
    coefficients = costs.filter(like="COST_").columns  # c2, c1 and c0 in this case
    costs.loc[is_wind, coefficients] = 0
    gen[~is_wind, ge.RAMP_AGC] = commitment["RAMP_AGC"]
    gen[~is_wind, ge.RAMP_10] = commitment["RAMP_10"]
    gen[~is_wind, ge.RAMP_30] = commitment["RAMP_30"]
    gen[~is_wind, ge.RAMP_Q] = commitment["RAMP_Q"]

    # Fuel labels follow the original generator order in the MATPOWER text file.
    fuel_block = ORIGINAL_CASE.read_text().split("mpc.genfuel = {")[1].split("};")[0]
    fuel = pd.Series(re.findall(r"'([^']+)'", fuel_block), index=original_buses, name="fuel")
    metadata = fuel.loc[bus_ids].to_frame()
    metadata.loc[is_wind, "fuel"] = "wind"
    # Joining the synchronous rows leaves wind commitment times blank.
    metadata = metadata.join(commitment[["min_up_hours", "min_down_hours"]])
    metadata.index.name = "bus_id"
    return gen, costs.to_numpy(), metadata


def validate(path):
    # Exercise the standalone export at the workbook's base load.
    case = gf.load_case(path)
    case.dc_model()
    options = ppoption(VERBOSE=0, OUT_ALL=0, OPF_ALG_DC=200)
    _, converged = runpf(case.to_pypower(), options)
    if not converged:
        raise ValueError("Base AC power flow failed")
    for label, solve in [("DC", rundcopf), ("AC", runopf)]:
        result = solve(case.to_pypower(), options)
        if not result["success"] or not np.isfinite(result["f"]):
            raise ValueError(f"Base {label}-OPF failed")
        # The AC solution must also supply branch losses and voltage-dependent shunts.
        buses, branches = result["bus"], result["branch"]
        losses = (branches[:, br.PF] + branches[:, br.PT]).sum()
        shunt_mw = buses[:, bu.GS]
        if label == "AC":
            shunt_mw = shunt_mw * buses[:, bu.VM] ** 2
        generation_mw = result["gen"][:, ge.PG].sum()
        demand_mw = buses[:, bu.PD].sum()
        mismatch = generation_mw - demand_mw - shunt_mw.sum() - losses
        if abs(mismatch) > 0.01:
            raise ValueError(f"{label}-OPF active power mismatch: {mismatch:.6g} MW")
        print(f"{label}-OPF passed, losses {losses:.3f} MW, balance error {abs(mismatch):.6f} MW")


def main():
    case, metadata = build_case()
    with TemporaryDirectory(dir=ROOT) as folder:
        path = case.to_python(Path(folder) / "case_il200.py")
        credits = ("# IL200: ACTIVSg200 (Birchfield et al., CC BY 4.0), CURENT wind variant,\n"
                   "# and ACTIVSg200r commitment parameters. See IL200/README.md and sources/NOTICES.txt.\n")
        path.write_text(credits + path.read_text())
        validate(path)
        table = Path(folder) / "generator_metadata.csv"
        metadata.to_csv(table)
        table.replace(ROOT / table.name)
        path.replace(ROOT / path.name)
    print(f"Built IL200: {len(case['bus'])} buses, {len(case['branch'])} branches, "
          f"{len(metadata)} generators ({metadata.fuel.eq('wind').sum()} wind).")


if __name__ == "__main__":
    main()
