import pandas as pd

# 四種工種：K1 基礎體力工、K2 鋼筋工班、K3 連續壁工班（抓掘）、E 工程師
trades = ["K1", "K2", "K3", "E"]
localCap = {"K1": 3, "K2": 5, "K3": 3, "E": 2}
extCap = {"K1": 4, "K2": 3, "K3": 3, "E": 0}

# 月薪與加班基準時薪（四捨五入至十位）：
# 正常時薪 = round(月薪 / 176, -1)；加班基準時薪 = round(月薪 / 240, -1)
monthlyWage = {"K1": 40000.0, "K2": 60000.0, "K3": 100000.0, "E": 60000.0}
wageRate = {g: round(monthlyWage[g] / 176.0, -1) for g in trades}
otBaseWage = {g: round(monthlyWage[g] / 240.0, -1) for g in trades}

# 以整數分（cents = NT$ * 100）儲存成本
otRate1Cents = {g: int(round(133 * otBaseWage[g])) for g in trades}
otRate2Cents = {g: int(round(166 * otBaseWage[g])) for g in trades}
extPayCents = {g: int(round(400 * wageRate[g])) if extCap[g] > 0 else 0 for g in trades}
localDailyPayCents = sum(localCap[g] * 8 * int(round(100 * wageRate[g])) for g in trades)
localDailyPay = localDailyPayCents / 100.0

# 工種效率矩陣 eta_{g,j}：effOrig 為原工種（S0/S2），effCross 為跨工種（S1/S3）
effOrig = {
    "K1": {"A1": 1.0, "A2": 1.0, "A3": 1.0},
    "K2": {"A6": 1.0},
    "K3": {"A4": 1.0, "A5": 1.0},
    "E":  {"A1": 0.5, "A2": 0.5, "DOC01": 1.0, "DOC02": 1.0, "DOC03": 1.0},
}
effCross = {
    "K1": {"A1": 1.0, "A2": 1.0, "A3": 1.0},
    "K2": {"A1": 0.5, "A2": 0.5, "A3": 0.5, "A4": 0.75, "A6": 1.0},
    "K3": {"A1": 0.5, "A2": 0.5, "A3": 0.5, "A4": 1.0, "A5": 1.0},
    "E":  {"A1": 0.5, "A2": 0.5, "DOC01": 1.0, "DOC02": 1.0, "DOC03": 1.0},
}

# 四個實驗情境（S0-S3）與情境順序
scenarioConfig = {
    "S0": {"cross": False, "ext": False, "label": "Original Eff + No External"},
    "S1": {"cross": True,  "ext": False, "label": "Cross-Trade Eff + No External"},
    "S2": {"cross": False, "ext": True,  "label": "Original Eff + External On"},
    "S3": {"cross": True,  "ext": True,  "label": "Cross-Trade Eff + External On"},
}
scenarioLattice = {"S0": [], "S1": ["S0"], "S2": ["S0"], "S3": ["S1", "S2"]}

# 各類自辦工項標準人時需求 Q_j（小時）
pkgDemand = {
    "A1": 96.0, "A2": 48.0, "A4": 10.0, "A3": 10.0,
    "A5": 15.0, "A6": 70.0, "DOC01": 60.0, "DOC02": 16.0, "DOC03": 30.0,
}


kSeat = 7 #車能載多少人
kPanel = 2 #連續壁同時施工數量

subcontractDur = 6  # A7 與 A8 固定各 6 小時（合稱 12 小時分包區間）
vbMap = {1: 0, 2: 3, 3: 1, 4: 1, 5: 1, 6: 1}  # 外援於每日第 1..6 格可在場施工小時(前兩格分別是早上跟下午)

# v5.5 已驗證之 6 單元 Model A 工期基準與 Proposal Table 3 試算成本
expectedV55Hours = {"S0": 236, "S1": 214, "S2": 226, "S3": 212}
proposalRefCost = {"S0": 896132.20, "S1": 850026.80, "S2": 882016.20, "S3": 864540.70}


def buildInstance(numPanels=6, horizonDays=33, demandOverride=None):
    
    # 可以改變 demandOverride（如 {"A6": 84.0}）進行敏感度分析
    effDemand = dict(pkgDemand)
    if demandOverride:
        effDemand.update(demandOverride)

    panels = [f"P{p:02d}" for p in range(1, numPanels + 1)]
    pkgs = ["A1", "A2", "DOC01", "DOC03"]
    pkgType = {"A1": "A1", "A2": "A2", "DOC01": "DOC01", "DOC03": "DOC03"}
    pkgPanel = {"A1": None, "A2": None, "DOC01": None, "DOC03": None}
    for p in panels:
        for k in ["A4", "A3", "A5", "A6", "DOC02"]:
            name = f"{p}-{k}"
            pkgs.append(name)
            pkgType[name] = k
            pkgPanel[name] = p

    Q = {j: effDemand[pkgType[j]] for j in pkgs}
    return {
        "numPanels": numPanels,
        "panels": panels,
        "pkgs": pkgs,
        "pkgType": pkgType,
        "pkgPanel": pkgPanel,
        "Q": Q,
        "horizonDays": horizonDays,
        "horizonBlocks": 6 * horizonDays,
        "horizonHours": 12 * horizonDays,
    }


def buildBlockCalendar(numDays):
    # 建立每日 6 時格（4h, 4h, 1h, 1h, 1h, 1h）之時格起訖小時 alpha_t, beta_t 與小時集合 K_t
    totalBlocks = 6 * numDays
    dOf, bOf, ell, alpha, beta, kSet = {}, {}, {}, {}, {}, {}
    for t in range(1, totalBlocks + 1):
        d = (t - 1) // 6 + 1
        b = ((t - 1) % 6) + 1
        dOf[t] = d
        bOf[t] = b
        ell[t] = 4 if b <= 2 else 1
        baseH = 12 * (d - 1)
        if b == 1:
            alpha[t], beta[t] = baseH, baseH + 4
        elif b == 2:
            alpha[t], beta[t] = baseH + 4, baseH + 8
        else:
            alpha[t], beta[t] = baseH + 8 + (b - 3), baseH + 8 + (b - 2)
        kSet[t] = list(range(alpha[t] + 1, beta[t] + 1))
    return dOf, bOf, ell, alpha, beta, kSet


def getEff(scenarioKey, pkgT, effOrigOverride=None, effCrossOverride=None):
    # 依情境代號與工項類型取得各工種效率
    if scenarioConfig[scenarioKey]["cross"]:
        mat = effCrossOverride if effCrossOverride is not None else effCross
    else:
        mat = effOrigOverride if effOrigOverride is not None else effOrig
    return {g: mat[g].get(pkgT, 0.0) for g in trades}


def verifyBaseParams():
    # 核對基礎薪資與預設 6 單元／2 單元實例參數是否符合 v5.5 規格
    if wageRate != {"K1": 230.0, "K2": 340.0, "K3": 570.0, "E": 340.0}:
        raise ValueError(f"Unexpected v5.5 normal wageRate: {wageRate}")
    if otBaseWage != {"K1": 170.0, "K2": 250.0, "K3": 420.0, "E": 250.0}:
        raise ValueError(f"Unexpected v5.5 otBaseWage: {otBaseWage}")
    if localDailyPayCents != 3824000:
        raise ValueError(f"Unexpected local daily payroll cents: {localDailyPayCents}")

    inst6Chk = buildInstance(6, 33)
    inst2Chk = buildInstance(2, 18)
    if len(inst6Chk["pkgs"]) != 34 or sum(inst6Chk["Q"].values()) != 960.0:
        raise ValueError(f"6-panel checksum mismatch: pkgs={len(inst6Chk['pkgs'])}, Q={sum(inst6Chk['Q'].values())}")
    if len(inst2Chk["pkgs"]) != 14 or sum(inst2Chk["Q"].values()) != 476.0:
        raise ValueError(f"2-panel checksum mismatch: pkgs={len(inst2Chk['pkgs'])}, Q={sum(inst2Chk['Q'].values())}")
    return inst6Chk, inst2Chk


def buildWageDf():
    # 產生工種人數、月薪與加班費率總表
    return pd.DataFrame([
        {
            "Trade": g,
            "Local Headcount": localCap[g],
            "External Cap": extCap[g],
            "Monthly Wage (NTD)": monthlyWage[g],
            "Normal Hourly r_g": wageRate[g],
            "OT Base (Mo/240)": otBaseWage[g],
            "OT Tier 1 (1.33x)": otRate1Cents[g] / 100.0,
            "OT Tier 2 (1.66x)": otRate2Cents[g] / 100.0,
            "External 4h Daily": extPayCents[g] / 100.0,
            "Local Daily Crew": 8 * localCap[g] * wageRate[g],
        }
        for g in trades
    ])
