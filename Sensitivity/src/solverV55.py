import math
import time
import gurobipy as gp
from gurobipy import GRB
from .paramsV55 import (
    trades, localCap, extCap, otRate1Cents, otRate2Cents,
    extPayCents, localDailyPayCents, localDailyPay,
    scenarioConfig, scenarioLattice, kSeat, vbMap, expectedV55Hours,
    buildBlockCalendar, getEff,
)
from .verifierV55 import verifySolution


def computeWindowBounds(inst, scenarioKey, tCap, effOrigOverride=None, effCrossOverride=None):
    # 前推與後推計算各工項緊縮可行時窗 [es[j], lf[j]]
    panels = inst["panels"]
    pkgs = inst["pkgs"]
    dCap = (tCap - 1) // 6 + 1
    dOf, bOf, ell, alpha, beta, _ = buildBlockCalendar(dCap)
    extOn = scenarioConfig[scenarioKey]["ext"]

    def maxOut(j, t):
        pt = inst["pkgType"][j]
        if pt == "A5":
            return float(ell[t])
        effJ = getEff(scenarioKey, pt, effOrigOverride, effCrossOverride)
        out = sum(localCap[g] * ell[t] * effJ[g] for g in trades)
        if extOn and vbMap[bOf[t]] > 0:
            pool = [effJ[g] for g in ["K1", "K2", "K3"] if effJ[g] > 0 for _ in range(extCap[g])]
            pool.sort(reverse=True)
            out += sum(pool[:kSeat]) * vbMap[bOf[t]]
        return out

    def minFinish(j, esVal):
        acc = 0.0
        for t in range(esVal, tCap + 1):
            acc += maxOut(j, t)
            if acc >= inst["Q"][j] - 1e-9:
                return t
        return tCap

    def maxStart(j, lfVal):
        acc = 0.0
        for t in range(lfVal, 0, -1):
            acc += maxOut(j, t)
            if acc >= inst["Q"][j] - 1e-9:
                return t
        return 1

    # 前推計算最早開工 es[j] 與最早完工 ef[j]
    es, ef, rLb = {j: 1 for j in pkgs}, {}, {}
    ef["A1"] = minFinish("A1", 1)
    es["A2"] = ef["A1"] + 1
    ef["A2"] = minFinish("A2", es["A2"])
    ef["DOC01"] = minFinish("DOC01", 1)

    for idx, p in enumerate(panels):
        es[f"{p}-A4"] = ef["A2"] + 1
        ef[f"{p}-A4"] = minFinish(f"{p}-A4", es[f"{p}-A4"])
        es[f"{p}-A3"] = ef[f"{p}-A4"] + 1
        ef[f"{p}-A3"] = minFinish(f"{p}-A3", es[f"{p}-A3"])
        esA5 = ef[f"{p}-A3"] + 1
        esA6 = ef[f"{p}-A3"] + 1
        if idx >= 1:
            pp = panels[idx - 1]
            esA5 = max(esA5, min(t for t in range(1, tCap + 1) if alpha[t] >= rLb[pp] + 12))
            esA6 = max(esA6, min(t for t in range(1, tCap + 1) if alpha[t] >= rLb[pp] + 6))
        if idx >= 2:
            pp2 = panels[idx - 2]
            es[f"{p}-A3"] = max(es[f"{p}-A3"], min(t for t in range(1, tCap + 1) if alpha[t] >= rLb[pp2] + 12))
            esA5 = max(esA5, ef[f"{p}-A3"] + 1)
            esA6 = max(esA6, ef[f"{p}-A3"] + 1)
        es[f"{p}-A5"] = esA5
        ef[f"{p}-A5"] = minFinish(f"{p}-A5", esA5)
        es[f"{p}-A6"] = esA6
        ef[f"{p}-A6"] = minFinish(f"{p}-A6", esA6)
        rLb[p] = max(beta[ef[f"{p}-A5"]], beta[ef[f"{p}-A6"]])
        tDoc2 = min(t for t in range(1, tCap + 1) if alpha[t] >= rLb[p] + 12)
        es[f"{p}-DOC02"] = tDoc2
        ef[f"{p}-DOC02"] = minFinish(f"{p}-DOC02", tDoc2)

    es["DOC03"] = min(t for t in range(1, tCap + 1) if alpha[t] >= rLb[panels[-1]] + 12)
    ef["DOC03"] = minFinish("DOC03", es["DOC03"])

    # 後推計算最晚完工 lf[j] 與最晚開工 ls[j]
    lf, ls, rUb = {j: tCap for j in pkgs}, {}, {}
    ls["DOC03"] = maxStart("DOC03", lf["DOC03"])
    ls["DOC01"] = maxStart("DOC01", lf["DOC01"])

    for idx in range(len(panels) - 1, -1, -1):
        p = panels[idx]
        ls[f"{p}-DOC02"] = maxStart(f"{p}-DOC02", lf[f"{p}-DOC02"])
        rU = min(alpha[ls[f"{p}-DOC02"]] - 12, alpha[ls["DOC03"]] - 12)
        if idx < len(panels) - 1:
            np = panels[idx + 1]
            rU = min(rU, alpha[ls[f"{np}-A5"]] - 12, alpha[ls[f"{np}-A6"]] - 6)
        rUb[p] = rU
        lfA56 = max(t for t in range(1, tCap + 1) if beta[t] <= rU)
        lf[f"{p}-A5"], lf[f"{p}-A6"] = lfA56, lfA56
        ls[f"{p}-A5"] = maxStart(f"{p}-A5", lfA56)
        ls[f"{p}-A6"] = maxStart(f"{p}-A6", lfA56)
        lf[f"{p}-A3"] = min(ls[f"{p}-A5"] - 1, ls[f"{p}-A6"] - 1)
        ls[f"{p}-A3"] = maxStart(f"{p}-A3", lf[f"{p}-A3"])
        lf[f"{p}-A4"] = ls[f"{p}-A3"] - 1
        ls[f"{p}-A4"] = maxStart(f"{p}-A4", lf[f"{p}-A4"])

    lf["A2"] = min(ls[f"{p}-A4"] - 1 for p in panels)
    ls["A2"] = maxStart("A2", lf["A2"])
    lf["A1"] = ls["A2"] - 1
    ls["A1"] = maxStart("A1", lf["A1"])

    return es, ef, ls, lf, rLb, rUb


def solveMilp(inst, scenarioKey, modelType, tCapOverride=None, cLbOverride=1,
              mipStarts=(), tl1=90.0, tl2=90.0, tl3=45.0,
              effOrigOverride=None, effCrossOverride=None):
    # 建立並求解MILP（Model A: lexmin(C, Z, W)；Model B: lexmin(Z, C, W)）

    t0 = time.time()
    panels = inst["panels"]
    pkgs = inst["pkgs"]
    extOn = scenarioConfig[scenarioKey]["ext"]

    tSpec = 180 if (modelType == "B" and inst["numPanels"] == 6) else inst["horizonBlocks"]
    tCap = min(tSpec, tCapOverride) if tCapOverride else tSpec
    dCap = (tCap - 1) // 6 + 1
    dOf, bOf, ell, alpha, beta, kSet = buildBlockCalendar(dCap)

    es, ef, ls, lf, rLb, rUb = computeWindowBounds(inst, scenarioKey, tCap, effOrigOverride, effCrossOverride)
    for j in pkgs:
        if es[j] > lf[j]:
            raise ValueError(f"Empty pruned window for {j}: es={es[j]} > lf={lf[j]}")

    m = gp.Model(f"v55_{inst['numPanels']}P_{scenarioKey}_{modelType}")
    m.Params.OutputFlag = 0
    m.Params.Threads = 8
    m.Params.MIPFocus = 1
    m.Params.MIPGap = 0.0
    m.Params.MIPGapAbs = 0.0

    # 1. variables
    hVar = {}
    for j in pkgs:
        pt = inst["pkgType"][j]
        effJ = getEff(scenarioKey, pt, effOrigOverride, effCrossOverride)
        for g in trades:
            if effJ[g] <= 0:
                continue
            for t in range(es[j], lf[j] + 1):
                ubL = ell[t] if pt == "A5" else localCap[g] * ell[t]
                hVar[("L", g, j, t)] = m.addVar(vtype=GRB.INTEGER, lb=0, ub=ubL)
                if extOn and extCap[g] > 0 and vbMap[bOf[t]] > 0:
                    ubX = vbMap[bOf[t]] if pt == "A5" else extCap[g] * vbMap[bOf[t]]
                    hVar[("X", g, j, t)] = m.addVar(vtype=GRB.INTEGER, lb=0, ub=ubX)

    uVar = {d: m.addVar(vtype=GRB.BINARY, ub=1 if extOn else 0) for d in range(1, dCap + 1)}
    yVar = {(g, d): m.addVar(vtype=GRB.INTEGER, lb=0, ub=extCap[g] if extOn else 0)
            for g in ["K1", "K2", "K3"] for d in range(1, dCap + 1)}

    sVar = {(j, t): m.addVar(vtype=GRB.BINARY) for j in pkgs for t in range(es[j], lf[j] + 1)}
    eVar = {(j, t): m.addVar(vtype=GRB.BINARY) for j in pkgs for t in range(es[j], lf[j] + 1)}
    actVar = {(j, t): m.addVar(vtype=GRB.CONTINUOUS, lb=0, ub=1) for j in pkgs for t in range(es[j], lf[j] + 1)}

    rVar = {p: m.addVar(vtype=GRB.CONTINUOUS, lb=rLb[p], ub=rUb[p]) for p in panels}
    f5Var = {p: m.addVar(vtype=GRB.CONTINUOUS, lb=0, ub=12 * dCap) for p in panels}
    f6Var = {p: m.addVar(vtype=GRB.CONTINUOUS, lb=0, ub=12 * dCap) for p in panels}

    # 加班：變數 ot2（超過 2*N 加班人時）
    ot2 = {}
    otCostTerms = []
    for d in range(1, dCap + 1):
        otTs = [6 * (d - 1) + b for b in (3, 4, 5, 6)]
        for g in trades:
            for o in ("L", "X"):
                if o == "X" and (not extOn or extCap[g] <= 0):
                    continue
                nAvail = localCap[g] if o == "L" else yVar[(g, d)]
                totOt = gp.quicksum(hVar[(o, g, j, t)] for j in pkgs for t in otTs if (o, g, j, t) in hVar)
                ot2Var = m.addVar(vtype=GRB.CONTINUOUS, lb=0, ub=2 * (localCap[g] if o == "L" else extCap[g]))
                m.addConstr(ot2Var >= totOt - 2 * nAvail)
                ot2[(o, g, d)] = ot2Var
                otCostTerms.append(otRate1Cents[g] * totOt + (otRate2Cents[g] - otRate1Cents[g]) * ot2Var)

    cLo = max(max(ef.values()), cLbOverride)
    cVar = m.addVar(vtype=GRB.INTEGER, lb=cLo, ub=tCap)
    dVar = m.addVar(vtype=GRB.INTEGER, lb=(cLo - 1) // 6 + 1, ub=dCap)

    # 2. constraints
    for j in pkgs:
        effJ = getEff(scenarioKey, inst["pkgType"][j], effOrigOverride, effCrossOverride)
        m.addConstr(gp.quicksum(effJ[g] * hVar[(o, g, j, t)]
                                for o in ("L", "X") for g in trades for t in range(es[j], lf[j] + 1)
                                if (o, g, j, t) in hVar) >= inst["Q"][j])

    for t in range(1, tCap + 1):
        d, b = dOf[t], bOf[t]
        for g in trades:
            rhsL = localCap[g] * ell[t] - (uVar[d] if (g == "E" and b == 2) else 0)
            lTerms = [hVar[("L", g, j, t)] for j in pkgs if ("L", g, j, t) in hVar]
            if lTerms:
                m.addConstr(gp.quicksum(lTerms) <= rhsL)
            if extOn and extCap[g] > 0 and vbMap[b] > 0:
                xTerms = [hVar[("X", g, j, t)] for j in pkgs if ("X", g, j, t) in hVar]
                if xTerms:
                    m.addConstr(gp.quicksum(xTerms) <= vbMap[b] * yVar[(g, d)])

    for d in range(1, dCap + 1):
        ySum = gp.quicksum(yVar[(g, d)] for g in ["K1", "K2", "K3"])
        m.addConstr(ySum >= uVar[d])
        m.addConstr(ySum <= kSeat * uVar[d])

    sBlkExpr, fBlkExpr, sHrExpr, fHrExpr = {}, {}, {}, {}
    for j in pkgs:
        pt = inst["pkgType"][j]
        effJ = getEff(scenarioKey, pt, effOrigOverride, effCrossOverride)
        esJ, lfJ = es[j], lf[j]
        m.addConstr(gp.quicksum(sVar[(j, t)] for t in range(esJ, lfJ + 1)) == 1)
        m.addConstr(gp.quicksum(eVar[(j, t)] for t in range(esJ, lfJ + 1)) == 1)
        sBlkExpr[j] = gp.quicksum(t * sVar[(j, t)] for t in range(esJ, lfJ + 1))
        fBlkExpr[j] = gp.quicksum(t * eVar[(j, t)] for t in range(esJ, lfJ + 1))
        sHrExpr[j] = gp.quicksum(alpha[t] * sVar[(j, t)] for t in range(esJ, lfJ + 1))
        fHrExpr[j] = gp.quicksum(beta[t] * eVar[(j, t)] for t in range(esJ, lfJ + 1))
        m.addConstr(sBlkExpr[j] <= fBlkExpr[j])

        prevAct, prevEnd = 0, 0
        for t in range(esJ, lfJ + 1):
            m.addConstr(actVar[(j, t)] == prevAct + sVar[(j, t)] - prevEnd)
            prevAct = actVar[(j, t)]
            prevEnd = eVar[(j, t)]
            hJt = gp.quicksum(hVar[(o, g, j, t)] for o in ("L", "X") for g in trades if (o, g, j, t) in hVar)
            uJt = ell[t] if pt == "A5" else sum(
                (localCap[g] * ell[t] + (extCap[g] * vbMap[bOf[t]] if extOn else 0))
                for g in trades if effJ[g] > 0
            )
            m.addConstr(hJt <= uJt * actVar[(j, t)])
            m.addConstr(hJt >= sVar[(j, t)])
            m.addConstr(hJt >= eVar[(j, t)])
            if pt in ("A4", "A3", "A5"):
                m.addConstr(hJt >= actVar[(j, t)])

    m.addConstr(sBlkExpr["A2"] >= fBlkExpr["A1"] + 1)
    for idx, p in enumerate(panels):
        m.addConstr(sBlkExpr[f"{p}-A4"] >= fBlkExpr["A2"] + 1)
        m.addConstr(sBlkExpr[f"{p}-A3"] == fBlkExpr[f"{p}-A4"] + 1)
        m.addConstr(sBlkExpr[f"{p}-A5"] == fBlkExpr[f"{p}-A3"] + 1)
        m.addConstr(sBlkExpr[f"{p}-A6"] >= fBlkExpr[f"{p}-A3"] + 1)
        if idx < len(panels) - 1:
            np = panels[idx + 1]
            m.addConstr(sBlkExpr[f"{p}-A4"] <= sBlkExpr[f"{np}-A4"])
            m.addConstr(sBlkExpr[f"{p}-A3"] <= sBlkExpr[f"{np}-A3"])

    for idx, p in enumerate(panels):
        m.addConstr(f5Var[p] == fHrExpr[f"{p}-A5"])
        m.addConstr(f6Var[p] == fHrExpr[f"{p}-A6"])
        m.addGenConstrMax(rVar[p], [f5Var[p], f6Var[p]])
        if idx >= 1:
            pp = panels[idx - 1]
            m.addConstr(sHrExpr[f"{p}-A6"] >= rVar[pp] + 6)
            m.addConstr(sHrExpr[f"{p}-A5"] >= rVar[pp] + 12)
            m.addConstr(rVar[pp] + 12 <= rVar[p])
        if idx >= 2:
            pp2 = panels[idx - 2]
            m.addConstr(sHrExpr[f"{p}-A3"] >= rVar[pp2] + 12)
        m.addConstr(sHrExpr[f"{p}-DOC02"] >= rVar[p] + 12)
        m.addConstr(sHrExpr["DOC03"] >= rVar[p] + 12)

    for j in pkgs:
        m.addConstr(cVar >= fBlkExpr[j])
    m.addConstr(cVar <= 6 * dVar)
    m.addConstr(6 * dVar <= cVar + 5)

    zCentsExpr = (
        localDailyPayCents * dVar
        + gp.quicksum(extPayCents[g] * yVar[(g, d)] for d in range(1, dCap + 1) for g in ["K1", "K2", "K3"])
        + gp.quicksum(otCostTerms)
    )
    wExpr = gp.quicksum(hVar.values())

    # 3. 載入上游情境之可行解作為 MIPStart
    validStarts = [st for st in mipStarts if st is not None and st["C"] <= tCap and st["C"] >= cLo]
    if validStarts:
        m.NumStart = len(validStarts)
        for sIdx, st in enumerate(validStarts):
            m.Params.StartNumber = sIdx
            cVar.Start = st["C"]
            dVar.Start = st["D"]
            for d in range(1, dCap + 1):
                uVar[d].Start = st["uShuttle"].get(d, 0)
                for g in ["K1", "K2", "K3"]:
                    yVar[(g, d)].Start = st["yExt"].get((g, d), 0)
            for j in pkgs:
                sVal, fVal = st["S"][j], st["F"][j]
                if es[j] <= sVal <= lf[j] and es[j] <= fVal <= lf[j]:
                    for t in range(es[j], lf[j] + 1):
                        sVar[(j, t)].Start = 1 if t == sVal else 0
                        eVar[(j, t)].Start = 1 if t == fVal else 0
            for (o, g, j, t), var in hVar.items():
                var.Start = st["hWork"].get((o, g, j, t), 0)

    def extract(stPrimary, gapPrimary, bdPrimary):
        cSol = int(round(cVar.X))
        dSol = int(round(dVar.X))
        zSolCents = int(round(zCentsExpr.getValue()))
        wSol = int(round(wExpr.getValue()))
        sSol = {j: int(round(sBlkExpr[j].getValue())) for j in pkgs}
        fSol = {j: int(round(fBlkExpr[j].getValue())) for j in pkgs}
        rSol = {p: int(round(rVar[p].X)) for p in panels}
        hSol = {key: int(round(var.X)) for key, var in hVar.items() if var.X > 0.5}
        uSol = {d: int(round(uVar[d].X)) for d in range(1, dSol + 1) if uVar[d].X > 0.5}
        ySol = {key: int(round(var.X)) for key, var in yVar.items() if key[1] <= dSol and var.X > 0.5}
        return {
            "C": cSol, "D": dSol, "Z": zSolCents / 100.0, "W": wSol,
            "cumHours": beta[cSol],
            "S": sSol, "F": fSol, "R": rSol,
            "hWork": hSol, "uShuttle": uSol, "yExt": ySol,
            "status": "OPTIMAL" if stPrimary == GRB.OPTIMAL else f"TIME_LIMIT({stPrimary})",
            "statusCode": stPrimary,
            "gapPct": gapPrimary * 100.0,
            "bound": bdPrimary,
            "nVars": m.NumVars, "nConstrs": m.NumConstrs,
        }

    # 4. 依 Model Type 進行三階段求解
    if modelType == "A":
        m.Params.TimeLimit = tl1
        m.setObjective(cVar, GRB.MINIMIZE)
        m.optimize()
        if m.SolCount < 1:
            raise RuntimeError(f"No feasible solution found for {scenarioKey} Model A Level-1")
        cBest = int(round(cVar.X))
        st1, gap1, bd1 = m.Status, m.MIPGap, m.ObjBound

        m.addConstr(cVar <= cBest)
        m.Params.TimeLimit = tl2
        m.setObjective(zCentsExpr, GRB.MINIMIZE)
        m.optimize()
        if m.SolCount < 1:
            raise RuntimeError(f"No feasible solution found for {scenarioKey} Model A Level-2")
        zBest = int(round(zCentsExpr.getValue()))
        st2, gap2 = m.Status, m.MIPGap

        m.addConstr(zCentsExpr <= zBest + 0.5)
        m.Params.TimeLimit = tl3
        m.setObjective(wExpr, GRB.MINIMIZE)
        m.optimize()
        st3, gap3 = m.Status, m.MIPGap
        sol = extract(st1, gap1, bd1)
        sol["l2Status"] = "OPTIMAL" if st2 == GRB.OPTIMAL else f"TIME_LIMIT({st2})"
        sol["l2GapPct"] = gap2 * 100.0
        sol["l3Status"] = "OPTIMAL" if st3 == GRB.OPTIMAL else f"TIME_LIMIT({st3})"
        sol["l3GapPct"] = gap3 * 100.0
    else:
        m.Params.TimeLimit = tl1
        m.setObjective(zCentsExpr, GRB.MINIMIZE)
        m.optimize()
        if m.SolCount < 1:
            raise RuntimeError(f"No feasible solution found for {scenarioKey} Model B Level-1")
        zBest = int(round(zCentsExpr.getValue()))
        st1, gap1, bd1 = m.Status, m.MIPGap, m.ObjBound / 100.0

        m.addConstr(zCentsExpr <= zBest + 0.5)
        m.Params.TimeLimit = tl2
        m.setObjective(cVar, GRB.MINIMIZE)
        m.optimize()
        if m.SolCount < 1:
            raise RuntimeError(f"No feasible solution found for {scenarioKey} Model B Level-2")
        cBest = int(round(cVar.X))
        st2, gap2 = m.Status, m.MIPGap

        m.addConstr(cVar <= cBest)
        m.Params.TimeLimit = tl3
        m.setObjective(wExpr, GRB.MINIMIZE)
        m.optimize()
        st3, gap3 = m.Status, m.MIPGap
        sol = extract(st1, gap1, bd1)
        sol["l2Status"] = "OPTIMAL" if st2 == GRB.OPTIMAL else f"TIME_LIMIT({st2})"
        sol["l2GapPct"] = gap2 * 100.0
        sol["l3Status"] = "OPTIMAL" if st3 == GRB.OPTIMAL else f"TIME_LIMIT({st3})"
        sol["l3GapPct"] = gap3 * 100.0

    sol["runtime"] = time.time() - t0
    return sol


def runScenarioSuite(inst, isSixPanel=True, tl1=90.0, tl2=90.0, tl3=45.0,
                     checkBenchmarks=True, effOrigOverride=None, effCrossOverride=None):
    # 依巢狀情境格點（S0 -> S1/S2 -> S3）完整執行 Model A 與 Model B 求解、驗證與單調性檢查
    resultsDict = {}
    label = "6P" if isSixPanel else "2P"
    maxDaysB = 30 if isSixPanel else inst["horizonDays"]

    for sc in ["S0", "S1", "S2", "S3"]:
        upA = [resultsDict[(pSc, "A")] for pSc in scenarioLattice[sc]]
        capA = min((s["C"] for s in upA), default=inst["horizonBlocks"])
        solA = solveMilp(
            inst, sc, "A", tCapOverride=capA, mipStarts=upA,
            tl1=tl1, tl2=tl2, tl3=tl3,
            effOrigOverride=effOrigOverride, effCrossOverride=effCrossOverride,
        )
        errsA, metaA = verifySolution(inst, sc, "A", solA, effOrigOverride, effCrossOverride)
        if errsA:
            raise ValueError(f"{label} {sc} Model A verification failed: {errsA}")
        solA.update(metaA)
        resultsDict[(sc, "A")] = solA

        # Model B：以 Model A 成本上限最大天數 floor(Z_A / 38240)，並以 Model A 固定下界
        upB = [resultsDict[(pSc, "B")] for pSc in scenarioLattice[sc]] + [solA]
        dUbB = min(maxDaysB, int(solA["Z"] // localDailyPay))
        solB = solveMilp(
            inst, sc, "B", tCapOverride=6 * dUbB,
            cLbOverride=int(math.ceil(solA["bound"] - 1e-6)),
            mipStarts=upB, tl1=tl1, tl2=tl2, tl3=tl3,
            effOrigOverride=effOrigOverride, effCrossOverride=effCrossOverride,
        )
        errsB, metaB = verifySolution(inst, sc, "B", solB, effOrigOverride, effCrossOverride)
        if errsB:
            raise ValueError(f"{label} {sc} Model B verification failed: {errsB}")
        solB.update(metaB)
        resultsDict[(sc, "B")] = solB

        print(f"  {sc} Model A: {solA['status']:13s} | C={solA['C']:3d} (D{solA['D']:2d} B{((solA['C']-1)%6)+1}, {solA['cumHours']:3d}h) | "
              f"L2={solA['l2Status']:9s} | Z=NT${solA['Z']:10,.2f} | W={solA['W']:4d} | {solA['runtime']:.1f}s | Verifier: 0 errors")
        print(f"  {sc} Model B: {solB['status']:13s} | C={solB['C']:3d} (D{solB['D']:2d} B{((solB['C']-1)%6)+1}, {solB['cumHours']:3d}h) | "
              f"Gap={solB['gapPct']:5.2f}% | Z=NT${solB['Z']:10,.2f} | W={solB['W']:4d} | {solB['runtime']:.1f}s | Verifier: 0 errors")

    if checkBenchmarks and isSixPanel:
        for sc, expH in expectedV55Hours.items():
            if resultsDict[(sc, "A")]["cumHours"] != expH:
                raise ValueError(f"6P {sc} Model A hours {resultsDict[(sc, 'A')]['cumHours']} != v5.5 expected {expH}")

    checks = [
        (resultsDict[("S1", "A")]["C"] <= resultsDict[("S0", "A")]["C"], f"{label} Model A: S1 C > S0 C"),
        (resultsDict[("S2", "A")]["C"] <= resultsDict[("S0", "A")]["C"], f"{label} Model A: S2 C > S0 C"),
        (resultsDict[("S3", "A")]["C"] <= resultsDict[("S1", "A")]["C"], f"{label} Model A: S3 C > S1 C"),
        (resultsDict[("S3", "A")]["C"] <= resultsDict[("S2", "A")]["C"], f"{label} Model A: S3 C > S2 C"),
        (resultsDict[("S1", "B")]["Z"] <= resultsDict[("S0", "B")]["Z"] + 1e-4, f"{label} Model B: S1 Z > S0 Z"),
        (resultsDict[("S2", "B")]["Z"] <= resultsDict[("S0", "B")]["Z"] + 1e-4, f"{label} Model B: S2 Z > S0 Z"),
        (resultsDict[("S3", "B")]["Z"] <= resultsDict[("S1", "B")]["Z"] + 1e-4, f"{label} Model B: S3 Z > S1 Z"),
        (resultsDict[("S3", "B")]["Z"] <= resultsDict[("S2", "B")]["Z"] + 1e-4, f"{label} Model B: S3 Z > S2 Z"),
    ]
    for cond, msg in checks:
        if not cond:
            raise ValueError(msg)

    return resultsDict
