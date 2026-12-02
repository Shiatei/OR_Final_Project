# 23 位個別員工逐小時拆解

import numpy as np
import pandas as pd
from .paramsV55 import (
    trades, localCap, extCap, otRate1Cents, otRate2Cents,
    extPayCents, localDailyPayCents, kSeat, kPanel,
    buildBlockCalendar, getEff,
)


def disaggregateToWorkers(inst, sol):
    # 彙整人時 hWork 還原為 23 位個別員工逐小時排班表
    # 因跨單元 A5 間隔 >= 12 小時絕不重疊，日間本場 A5 排格首、外援 A5 排格尾即可還原單機抓掘機
    dMax = sol["D"]
    dOf, bOf, ell, alpha, beta, kSet = buildBlockCalendar(dMax)
    workersLocal = {g: [f"L-{g}-{i}" for i in range(localCap[g])] for g in trades}
    workersExt = {g: [f"X-{g}-{i}" for i in range(extCap[g])] for g in trades}
    allWorkers = [w for g in trades for w in workersLocal[g]] + [w for g in trades for w in workersExt[g]]

    xRoster = {}  # (w, j, k) -> 1（個別員工 w 於全案小時 k 執行工項 j）
    drv = {}      # (w, d) -> 1（自有工程師於第 d 日下午第 1 小時駕駛接駁車）
    yWorker = {}  # (w, d) -> 1（外部人員於第 d 日出勤）

    for d in range(1, dMax + 1):
        # 1. 決定當日外部派遣人選與接駁車駕駛人選
        if sol["uShuttle"].get(d, 0) == 1:
            drv[(workersLocal["E"][0], d)] = 1
        for g in ["K1", "K2", "K3"]:
            cntX = sol["yExt"].get((g, d), 0)
            for idx in range(cntX):
                yWorker[(workersExt[g][idx], d)] = 1

        # 2. 先指派日間正常時格（b = 1, 2）：本場 A5 排格首、外援 A5 排格尾（不會重疊）
        for b in (1, 2):
            t = 6 * (d - 1) + b
            hrsT = kSet[t]
            for o in ("L", "X"):
                for g in trades:
                    if o == "L":
                        pool = list(workersLocal[g])
                    else:
                        pool = [w for w in workersExt[g] if yWorker.get((w, d), 0) == 1]
                    if not pool:
                        continue

                    busy = {k: set() for k in hrsT}
                    if o == "L" and g == "E" and b == 2 and sol["uShuttle"].get(d, 0) == 1:
                        busy[hrsT[0]].add(workersLocal["E"][0])  # 接駁駕駛占用下午第 1 小時
                    if o == "X" and b == 1:
                        continue  # 外援上午不在場
                    if o == "X" and b == 2:
                        for w in pool:
                            busy[hrsT[0]].add(w)  # 外援下午第 1 小時搭車通勤

                    # 若為 K3 且有 A5 派工，本場排格首、外援排格尾
                    if g == "K3":
                        a5Tasks = []
                        for p in inst["panels"]:
                            jA5 = f"{p}-A5"
                            cntA5 = sol["hWork"].get((o, "K3", jA5, t), 0)
                            if cntA5 > 0:
                                a5Tasks.extend([jA5] * cntA5)
                        if a5Tasks:
                            targetHrs = hrsT[:len(a5Tasks)] if o == "L" else hrsT[len(hrsT) - len(a5Tasks):]
                            for jA5, k in zip(a5Tasks, targetHrs):
                                cand = next((w for w in pool if w not in busy[k]), None)
                                if cand is None:
                                    raise RuntimeError(f"Disaggregation A5 shortage at d={d} k={k} o={o}")
                                xRoster[(cand, jA5, k)] = 1
                                busy[k].add(cand)

                    # 指派其餘非 A5 工項之人時（填滿每位可用員工在該格剩餘小時）
                    availSlots = [(w, k) for w in pool for k in hrsT if w not in busy[k]]
                    slotIdx = 0
                    for j in inst["pkgs"]:
                        if inst["pkgType"][j] == "A5" and g == "K3":
                            continue
                        hrsNeed = sol["hWork"].get((o, g, j, t), 0)
                        for _ in range(hrsNeed):
                            w, k = availSlots[slotIdx]
                            slotIdx += 1
                            xRoster[(w, j, k)] = 1

        # 3. 晚間加班時格（b = 3, 4, 5, 6；對應小時 hDay = 9~12）採輪詢指針公平分攤
        for o in ("L", "X"):
            for g in trades:
                pool = list(workersLocal[g]) if o == "L" else [w for w in workersExt[g] if yWorker.get((w, d), 0) == 1]
                if not pool:
                    continue
                ptr = 0
                mSize = len(pool)
                for b in (3, 4, 5, 6):
                    t = 6 * (d - 1) + b
                    k = kSet[t][0]
                    tasksH = []
                    for j in inst["pkgs"]:
                        cnt = sol["hWork"].get((o, g, j, t), 0)
                        tasksH.extend([j] * cnt)
                    for j in tasksH:
                        w = pool[ptr]
                        ptr = (ptr + 1) % mSize
                        xRoster[(w, j, k)] = 1

    return allWorkers, workersLocal, workersExt, xRoster, drv, yWorker


def verifySolution(inst, scenarioKey, modelType, sol, effOrigOverride=None, effCrossOverride=None):
    # 檢查所有拆解後的 23 位個別員工逐小時排班表 xRoster是否符合限制式與成本
    errs = []
    allWorkers, workersLocal, workersExt, xRoster, drv, yWorker = disaggregateToWorkers(inst, sol)
    panels = inst["panels"]
    pkgs = inst["pkgs"]
    dMax = sol["D"]
    tMax = sol["C"]
    kMax = 12 * dMax
    dOf, bOf, ell, alpha, beta, kSet = buildBlockCalendar(dMax)

    wTrade = {w: w.split("-")[1] for w in allWorkers}
    wOrig = {w: w.split("-")[0] for w in allWorkers}

    # 1. 檢查工項有效產出 >= q_j 與不可指派工種檢查
    for j in pkgs:
        pt = inst["pkgType"][j]
        effJ = getEff(scenarioKey, pt, effOrigOverride, effCrossOverride)
        totOut = 0.0
        for (w, j2, k), val in xRoster.items():
            if j2 == j and val == 1:
                g = wTrade[w]
                if effJ[g] <= 0:
                    errs.append(f"Ineligible trade {g} assigned to {j} at k={k}")
                totOut += effJ[g]
        if totOut < inst["Q"][j] - 1e-6:
            errs.append(f"Demand under-satisfied on {j}: {totOut:.4f} < {inst['Q'][j]}")

    # 2. 逐小時檢查單人單任務、駕駛扣除、外援在場時段、接駁車上限與每日工時限制（<=12h, OT<=4h, 連續<=8h）
    for d in range(1, dMax + 1):
        uD = sol["uShuttle"].get(d, 0)
        extCnt = sum(yWorker.get((w, d), 0) for g in ["K1", "K2", "K3"] for w in workersExt[g])
        drvCnt = sum(drv.get((w, d), 0) for w in workersLocal["E"])
        if uD == 1 and not (1 <= extCnt <= kSeat):
            errs.append(f"Shuttle passenger count out of [1,{kSeat}] on day {d}: {extCnt}")
        if uD == 0 and extCnt > 0:
            errs.append(f"External workers present without shuttle on day {d}")
        if drvCnt != uD:
            errs.append(f"Shuttle driver count mismatch on day {d}: {drvCnt} vs {uD}")

        for w in allWorkers:
            o, g = wOrig[w], wTrade[w]
            activeHrs = []
            for hDay in range(1, 13):
                k = 12 * (d - 1) + hDay
                tasks = [j for j in pkgs if xRoster.get((w, j, k), 0) == 1]
                isDrv = (hDay == 5 and drv.get((w, d), 0) == 1)
                if len(tasks) + (1 if isDrv else 0) > 1:
                    errs.append(f"Worker {w} double-booked at d={d} h={hDay}")
                if o == "X":
                    if yWorker.get((w, d), 0) == 0 and tasks:
                        errs.append(f"Undispatched external {w} worked on d={d}")
                    if hDay <= 5 and tasks:
                        errs.append(f"External {w} worked during forbidden morning/transit h={hDay} on d={d}")
                if tasks or isDrv:
                    activeHrs.append(hDay)
            # 外援上午於原工地計 4 小時，午休後重置連續值勤計數；下午至加班（5~12）最多連續 8 小時
            siteHrs = len(activeHrs)
            totalDuty = siteHrs + (4 if (o == "X" and yWorker.get((w, d), 0) == 1) else 0)
            otHrs = sum(1 for hDay in activeHrs if hDay >= 9)
            consecAm = (4 if (o == "X" and yWorker.get((w, d), 0) == 1) else sum(1 for hDay in activeHrs if hDay <= 4))
            consecPm = sum(1 for hDay in activeHrs if hDay >= 5) + (1 if (o == "X" and yWorker.get((w, d), 0) == 1) else 0)
            if totalDuty > 12 or otHrs > 4 or consecAm > 8 or consecPm > 8:
                errs.append(f"Duty limit violated for {w} on d={d}: duty={totalDuty}, ot={otHrs}, am={consecAm}, pm={consecPm}")

    # 3. 檢查正產出起訖時格 S_j, F_j、同單元 A4->A3->A5 零空檔、(10)-(13) 順序與單機抓掘機 (14)-(15)
    sCheck, fCheck, sHrCheck, fHrCheck = {}, {}, {}, {}
    for j in pkgs:
        activeBlocks = []
        for t in range(1, tMax + 1):
            cntT = sum(xRoster.get((w, j, k), 0) for w in allWorkers for k in kSet[t])
            if cntT > 0:
                activeBlocks.append(t)
        if not activeBlocks:
            errs.append(f"Package {j} has zero active blocks")
            continue
        sCheck[j], fCheck[j] = activeBlocks[0], activeBlocks[-1]
        sHrCheck[j], fHrCheck[j] = alpha[sCheck[j]], beta[fCheck[j]]
        if inst["pkgType"][j] in ("A4", "A3", "A5"):
            if len(activeBlocks) != (fCheck[j] - sCheck[j] + 1):
                errs.append(f"Gap found inside contiguous package {j}")

    if sCheck["A2"] < fCheck["A1"] + 1:
        errs.append("Precedence A1->A2 violated")
    for idx, p in enumerate(panels):
        if sCheck[f"{p}-A4"] < fCheck["A2"] + 1:
            errs.append(f"Precedence A2->{p}-A4 violated")
        if sCheck[f"{p}-A3"] != fCheck[f"{p}-A4"] + 1:
            errs.append(f"Tight transition {p}-A4->{p}-A3 violated")
        if sCheck[f"{p}-A5"] != fCheck[f"{p}-A3"] + 1:
            errs.append(f"Tight transition {p}-A3->{p}-A5 violated")
        if sCheck[f"{p}-A6"] < fCheck[f"{p}-A3"] + 1:
            errs.append(f"Precedence {p}-A3->{p}-A6 violated")
        if idx < len(panels) - 1:
            np = panels[idx + 1]
            if sCheck[f"{p}-A4"] > sCheck[f"{np}-A4"] or sCheck[f"{p}-A3"] > sCheck[f"{np}-A3"]:
                errs.append(f"Panel ordering {p}->{np} violated")

    # 逐小時檢查單台抓掘機限制（每小時至多服務 1 個單元、全案總機時 15 * len(panels)）
    excHours = 0
    for k in range(1, kMax + 1):
        a5Workers = [(w, j) for w in allWorkers for j in pkgs
                     if inst["pkgType"][j] == "A5" and xRoster.get((w, j, k), 0) == 1]
        if len(a5Workers) > 1:
            errs.append(f"Grab excavator double-used at hour k={k}: {a5Workers}")
        excHours += len(a5Workers)
    if excHours != 15 * len(panels):
        errs.append(f"Excavator hours mismatch: {excHours} != {15 * len(panels)}")

    # 4. 檢查分包區間 [R_p, R_p+12)、跨單元放行、文書上限 <= 2
    rCheck = {p: max(fHrCheck[f"{p}-A5"], fHrCheck[f"{p}-A6"]) for p in panels}
    for idx, p in enumerate(panels):
        if idx >= 1:
            pp = panels[idx - 1]
            if rCheck[pp] + 12 > rCheck[p]:
                errs.append(f"Subcontract windows overlap: {pp} R={rCheck[pp]} vs {p} R={rCheck[p]}")
            if sHrCheck[f"{p}-A6"] < rCheck[pp] + 6:
                errs.append(f"Cross-panel A6 release violated for {p}")
            if sHrCheck[f"{p}-A5"] < rCheck[pp] + 12:
                errs.append(f"Cross-panel A5 release violated for {p}")
        if sHrCheck[f"{p}-DOC02"] < rCheck[p] + 12:
            errs.append(f"DOC02 release violated for {p}")
        if sHrCheck["DOC03"] < rCheck[p] + 12:
            errs.append(f"DOC03 release violated by {p}")

    for t in range(1, tMax + 1):
        wip = sum(1 for p in panels if sHrCheck[f"{p}-A3"] <= alpha[t] < rCheck[p] + 12)
        if wip > kPanel:
            errs.append(f"Active panel WIP={wip} > {kPanel} at block t={t} (alpha={alpha[t]})")

    # 5. 獨立重算總人工成本與總派工人時 W
    zExtCents, zOtCents, otHoursTotal, wCheck, extPersonDays, shuttleTrips = 0, 0, 0, 0, 0, 0
    for d in range(1, dMax + 1):
        if sol["uShuttle"].get(d, 0) == 1:
            shuttleTrips += 1
        for w in allWorkers:
            o, g = wOrig[w], wTrade[w]
            if o == "X" and yWorker.get((w, d), 0) == 1:
                zExtCents += extPayCents[g]
                extPersonDays += 1
            otW = 0
            for hDay in range(1, 13):
                k = 12 * (d - 1) + hDay
                for j in pkgs:
                    if xRoster.get((w, j, k), 0) == 1:
                        wCheck += 1
                        if hDay >= 9:
                            otW += 1
            otHoursTotal += otW
            t1 = min(otW, 2)
            t2 = max(otW - 2, 0)
            zOtCents += t1 * otRate1Cents[g] + t2 * otRate2Cents[g]

    zBaseCents = localDailyPayCents * dMax
    zTotalCents = zBaseCents + zExtCents + zOtCents
    zCheck = zTotalCents / 100.0
    if abs(zCheck - sol["Z"]) > 1e-4:
        errs.append(f"Cost mismatch: verifier={zCheck:.2f} vs solver={sol['Z']:.2f}")
    if wCheck != sol["W"]:
        errs.append(f"Person-hours mismatch: verifier={wCheck} vs solver={sol['W']}")
    if modelType == "B" and inst["numPanels"] == 6 and sol["C"] > 180:
        errs.append(f"Model B deadline C={sol['C']} > 180")

    meta = {
        "zBase": zBaseCents / 100.0,
        "zExt": zExtCents / 100.0,
        "zOt": zOtCents / 100.0,
        "shuttleTrips": shuttleTrips,
        "extPersonDays": extPersonDays,
        "otHours": otHoursTotal,
    }
    return errs, meta


def buildSummaryDf(resDict, label):
    # 產生實驗結果總表 DataFrame
    rows = []
    for mType in ["A", "B"]:
        for sc in ["S0", "S1", "S2", "S3"]:
            r = resDict[(sc, mType)]
            rows.append({
                "Case": label,
                "Model": f"Model {mType}",
                "Scenario": sc,
                "L1 Status": r["status"],
                "L2 Status": r["l2Status"],
                "L3 Status": r["l3Status"],
                "Block C": r["C"],
                "Cum Hours": r["cumHours"],
                "Finish (Day, Blk)": f"Day {r['D']}, Blk {((r['C']-1)%6)+1}",
                "Workdays D": r["D"],
                "L1 Bound": round(r["bound"], 2),
                "L1 Gap (%)": round(r["gapPct"], 2),
                "Total Cost Z (NTD)": round(r["Z"], 2),
                "Local Base Pay": round(r["zBase"], 2),
                "External Pay": round(r["zExt"], 2),
                "Overtime Pay": round(r["zOt"], 2),
                "Person-Hours W": r["W"],
                "Shuttle Trips": r["shuttleTrips"],
                "Ext Person-Days": r["extPersonDays"],
                "OT Hours": r["otHours"],
                "Runtime (s)": round(r["runtime"], 1),
            })
    return pd.DataFrame(rows)


def buildPanelAuditDf(inst, sol):
    # 逐單元核對跨單元限制（小時）
    _, _, _, alpha, beta, _ = buildBlockCalendar(sol["D"])
    rows = []
    for idx, p in enumerate(inst["panels"]):
        prevA8 = sol["R"][inst["panels"][idx - 1]] + 12 if idx >= 1 else None
        rows.append({
            "Panel": p,
            "Prev A8 End (h)": "-" if prevA8 is None else prevA8,
            "A4 Start-End (h)": f"{alpha[sol['S'][f'{p}-A4']]}-{beta[sol['F'][f'{p}-A4']]}",
            "A3 Start-End (h)": f"{alpha[sol['S'][f'{p}-A3']]}-{beta[sol['F'][f'{p}-A3']]}",
            "A5 Start-End (h)": f"{alpha[sol['S'][f'{p}-A5']]}-{beta[sol['F'][f'{p}-A5']]}",
            "A6 Start-End (h)": f"{alpha[sol['S'][f'{p}-A6']]}-{beta[sol['F'][f'{p}-A6']]}",
            "Subcontract A7-A8 (h)": f"{sol['R'][p]}-{sol['R'][p] + 12}",
        })
    return pd.DataFrame(rows)


def buildPeakDayRosterDf(inst, sol):
    # 產生尖峰工作日之個別人員 12 小時拆解排班明細（HOME=原工地、RIDE=搭車、DRV=駕駛接駁車）
    _, _, _, xSol, drvSol, ySol = disaggregateToWorkers(inst, sol)
    days = np.arange(1, sol["D"] + 1)
    otHrsDay = [sum(sol["hWork"].get((o, g, j, 6 * (d - 1) + b), 0)
                    for o in ("L", "X") for g in trades for b in (3, 4, 5, 6) for j in inst["pkgs"]) for d in days]
    shuttlePax = [sum(sol["yExt"].get((g, d), 0) for g in ["K1", "K2", "K3"]) for d in days]
    peakDay = int(days[np.argmax(np.array(otHrsDay) + 10 * np.array(shuttlePax))])

    rosterRows = []
    for w in ([f"L-{g}-{i}" for g in trades for i in range(localCap[g])] +
              [f"X-{g}-{i}" for g in ["K1", "K2", "K3"] for i in range(extCap[g])]):
        if w.startswith("X-") and ySol.get((w, peakDay), 0) == 0:
            continue
        row = {"Worker": w}
        for hDay in range(1, 13):
            k = 12 * (peakDay - 1) + hDay
            if w.startswith("X-") and hDay <= 4:
                row[f"H{hDay}"] = "HOME"
            elif w.startswith("X-") and hDay == 5:
                row[f"H{hDay}"] = "RIDE"
            elif hDay == 5 and drvSol.get((w, peakDay), 0) == 1:
                row[f"H{hDay}"] = "DRV"
            else:
                assigned = [j for j in inst["pkgs"] if xSol.get((w, j, k), 0) == 1]
                row[f"H{hDay}"] = assigned[0] if assigned else "-"
        rosterRows.append(row)
    return peakDay, pd.DataFrame(rosterRows)
