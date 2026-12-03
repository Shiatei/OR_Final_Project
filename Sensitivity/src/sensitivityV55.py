import math
import pandas as pd
from .paramsV55 import (
    effCross, localDailyPay, scenarioLattice,
    buildInstance,
)
from .solverV55 import solveMilp, runScenarioSuite
from .verifierV55 import verifySolution


def buildCustomCrossEff(rateA13=0.50, rateA4=0.75):
    """依據給定的跨工種工率 (A1-A3, A4) 建立客製化 effCross 矩陣。"""
    if not (0.0 <= rateA13 <= 1.0 and 0.0 <= rateA4 <= 1.0):
        raise ValueError(f"Cross-trade efficiency must be in [0, 1]: rateA13={rateA13}, rateA4={rateA4}")
    customMat = {g: dict(vals) for g, vals in effCross.items()}
    customMat["K2"].update({
        "A1": float(rateA13),
        "A2": float(rateA13),
        "A3": float(rateA13),
        "A4": float(rateA4),
    })
    customMat["K3"].update({
        "A1": float(rateA13),
        "A2": float(rateA13),
        "A3": float(rateA13),
    })
    return customMat


def extractSensitivityRows(resultsDict, expType, paramLabel, paramValue):
    """將單組實驗之 (scenario, model) 結果字典整理為平坦化報表列。"""
    rows = []
    for sc in ["S0", "S1", "S2", "S3"]:
        for modelType in ["A", "B"]:
            s = resultsDict[(sc, modelType)]
            rows.append({
                "expType": expType,
                "paramLabel": paramLabel,
                "paramValue": paramValue,
                "scenario": sc,
                "model": f"Model {modelType}",
                "status": s["status"],
                "l2Status": s["l2Status"],
                "gapPct": round(s["gapPct"], 4),
                "cumHours": s["cumHours"],
                "finishBlock": s["C"],
                "finishDay": s["D"],
                "totalCost": round(s["Z"], 2),
                "baseCost": round(s["zBase"], 2),
                "extCost": round(s["zExt"], 2),
                "otCost": round(s["zOt"], 2),
                "workHoursW": s["W"],
                "shuttleTrips": s["shuttleTrips"],
                "extPersonDays": s["extPersonDays"],
                "otHours": s["otHours"],
                "runtimeSec": round(s["runtime"], 2),
            })
    return rows


def _checkLatticeMonotonicity(resultsDict, tagLabel):
    # 檢查跨情境巢狀格點單調性（S1/S2 優於 S0；S3 優於 S1 與 S2）
    checks = [
        (resultsDict[("S1", "A")]["C"] <= resultsDict[("S0", "A")]["C"], f"{tagLabel} Model A: S1 C > S0 C"),
        (resultsDict[("S2", "A")]["C"] <= resultsDict[("S0", "A")]["C"], f"{tagLabel} Model A: S2 C > S0 C"),
        (resultsDict[("S3", "A")]["C"] <= resultsDict[("S1", "A")]["C"], f"{tagLabel} Model A: S3 C > S1 C"),
        (resultsDict[("S3", "A")]["C"] <= resultsDict[("S2", "A")]["C"], f"{tagLabel} Model A: S3 C > S2 C"),
        (resultsDict[("S1", "B")]["Z"] <= resultsDict[("S0", "B")]["Z"] + 1e-4, f"{tagLabel} Model B: S1 Z > S0 Z"),
        (resultsDict[("S2", "B")]["Z"] <= resultsDict[("S0", "B")]["Z"] + 1e-4, f"{tagLabel} Model B: S2 Z > S0 Z"),
        (resultsDict[("S3", "B")]["Z"] <= resultsDict[("S1", "B")]["Z"] + 1e-4, f"{tagLabel} Model B: S3 Z > S1 Z"),
        (resultsDict[("S3", "B")]["Z"] <= resultsDict[("S2", "B")]["Z"] + 1e-4, f"{tagLabel} Model B: S3 Z > S2 Z"),
    ]
    for cond, msg in checks:
        if not cond:
            raise ValueError(msg)


def runA6Sensitivity(numPanels, horizonDays, a6Grid, isSixPanel=True,
                     tl1=90.0, tl2=90.0, tl3=45.0, baselineRes=None):
    """對 A6 鋼筋籠工時進行單因子敏感度掃描並回傳彙整 DataFrame 與原始解。"""
    allRows = []
    rawMap = {}
    scaleLabel = "6P" if isSixPanel else "2P"

    for a6Hours in a6Grid:
        pctDiff = (float(a6Hours) - 70.0) / 70.0 * 100.0
        sign = "+" if pctDiff > 0 else ""
        pLabel = f"{float(a6Hours):.0f}h ({sign}{pctDiff:.0f}%)" if abs(pctDiff) > 1e-6 else "70h (Base)"
        print(f"\n>>> [{scaleLabel} A6 Sensitivity] A6 = {pLabel}")

        if abs(float(a6Hours) - 70.0) < 1e-9 and baselineRes is not None:
            res = baselineRes
            print("  Reusing verified 70h baseline results.")
        else:
            inst = buildInstance(
                numPanels=numPanels,
                horizonDays=horizonDays,
                demandOverride={"A6": float(a6Hours)},
            )
            res = runScenarioSuite(
                inst,
                isSixPanel=isSixPanel,
                tl1=tl1,
                tl2=tl2,
                tl3=tl3,
                checkBenchmarks=False,
            )
        rawMap[float(a6Hours)] = res
        allRows.extend(extractSensitivityRows(res, "A6_Demand", pLabel, float(a6Hours)))

    return pd.DataFrame(allRows), rawMap


def runCrossEffSensitivity(numPanels, horizonDays, ratePairs, isSixPanel=True,
                           tl1=90.0, tl2=90.0, tl3=45.0, baselineRes=None):
    """對跨工種支援工率 (rateA13, rateA4) 進行敏感度掃描，複用不變之 S0/S2 基準解。"""
    allRows = []
    rawMap = {}
    scaleLabel = "6P" if isSixPanel else "2P"
    inst = buildInstance(numPanels=numPanels, horizonDays=horizonDays)
    maxDaysB = 30 if isSixPanel else inst["horizonDays"]

    # 若未提供基準解，先求解基準組作為 S0/S2 複用依據（S0/S2 與 effCross 無關）
    if baselineRes is None:
        print(f"\n>>> [{scaleLabel} Cross-Eff Sensitivity] Computing baseline S0-S3 (0.50 / 0.75)")
        baseResults = runScenarioSuite(
            inst,
            isSixPanel=isSixPanel,
            tl1=tl1,
            tl2=tl2,
            tl3=tl3,
            checkBenchmarks=False,
        )
    else:
        baseResults = baselineRes

    for rateA13, rateA4 in ratePairs:
        pairKey = (round(float(rateA13), 4), round(float(rateA4), 4))
        isBase = abs(pairKey[0] - 0.50) < 1e-9 and abs(pairKey[1] - 0.75) < 1e-9
        pLabel = f"({pairKey[0]:.2f}, {pairKey[1]:.2f})" + (" Base" if isBase else "")
        print(f"\n>>> [{scaleLabel} Cross-Eff Sensitivity] (A1-A3, A4) = {pLabel}")

        if isBase:
            res = baseResults
            print("  Reusing verified (0.50, 0.75) baseline results.")
        else:
            customCross = buildCustomCrossEff(pairKey[0], pairKey[1])
            res = {
                ("S0", "A"): baseResults[("S0", "A")],
                ("S0", "B"): baseResults[("S0", "B")],
                ("S2", "A"): baseResults[("S2", "A")],
                ("S2", "B"): baseResults[("S2", "B")],
            }
            for sc in ["S1", "S3"]:
                upA = [res[(pSc, "A")] for pSc in scenarioLattice[sc]]
                capA = min((s["C"] for s in upA), default=inst["horizonBlocks"])
                solA = solveMilp(
                    inst, sc, "A", tCapOverride=capA, mipStarts=upA,
                    tl1=tl1, tl2=tl2, tl3=tl3,
                    effCrossOverride=customCross,
                )
                errsA, metaA = verifySolution(inst, sc, "A", solA, effCrossOverride=customCross)
                if errsA:
                    raise ValueError(f"{scaleLabel} {sc} Model A verification failed: {errsA}")
                solA.update(metaA)
                res[(sc, "A")] = solA

                upB = [res[(pSc, "B")] for pSc in scenarioLattice[sc]] + [solA]
                dUbB = min(maxDaysB, int(solA["Z"] // localDailyPay))
                solB = solveMilp(
                    inst, sc, "B", tCapOverride=6 * dUbB,
                    cLbOverride=int(math.ceil(solA["bound"] - 1e-6)),
                    mipStarts=upB, tl1=tl1, tl2=tl2, tl3=tl3,
                    effCrossOverride=customCross,
                )
                errsB, metaB = verifySolution(inst, sc, "B", solB, effCrossOverride=customCross)
                if errsB:
                    raise ValueError(f"{scaleLabel} {sc} Model B verification failed: {errsB}")
                solB.update(metaB)
                res[(sc, "B")] = solB

                print(f"  {sc} Model A: {solA['status']:13s} | C={solA['C']:3d} (D{solA['D']:2d} B{((solA['C']-1)%6)+1}, {solA['cumHours']:3d}h) | "
                      f"L2={solA['l2Status']:9s} | Z=NT${solA['Z']:10,.2f} | W={solA['W']:4d} | {solA['runtime']:.1f}s | Verifier: 0 errors")
                print(f"  {sc} Model B: {solB['status']:13s} | C={solB['C']:3d} (D{solB['D']:2d} B{((solB['C']-1)%6)+1}, {solB['cumHours']:3d}h) | "
                      f"Gap={solB['gapPct']:5.2f}% | Z=NT${solB['Z']:10,.2f} | W={solB['W']:4d} | {solB['runtime']:.1f}s | Verifier: 0 errors")

            _checkLatticeMonotonicity(res, f"{scaleLabel} cross={pLabel}")

        rawMap[pairKey] = res
        allRows.extend(extractSensitivityRows(res, "Cross_Efficiency", pLabel, f"{pairKey[0]:.2f}/{pairKey[1]:.2f}"))

    return pd.DataFrame(allRows), rawMap
