# 無資源限制之要徑法（CPM）基準計算

import math
import pandas as pd
from .paramsV55 import subcontractDur


def computeCpmBaseline(inst):
    # A1-A4 各 3 人、A5 1 人、A6 5 人、文書各 2 名工程師、A7/A8 分包各固定 6 小時
    panels = inst["panels"]
    dur = {}
    for j in inst["pkgs"]:
        pt = inst["pkgType"][j]
        if pt in ("A1", "A2", "A4", "A3"):
            crew = 3
        elif pt == "A5":
            crew = 1
        elif pt == "A6":
            crew = 5
        else:
            crew = 2
        dur[j] = int(math.ceil(inst["Q"][j] / crew))

    # 計算最早開始／完工累計鐘點（含跨單元倒排 A4/A3 以緊接前一單元 A8 後之 A5）
    es, ef = {}, {}
    es["A1"], ef["A1"] = 0, dur["A1"]
    es["A2"], ef["A2"] = ef["A1"], ef["A1"] + dur["A2"]
    es["DOC01"], ef["DOC01"] = 0, dur["DOC01"]

    for idx, p in enumerate(panels):
        if idx == 0:
            es[f"{p}-A4"] = ef["A2"]
            ef[f"{p}-A4"] = es[f"{p}-A4"] + dur[f"{p}-A4"]
            es[f"{p}-A3"] = ef[f"{p}-A4"]
            ef[f"{p}-A3"] = es[f"{p}-A3"] + dur[f"{p}-A3"]
            es[f"{p}-A5"] = ef[f"{p}-A3"]
        else:
            prevP = panels[idx - 1]
            # 次單元 A5 須等自身 A3 與前一單元 A8 完工後立即開工，故 A4/A3 倒排對齊
            es[f"{p}-A5"] = max(ef[f"{prevP}-A8"], ef["A2"] + dur[f"{p}-A4"] + dur[f"{p}-A3"])
            ef[f"{p}-A3"] = es[f"{p}-A5"]
            es[f"{p}-A3"] = ef[f"{p}-A3"] - dur[f"{p}-A3"]
            ef[f"{p}-A4"] = es[f"{p}-A3"]
            es[f"{p}-A4"] = ef[f"{p}-A4"] - dur[f"{p}-A4"]

        ef[f"{p}-A5"] = es[f"{p}-A5"] + dur[f"{p}-A5"]
        if idx == 0:
            es[f"{p}-A6"] = ef[f"{p}-A3"]
        else:
            prevP = panels[idx - 1]
            es[f"{p}-A6"] = max(ef[f"{p}-A3"], ef[f"{prevP}-A7"])
        ef[f"{p}-A6"] = es[f"{p}-A6"] + dur[f"{p}-A6"]

        es[f"{p}-A7"] = max(ef[f"{p}-A5"], ef[f"{p}-A6"])
        ef[f"{p}-A7"] = es[f"{p}-A7"] + subcontractDur
        es[f"{p}-A8"] = ef[f"{p}-A7"]
        ef[f"{p}-A8"] = es[f"{p}-A8"] + subcontractDur

        es[f"{p}-DOC02"] = ef[f"{p}-A8"]
        ef[f"{p}-DOC02"] = es[f"{p}-DOC02"] + dur[f"{p}-DOC02"]

    es["DOC03"] = max(ef[f"{p}-A8"] for p in panels)
    ef["DOC03"] = es["DOC03"] + dur["DOC03"]
    cpmLen = max(ef.values())
    return cpmLen, dur, es, ef


def buildCpmDf(inst, cpmEs, cpmEf):
    # 產生各單元 CPM 時程整理表
    return pd.DataFrame([
        {
            "Panel": p,
            "A4": f"{cpmEs[f'{p}-A4']}-{cpmEf[f'{p}-A4']}",
            "A3": f"{cpmEs[f'{p}-A3']}-{cpmEf[f'{p}-A3']}",
            "A5": f"{cpmEs[f'{p}-A5']}-{cpmEf[f'{p}-A5']}",
            "A6": f"{cpmEs[f'{p}-A6']}-{cpmEf[f'{p}-A6']}",
            "A7 (Sub)": f"{cpmEs[f'{p}-A7']}-{cpmEf[f'{p}-A7']}",
            "A8 (Sub)": f"{cpmEs[f'{p}-A8']}-{cpmEf[f'{p}-A8']}",
            "DOC02": f"{cpmEs[f'{p}-DOC02']}-{cpmEf[f'{p}-DOC02']}",
        }
        for p in inst["panels"]
    ])
