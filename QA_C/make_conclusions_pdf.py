"""產生主題 A–C 的結論 PDF（Topics_ABC_conclusions.pdf）。

結論文字由 OR_Final_Project_Topics_ABC.ipynb 輸出到 results_topics_ABC/ 的 CSV 自動整理而成，
所以請先跑完 notebook，再執行本程式：

    python make_conclusions_pdf.py

可選參數：
    --results  結果資料夾（預設：本程式旁邊的 results_topics_ABC）
    --out      輸出的 PDF（預設：Topics_ABC_conclusions.pdf）
    --md       另外輸出結論的 Markdown 檔（可省略）
    --browser  Edge 或 Chrome 的路徑（預設自動尋找）

需要：pandas、numpy、mistune（安裝 Jupyter 時就會有），以及 Microsoft Edge 或 Google Chrome（用來把 HTML 印成 PDF）。
"""
import argparse
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import mistune
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
SCEN = ["S0", "S1", "S2", "S3"]
DEADLINE_DAYS = 30           # 合約期限（天），與 notebook 相同
A6_WORST = 84.0              # B-1 雙重不利的 A6 工時（小時），與 notebook 相同
CROSS_WORST = (0.25, 0.50)   # B-1 雙重不利的跨工種工率（A1–A3, A4），與 notebook 相同
JUMP = 3.0                   # 每小時趕工成本跳 3 倍以上才算「急遽攀升」


# ---------------------------------------------------------------- 共用
def readCsv(results, name):
    return pd.read_csv(results / name, encoding="utf-8-sig")


def limitNote(df, label, key):
    """列出停在時間上限的求解（這些點的成本只是上界）。"""
    if "L1" not in df:
        return ""
    lim = df[df["L1"].astype(str).str.startswith("TIME_LIMIT")]
    if lim.empty:
        return f"- {label}：全部求解都已證明為最佳解。"
    pts = "、".join(f"{r['scenario']} {key}={r[key]:g}（gap {r['gapPct']:.2f}%）" if isinstance(r[key], (int, float))
                    else f"{r['scenario']} {key}={r[key]}（gap {r['gapPct']:.2f}%）" for _, r in lim.iterrows())
    return (f"- {label}：{len(lim)} 次求解停在時間上限：{pts}。這些點的成本只是上界"
            f"（真正最佳值最多再低 gap 那麼多），依這些點得出的結論僅供參考。")


# ---------------------------------------------------------------- 主題 A
def findingsA(results):
    dfA1 = readCsv(results, "A1_eps_frontier.csv")
    dfA2 = readCsv(results, "A2_forced_paid_days.csv")
    dfQ2 = readCsv(results, "A2_Q2_from_cheapest.csv")
    for col in ["cut1Block", "cut2Hours", "cut1Day"]:
        dfQ2[col] = pd.to_numeric(dfQ2[col], errors="coerce")        # infeasible -> NaN
    dfLadder = readCsv(results, "A2_compression_ladder.csv")
    dailyPay = float((dfA2["localBase"] / dfA2["paidDays"]).iloc[0])

    out = ["#### A-1 前緣"]
    for sc in SCEN:
        d = dfA1[dfA1["scenario"] == sc].sort_values("hours")
        if len(d) == 1:
            r = d.iloc[0]
            out.append(f"- **{sc}**：最短即最便宜（{r.hours:.0f} 小時、{r.totalCost:,.1f} 元），前緣只有一個點。")
        else:
            a, b = d.iloc[0], d.iloc[-1]
            steps = "、".join(f"{h0:.0f}→{h1:.0f} 小時：−{s:,.1f}"
                              for h0, h1, s in zip(d["hours"].iloc[:-1], d["hours"].iloc[1:], d["costDropVsPrev"].iloc[1:]))
            out.append(f"- **{sc}**：完工從 {a.hours:.0f} 放寬到 {b.hours:.0f} 小時可省 {a.totalCost - b.totalCost:,.1f} 元（{steps}）；"
                       f"{b.hours:.0f} 小時之後成本不會再降。")

    out += ["", "#### A-2 以天為單位壓縮"]
    first = {}
    for sc in SCEN:
        d = dfA2[dfA2["scenario"] == sc].dropna(subset=["crashCostThisDay"]).sort_values("paidDays", ascending=False)
        if d.empty:
            continue
        first[sc] = d["crashCostThisDay"].iloc[-1]       # 壓縮最後一天（最短天數 +1 → 最短天數）
        seq = "、".join(f"{int(r.paidDays) + 1}→{int(r.paidDays)} 天 +{r.crashCostThisDay:,.1f}" for r in d.itertuples())
        net = "、".join(f"{r.netSavingThisDay:,.1f}" for r in d.itertuples())
        allPos = bool((d["netSavingThisDay"] > 0).all())
        convex = bool((d["crashCostThisDay"].diff().dropna() >= -1e-6).all())
        out.append(f"- **{sc}**：每壓一天，加班＋外援多花 {seq}（元），但少付本場日薪 {dailyPay:,.0f} 元 → "
                   + ("每壓一天總成本都下降" if allPos else "有些天壓縮後總成本反而上升") + f"（淨省 {net} 元）"
                   + ("；越接近最短天數，壓一天越貴（趕工曲線為凸）。" if convex else "。"))
    if first:
        scMax = max(first, key=first.get)
        out.append(f"- **損益平衡**：壓縮最後一天（最短天數+1 → 最短天數）最多只要 {first[scMax]:,.1f} 元（{scMax}），"
                   f"遠低於因此省下的本場日薪 {dailyPay:,.0f} 元；除非日薪低於這個值，否則越早完工越省。")

    out += ["", "#### Q2：壓縮 1 格、2 小時、1 天要多花多少（見 notebook A-2 表 2）"]
    money = lambda v: "不可行" if pd.isna(v) else f"+{v:,.1f} 元"
    for r in dfQ2.itertuples():
        if pd.isna(r.cut1Block):
            head = f"最便宜方案（{r.cheapestHours:.0f} 小時，第 {r.cheapestDay:.0f} 天）本身就是最短工期，1 格都壓不了"
        else:
            head = (f"從最便宜方案（{r.cheapestHours:.0f} 小時）壓 1 格 {money(r.cut1Block)}、壓 2 小時 {money(r.cut2Hours)}、壓 1 天"
                    + (f" {money(r.cut1Day)}" if pd.notna(r.cut1Day)
                       else f"不可行（最短 {r.shortestHours:.0f} 小時仍在第 {r.cheapestDay:.0f} 天）"))
        tail = (f"；壓縮最後一整天（第 {r.cheapestDay + 1:.0f} 天 → 第 {r.cheapestDay:.0f} 天）加班＋外援多花 "
                f"{r.lastDayCrashCost:,.1f} 元，但少付日薪 {dailyPay:,.0f} 元，淨省 {r.lastDayNetSaving:,.1f} 元"
                if pd.notna(r.lastDayCrashCost) else "")
        out.append(f"- **{r.scenario}**：{head}{tail}。")

    out += ["", "#### Q2：哪一段最划算、哪一段急遽攀升（見 notebook A-2 表 3）"]

    def stepZh(r):
        return (f"第 {r['fromDay']:.0f} 天 → 第 {r['toDay']:.0f} 天完工" if r["kind"] == "day"
                else f"{r['fromHours']:.0f} → {r['toHours']:.0f} h")

    lad = dfLadder.dropna(subset=["crashCostPerHour"])
    dayL, blkL = lad[lad["kind"] == "day"], lad[lad["kind"] == "block"]
    for sc in SCEN:
        dd, bb = dayL[dayL["scenario"] == sc], blkL[blkL["scenario"] == sc]
        dayTxt = (" → ".join(f"{v:,.0f}" for v in dd["crashCostPerHour"]) + " 元／小時") if len(dd) else "沒有資料"
        if len(bb):
            blkTxt = ("最後一天內再壓：" + "、".join(f"{stepZh(r)} {r['crashCostPerHour']:,.0f}" for _, r in bb.iterrows())
                      + f" 元／小時（合計 {bb['crashCost'].sum():,.1f} 元，"
                        f"平均每小時 {bb['crashCost'].sum() / bb['hoursCut'].sum():,.0f} 元）")
        else:
            blkTxt = "最後一天內已經無法再壓"
        out.append(f"- **{sc}**：以天壓縮 {dayTxt}；{blkTxt}；再往前不可行。")
    firstBlk = blkL.groupby("scenario").head(1)
    cand = pd.concat([dayL, firstBlk])
    if len(cand):
        best = cand.loc[cand["crashCostPerHour"].idxmin()]
        ties = cand[cand["crashCostPerHour"] <= best["crashCostPerHour"] + 0.5]
        txt = ("- **性價比最高**：" + "、".join(f"{r['scenario']}「{stepZh(r)}」" for _, r in ties.iterrows())
               + f"，每縮短 1 小時只多花 {best['crashCostPerHour']:,.0f} 元")
        if len(dayL) and bool((dayL["totalCostChange"] < 0).all()):
            txt += "；而且以天壓縮都會少付日薪，總成本全部下降"
        later = blkL[~blkL.index.isin(firstBlk.index) & (blkL["crashCostPerHour"] < best["crashCostPerHour"])]
        if len(later):
            r0 = later.iloc[0]
            txt += (f"。同一天內的 {r0['scenario']}「{stepZh(r0)}」雖然每小時只要 {r0['crashCostPerHour']:,.0f} 元，"
                    "但要先付前一格的高成本才拿得到，不能單獨挑")
        out.append(txt + "。")
    strong, mild, strongInDay = [], [], True
    for sc in SCEN:
        sl = lad[lad["scenario"] == sc].reset_index(drop=True)
        if len(sl) < 2:
            continue
        ratio = sl["crashCostPerHour"] / sl["crashCostPerHour"].shift(1)
        i = ratio.idxmax()
        txtJ = (f"{sc}「{stepZh(sl.loc[i])}」（每小時 {sl.loc[i - 1, 'crashCostPerHour']:,.0f} → "
                f"{sl.loc[i, 'crashCostPerHour']:,.0f} 元，約 {ratio[i]:.1f} 倍）")
        if ratio[i] >= JUMP:
            strong.append(txtJ)
            strongInDay &= sl.loc[i, "kind"] == "block"
        else:
            mild.append(txtJ)
    if strong:
        out.append("- **急遽攀升**：" + "；".join(strong) + "。"
                   + ("這些都是進入最後一天後的第 1 格：同一天內壓縮省不到日薪，多出的加班與外援全部是淨增加的成本。"
                      if strongInDay else ""))
    if mild:
        out.append(f"- **逐步上升**（沒有跳 {JUMP:g} 倍以上的段落）：漲幅最大的是 " + "；".join(mild) + "。")
    out.append("- **再往前**：到達模型 A 的最短工期後就不可行（見 notebook A-2 表 3 每個情境的最後一列）。")
    out += ["", "#### 求解狀態", limitNote(dfA1, "A-1", "capBlock"), limitNote(dfA2, "A-2", "paidDays")]

    # ---------- 直接回答 Q1／Q2
    ans = ["**Q1：曲線很短，真正的權衡只出現在最後一天之內；以天來看，工期越長總成本越高。**"]
    multi, single = [], []
    for sc in SCEN:
        d = dfA1[dfA1["scenario"] == sc].sort_values("hours")
        if len(d) > 1:
            multi.append(f"{sc} 從 {d['hours'].iloc[0]:.0f} 放寬到 {d['hours'].iloc[-1]:.0f} 小時省 "
                         f"{d['totalCost'].iloc[0] - d['totalCost'].iloc[-1]:,.0f} 元")
        elif len(d) == 1:
            single.append(sc)
    if multi or single:
        ans.append("- **同一天內**：" + "；".join(multi)
                   + (f"；{'、'.join(single)} 的最短工期就是最低成本（前緣只有一個點）" if single else "")
                   + "。再往後放寬，成本就不會再降。")
    dd = dfA2.dropna(subset=["crashCostThisDay"])
    if len(dd):
        allPosA = bool((dd["netSavingThisDay"] > 0).all())
        convexA = all(bool((g.sort_values("paidDays", ascending=False)["crashCostThisDay"].diff().dropna() >= -1e-6).all())
                      for _, g in dd.groupby("scenario"))
        ans.append(f"- **放寬到更晚的天數**：每多一天要多付本場日薪 {dailyPay:,.0f} 元，卻只能省下 "
                   f"{dd['crashCostThisDay'].min():,.0f}–{dd['crashCostThisDay'].max():,.0f} 元的加班與外援，"
                   + (f"所以總成本每多一天淨增 {dd['netSavingThisDay'].min():,.0f}–{dd['netSavingThisDay'].max():,.0f} 元。"
                      "以天為單位，曲線是「越晚完工越貴」的階梯，最低成本點就在最短天數。" if allPosA
                      else "有些天延後反而比較省，曲線並非單調。"))
        if convexA:
            ans.append("- **趕工成本為凸**：越接近最短天數，每壓一天的加班＋外援越貴。")
    ans.append("")
    ans.append("**Q2：以天壓縮最划算（總成本反而下降）；進入最後一天後的那一格成本急遽攀升。**")
    can = dfQ2[dfQ2["cut1Block"].notna()]
    cannot = dfQ2[dfQ2["cut1Block"].isna()]
    if len(can) or len(cannot):
        ans.append("- **壓 1 格／2 小時**（從最低成本方案出發）："
                   + "；".join(f"{r.scenario} +{r.cut1Block:,.0f}／"
                              + (f"+{r.cut2Hours:,.0f} 元" if pd.notna(r.cut2Hours) else "不可行") for r in can.itertuples())
                   + (f"；{'、'.join(cannot['scenario'])} 的最低成本方案已是最短工期，1 格都壓不了" if len(cannot) else "")
                   + "。")
    day1 = dfQ2[dfQ2["cut1Day"].notna()]
    lastDay = dfQ2["lastDayCrashCost"].dropna()
    txt1 = ("- **壓 1 天**：" + ("、".join(f"{r.scenario} +{r.cut1Day:,.0f} 元" for r in day1.itertuples()) + "；其餘不可行。"
                               if len(day1) else "四個情境的最低成本方案都已經在最短天數，無法再壓 1 天。"))
    if len(lastDay):
        txt1 += (f"若從前一天壓進最短天數，加班＋外援多花 {lastDay.min():,.0f}–{lastDay.max():,.0f} 元，"
                 f"但少付日薪 {dailyPay:,.0f} 元，總成本仍下降。")
    ans.append(txt1)
    if len(cand):
        ans.append("- **性價比最高**：" + "、".join(f"{r['scenario']}「{stepZh(r)}」" for _, r in ties.iterrows())
                   + f"，每縮短 1 小時只多花 {best['crashCostPerHour']:,.0f} 元，而且少付日薪後總成本下降。")
    if strong:
        ans.append("- **急遽攀升**：" + "；".join(strong) + "。原因是同一天內壓縮省不到日薪，多出的加班與外援全是淨增成本。")
    elif mild:
        ans.append(f"- 沒有每小時成本跳 {JUMP:g} 倍以上的段落，成本是逐步上升。")
    return "\n".join(ans), "\n".join(out)


# ---------------------------------------------------------------- 主題 B
def findingsB(results):
    dfCond = readCsv(results, "B1_conditions_long.csv")
    dfImp = readCsv(results, "B1_S3_improvement.csv")
    dfB1 = readCsv(results, "B1_joint_worst_case.csv")
    dfB2 = readCsv(results, "B2_breaking_point.csv")
    dfB2sum = readCsv(results, "B2_breaking_point_summary.csv")
    hoursA = dfCond[dfCond.model == "A"].pivot(index="scenario", columns="condition", values="hours")
    dayA = dfCond[dfCond.model == "A"].pivot(index="scenario", columns="condition", values="day")
    costB = dfCond[dfCond.model == "B"].pivot(index="scenario", columns="condition", values="totalCost")
    WORST = "4 both adverse"
    present = [c for c in ["1 base", "2 A6 +20%", "3 cross (0.25,0.50)", "4 both adverse"] if c in hoursA.columns]

    def orderStr(s):
        s = s.dropna().sort_values(kind="stable")
        txt = s.index[0]
        for (a, va), (b, vb) in zip(list(s.items())[:-1], list(s.items())[1:]):
            txt += (" = " if abs(vb - va) < 1e-6 else " < ") + b
        return txt

    condZh = {"1 base": "基準", "2 A6 +20%": "只有 A6 +20%", "3 cross (0.25,0.50)": "只有跨工種低工率 (0.25, 0.50)",
              "4 both adverse": "兩者同時不利"}
    verdictZh = {"misses (proven)": "已證明超過期限", "misses? (time limit, not proven)": "停在時間上限，尚未證明",
                 "misses (no schedule found)": "規劃期內排不出班表"}

    out = []
    if WORST in dayA.columns:
        latest = int(dayA[WORST].max())
        inside = latest <= DEADLINE_DAYS
        out.append("#### B-1 雙重不利角落")
        out.append(f"雙重不利（A6 = {A6_WORST:.0f} 小時、跨工種工率 {CROSS_WORST}）下，最晚的最短完工是第 {latest} 天，"
                   + (f"所有情境仍在第 {DEADLINE_DAYS} 天期限內。" if inside else f"至少一個情境超過第 {DEADLINE_DAYS} 天期限。"))
        for sc in SCEN:
            out.append(f"- {sc}：工期 {hoursA.loc[sc, '1 base']:.0f} → {hoursA.loc[sc, WORST]:.0f} 小時"
                       f"（第 {dayA.loc[sc, WORST]:.0f} 天完工）；"
                       f"最低成本 {costB.loc[sc, '1 base']:,.1f} → {costB.loc[sc, WORST]:,.1f} 元"
                       f"（+{100 * (costB.loc[sc, WORST] / costB.loc[sc, '1 base'] - 1):.1f}%）")
        out.append("")
        out.append("**排名**（由短／便宜排到長／貴）：")
        for c in present:
            out.append(f"- {condZh.get(c, c)}：工期 {orderStr(hoursA[c])}；成本 {orderStr(costB[c])}")
        out.append("")
        out.append("**S3 的改善幅度**（相對各方案省下的小時／元）：")
        for other in ["S0", "S1", "S2"]:
            b0 = dfImp[(dfImp.condition == "1 base") & (dfImp.versus == other)].iloc[0]
            w0 = dfImp[(dfImp.condition == WORST) & (dfImp.versus == other)].iloc[0]
            out.append(f"- 相對 {other}：基準 {b0.hoursSavedByS3:.0f} 小時／{b0.costSavedByS3:,.1f} 元（{b0.costSavedPct:.1f}%）→ "
                       f"雙重不利 {w0.hoursSavedByS3:.0f} 小時／{w0.costSavedByS3:,.1f} 元（{w0.costSavedPct:.1f}%）")
    out.append("")
    out.append("#### B-2 破壞點（仍能如期完工的最大 A6）")
    for r in dfB2sum.itertuples():
        if np.isfinite(r.maxA6MeetingDeadline):
            miss = (f"第一次超過期限是 A6 = {r.firstA6MissingDeadline:.0f} 小時"
                    f"（{verdictZh.get(r.firstMissVerdict, r.firstMissVerdict)}）"
                    if np.isfinite(r.firstA6MissingDeadline) else "測試範圍內都沒有超過期限")
            out.append(f"- {r.scenario}：每單元 A6 最多可到 {r.maxA6MeetingDeadline:.0f} 小時（+{r.maxIncreasePct:.0f}%，"
                       f"第 {r.dayAtThatA6:.0f} 天完工）仍能如期完工；{miss}。")
    out += ["", "#### 求解狀態", limitNote(dfB1, "B-1", "model"), limitNote(dfB2, "B-2", "A6")]

    # ---------- 直接回答 Q1／Q2
    ans = []
    bp = dfB2sum.set_index("scenario")["maxIncreasePct"].dropna()
    bpTxt = ("、".join(f"{sc} +{v:.0f}%" for sc, v in bp.items())) if len(bp) else ""
    if WORST in dayA.columns:
        latestSc = dayA[WORST].idxmax()
        latest = int(dayA.loc[latestSc, WORST])
        if latest <= DEADLINE_DAYS:
            ans.append(f"**Q1：能。** 雙重不利（A6 = {A6_WORST:.0f} 小時、跨工種工率 {CROSS_WORST}）下，最晚的是 {latestSc} "
                       f"第 {latest} 天完工（{hoursA.loc[latestSc, WORST]:.0f} 小時），離第 {DEADLINE_DAYS} 天期限還有 "
                       f"{DEADLINE_DAYS - latest} 天；S3 第 {dayA.loc['S3', WORST]:.0f} 天完工。")
        else:
            late = [sc for sc in SCEN if dayA.loc[sc, WORST] > DEADLINE_DAYS]
            ans.append(f"**Q1：不能全部如期。** 雙重不利下 {'、'.join(late)} 超過第 {DEADLINE_DAYS} 天期限"
                       f"（最晚第 {latest} 天）。")
        if bpTxt:
            ans.append(f"B-2 的破壞點顯示，A6 要增加 {bp.min():.0f}%–{bp.max():.0f}% 才會超過期限（{bpTxt}），"
                       f"遠大於這次假設的 +{100 * (A6_WORST / 70 - 1):.0f}%，安全餘裕很大。")
        ans.append("")
        rH, rC = hoursA[present].rank(method="min"), costB[present].rank(method="min")
        s3First = bool((rH.loc["S3"] == 1).all() and (rC.loc["S3"] == 1).all())
        s0Last = bool((rH.loc["S0"] == len(SCEN)).all() and (rC.loc["S0"] == len(SCEN)).all())
        changed = [c for c in present if not (rH[c].equals(rH["1 base"]) and rC[c].equals(rC["1 base"]))]
        head = ("**Q2：排名只有中段改變，S3 仍具抗變化能力。**" if s3First
                else "**Q2：最壞情況下 S3 不再穩居第 1。**")
        ans.append(head)
        rk = ("- **排名**：" + ("四種條件下 S3 的工期與成本都是第 1" if s3First else "S3 並非在所有條件都是第 1")
              + ("、S0 都是最後一名" if s0Last else ""))
        if changed:
            ans.append(rk + "；" + "、".join(condZh.get(c, c) for c in changed)
                       + f"時，中間名次變成工期 {orderStr(hoursA[changed[-1]])}、成本 {orderStr(costB[changed[-1]])}。")
        else:
            ans.append(rk + "；四種條件的排名完全相同。")
        dH = {sc: hoursA.loc[sc, WORST] - hoursA.loc[sc, "1 base"] for sc in SCEN}
        others = "、".join(f"{sc} +{dH[sc]:.0f}" for sc in SCEN if sc != "S3")
        ans.append(f"- **抗變化能力**：雙重不利下 S3 工期只多 {dH['S3']:.0f} 小時（{others}），仍第 {dayA.loc['S3', WORST]:.0f} 天完工"
                   + (f"；可承受的 A6 增幅 S3 +{bp['S3']:.0f}%" + ("，四個方案中最大" if bp.idxmax() == "S3" else "")
                      + f"（{bpTxt}）" if "S3" in bp else "") + "。")
        imp = []
        for other in ["S0", "S1", "S2"]:
            b0 = dfImp[(dfImp.condition == "1 base") & (dfImp.versus == other)].iloc[0]
            w0 = dfImp[(dfImp.condition == WORST) & (dfImp.versus == other)].iloc[0]
            imp.append((other, b0.costSavedPct, w0.costSavedPct, w0.costSavedByS3))
        up = [f"相對 {o} {b:.1f}% → {w:.1f}%" for o, b, w, _ in imp if w >= b]
        dn = [f"相對 {o} {b:.1f}% → {w:.1f}%" for o, b, w, _ in imp if w < b]
        txt = "- **改善幅度**（S3 比其他方案便宜的比例，基準 → 雙重不利）："
        if up:
            txt += "、".join(up) + "，優勢擴大"
        if dn:
            txt += ("；" if up else "") + "、".join(dn) + ("，縮小但仍為正" if all(w > 0 for _, _, w, _ in imp) else "，縮小")
        ans.append(txt + "。")
        inc = {sc: 100 * (costB.loc[sc, WORST] / costB.loc[sc, "1 base"] - 1) for sc in SCEN}
        least = min(inc, key=inc.get)
        if least != "S3":
            ans.append(f"- **要注意**：S3 的成本漲幅（+{inc['S3']:.1f}%）不是最小，{least} 只漲 {inc[least]:.1f}%"
                       + ("，因為 S2 不使用跨工種，不受低工率影響；S3 相對 S2 的優勢主要來自跨工種，工率越差優勢越小。"
                          if least == "S2" else "。"))
    return "\n".join(ans), "\n".join(out)


# ---------------------------------------------------------------- 主題 C
def c2Discussion(results):
    """C-2 討論：外援價格的轉換門檻、C-1 單位成本的預測，以及為何高價時仍叫外援。數字全部取自 CSV。"""
    dfC2 = readCsv(results, "C2_external_pay_sweep.csv")
    base = readCsv(results, "baseline_summary.csv")
    u1 = readCsv(results, "C1_unit_costs.csv").set_index("trade").loc["K1"]
    u2 = readCsv(results, "C1_unit_costs_A1A3.csv")
    o1, o2 = u1["local OT h1-2"], u1["local OT h3-4"]
    ext = round(3 * u1["external, afternoon only (/3 h)"])            # K1 外援日薪（付 4 小時）
    fixedOt = 2 * o1 + 2 * o2                                          # 外援加班 4 小時的費用

    kTier2 = u1["break-even k vs local OT h3-4"]                    # notebook C-1 表 1 算出的損益兩平 k
    k2row = u2[u2.iloc[:, 0].str.startswith("local K2 cross-trade")].iloc[0]
    k2c1, k2c2 = k2row.iloc[1], k2row.iloc[2]
    baseB = base[base["model"] == "B"].set_index("scenario")
    ks = sorted(dfC2["extMult"].unique())
    pick = lambda sc, k: dfC2[(dfC2["scenario"] == sc) & (dfC2["extMult"] == k)].iloc[0]
    prevK = lambda k: max(x for x in ks if x < k)
    nextK = lambda k: min(x for x in ks if x > k)

    out = ["#### C-2 討論：外援價格何時讓決策轉換"]
    # 1. 漲價：第一次明顯減少外援
    upTxt, upK = [], set()
    for sc in ["S2", "S3"]:
        b = pick(sc, 1.0)
        d = dfC2[(dfC2["scenario"] == sc) & (dfC2["extMult"] > 1.0) & (dfC2["extPersonDays"] < b.extPersonDays)]
        if len(d):
            r = d.sort_values("extMult").iloc[0]
            upK.add(r.extMult)
            upTxt.append(f"{sc} 外援 {int(b.extPersonDays)} → {int(r.extPersonDays)} 人日、接駁 {int(b.trips)} → {int(r.trips)} 趟、"
                         f"加班 {int(b.otHours)} → {int(r.otHours)} 小時")
    if upTxt:
        kUp = min(upK)
        out.append(f"1. **漲價門檻（明顯減少叫車、改用加班）：k 介於 {prevK(kUp):g} 與 {kUp:g} 之間。** "
                   f"k = {kUp:g} 時，" + "；".join(upTxt) + "。"
                   f"C-1 的單位成本預測：外援做滿（下午 3 小時＋加班 4 小時）的每小時成本，在 k ≈ {kTier2:.2f} 時"
                   f"超過本場加班第 3–4 小時（{o2:.1f} 元），與求解結果一致。")
    # 2. 降價：外援用量達基準 2 倍以上
    dnTxt, dnK = [], set()
    for sc in ["S2", "S3"]:
        b = pick(sc, 1.0)
        d = dfC2[(dfC2["scenario"] == sc) & (dfC2["extMult"] < 1.0) & (dfC2["extPersonDays"] >= 2 * b.extPersonDays)]
        if len(d):
            r = d.sort_values("extMult").iloc[-1]
            dnK.add(r.extMult)
            dnTxt.append(f"{sc} 外援 {int(b.extPersonDays)} → {int(r.extPersonDays)} 人日"
                         f"（{r.extPersonDays / b.extPersonDays:.1f} 倍）、接駁 {int(r.trips)} 趟、加班降到 {int(r.otHours)} 小時")
    if dnTxt:
        kDn = max(dnK)
        out.append(f"2. **降價門檻（大量增加外援）：k 介於 {kDn:g} 與 {nextK(kDn):g} 之間。** "
                   f"k = {kDn:g} 時，" + "；".join(dnTxt) + "。")
    # 3. 高價區間
    hi = [k for k in ks if k > 1.0]
    flat = []
    for sc in ["S2", "S3"]:
        a, z = pick(sc, hi[0]), pick(sc, hi[-1])
        flat.append(f"{sc} {int(a.extPersonDays)} → {int(z.extPersonDays)} 人日")
    days = "、".join(f"{sc} 第 {int(pick(sc, 1.0).day)} 天" for sc in ["S2", "S3"])
    out.append(f"3. **k = {hi[0]:g}–{hi[-1]:g} 之間決策幾乎不變**：外援只從 " + "、".join(flat)
               + f"，成本隨 k 近乎直線上升。所有價格下的完工日都不變（{days}），變的只有外援與加班的組合。")
    # 4. 為何到最高價仍叫外援
    kMax = hi[-1]
    s2, s3 = pick("S2", kMax), pick("S3", kMax)
    daily = s2.localBase / s2.day
    out.append(f"4. **為什麼 k = {kMax:g} 仍會叫外援**：剩下的外援不是在替代一般加班，而是在避免更貴的成本。")
    dayGap = int(baseB.loc["S0", "day"] - s2.day)
    otExtra = s2.otCost - baseB.loc["S0", "otCost"]
    out.append(f"   - **S2：省下本場日薪。** 不叫外援（S0 的班表）要做到第 {int(baseB.loc['S0', 'day'])} 天，叫外援可在第 {int(s2.day)} 天完工，"
               f"少付 {dayGap} 天、{dayGap * daily:,.0f} 元的本場日薪。k = {kMax:g} 時 {int(s2.extPersonDays)} 人日外援花 {s2.extCost:,.0f} 元，"
               f"加班費多 {otExtra:,.0f} 元，仍淨省 {s2.savingVsNoExternal:,.0f} 元。")
    otSaved = baseB.loc["S1", "otCost"] - s3.otCost
    allK1 = abs(s3.extCost - s3.extPersonDays * ext * kMax) < 1
    out.append(f"   - **S3：避開昂貴的跨工種加班。** S3 與 S1 都在第 {int(s3.day)} 天完工，所以不是省天數；"
               f"{int(s3.extPersonDays)} 人日{'的 K1 ' if allK1 else ''}外援（{s3.extCost:,.0f} 元）換掉 {otSaved:,.0f} 元加班費，"
               f"平均每人日換掉 {otSaved / s3.extPersonDays:,.0f} 元，遠高於 K1 自己加班 7 小時的費用，代表被取代的是跨工種加班"
               f"（C-1 表 2：K2 跨工種加班每標準人時 {k2c1:.0f}–{k2c2:.0f} 元）。")
    stillExt = [sc for sc in ["S2", "S3"] if pick(sc, kMax).extPersonDays > 0]
    if stillExt:
        out.append(f"   - 測試上限 k = {kMax:g} 時 {'、'.join(stillExt)} 仍會叫外援，所以至少要超過 {kMax:g} 倍才會完全不叫外援。")
    # 5. 小結
    if upTxt and dnTxt:
        out.append(f"5. **小結（外援價格部分）**：決策對外援漲價非常敏感，只要漲約 {100 * (kTier2 - 1):.0f}–{100 * (kUp - 1):.0f}%"
                   f" 就會明顯減少叫車、改用加班；外援要降到約 {kDn:g}–{nextK(kDn):g} 倍才會大量增加。"
                   f"{hi[0]:g}–{kMax:g} 倍之間決策幾乎不變，剩下的少量外援是為了省一整天日薪（S2）或避開跨工種加班（S3）。"
                   f"加班費率變動的影響見下方 C-3。")
    facts = dict(ext=ext, fixedOt=fixedOt, o1=o1, o2=o2, kTier2=kTier2, kMax=kMax,
                 upTxt=upTxt, dnTxt=dnTxt, resid={sc: int(pick(sc, kMax).extPersonDays) for sc in ["S2", "S3"]})
    if upTxt:
        facts.update(kUp=kUp, kUpPrev=prevK(kUp))
    if dnTxt:
        facts.update(kDn=kDn, kDnNext=nextK(kDn),
                     dnDays={sc: int(pick(sc, kDn).extPersonDays) for sc in ["S2", "S3"]},
                     dnTrips={sc: int(pick(sc, kDn).trips) for sc in ["S2", "S3"]})
    return out, facts


def findingsC(results):
    dfC2 = readCsv(results, "C2_external_pay_sweep.csv")
    dfC3 = readCsv(results, "C3_overtime_rate_sweep.csv")
    out = ["#### C-2 外援日薪"]
    for sc in ["S2", "S3"]:
        d = dfC2[dfC2["scenario"] == sc].sort_values("extMult")
        b = d[d["extMult"] == 1.0].iloc[0]
        up, dn = d[d["extMult"] > 1.0], d[d["extMult"] < 1.0]
        drop, zero = up[up["extPersonDays"] < b.extPersonDays], up[up["extPersonDays"] == 0]
        more = dn[dn["extPersonDays"] > b.extPersonDays]
        seq = "、".join(f"{r.extMult:g}×：{int(r.extPersonDays)}" for r in d.itertuples())
        out.append(f"- **{sc}** 各價格下的外援人日：{seq}。"
                   + (f"k = {drop['extMult'].min():g} 時開始減少外援" if len(drop) else "k ≤ 5 內外援用量都沒減少")
                   + (f"；k = {zero['extMult'].min():g} 起完全不叫外援，成本等於不叫外援的上限" if len(zero)
                      else "；到 k = 5 仍會叫外援")
                   + (f"；外援變便宜時用量增加到 {int(dn['extPersonDays'].max())} 人日。" if len(more)
                      else "；外援變便宜時用量沒有增加。"))
    disc, F = c2Discussion(results)
    out += [""] + disc
    out += ["", "#### C-3 加班倍率"]
    for sc in SCEN:
        d = dfC3[dfC3["scenario"] == sc].sort_values("otScale")
        b = d[d["otScale"] == 1.0].iloc[0]
        later = d[d["day"] > b.day]
        seq = "；".join(f"×{r.otScale:g}：第 {int(r.day)} 天、加班 {int(r.otHours)} 小時、外援 {int(r.extPersonDays)} 人日"
                        for r in d.itertuples())
        out.append(f"- **{sc}**：{seq}。"
                   + (f"從 ×{later['otScale'].min():g} 起，延後到較晚的完工日反而比較省。" if len(later)
                      else "在測試範圍內完工日都沒有延後。"))
    out += ["", "#### 求解狀態", limitNote(dfC2, "C-2", "extMult"), limitNote(dfC3, "C-3", "otScale")]

    # ---------- 直接回答 Q1／Q2
    ms = sorted(dfC3["otScale"].unique())
    row3 = lambda sc, m: dfC3[(dfC3["scenario"] == sc) & (dfC3["otScale"] == m)].iloc[0]
    isLim = lambda r: str(r.L1).startswith("TIME_LIMIT")
    ans = ["**Q1：外援價格與加班費率都會讓決策轉換，門檻如下。**"]
    if "kUp" in F and "kDn" in F:
        ans.append(f"- **外援價格**：外援日薪乘以 k。k 介於 {F['kUpPrev']:g} 與 {F['kUp']:g} 之間（漲約 "
                   f"{100 * (F['kTier2'] - 1):.0f}–{100 * (F['kUp'] - 1):.0f}%）就減少外援、改用加班；降到 k 介於 "
                   f"{F['kDn']:g} 與 {F['kDnNext']:g} 之間才大量增加外援；{F['kUp']:g}–{F['kMax']:g} 倍之間決策幾乎不變"
                   f"（細節見 C-2 討論）。完工日在所有外援價格下都不變。")
    # 加班倍率：外援用量達基準 2 倍以上
    big = []
    for sc in ["S2", "S3"]:
        b = row3(sc, 1.0)
        hit = [m for m in ms if m > 1.0 and row3(sc, m).extPersonDays >= 2 * max(b.extPersonDays, 1)]
        if hit:
            r = row3(sc, hit[0])
            big.append((sc, hit[0], int(b.extPersonDays), int(r.extPersonDays), int(b.otHours), int(r.otHours),
                        int(r.day) == int(b.day)))
    if big:
        mB = min(x[1] for x in big)
        prevM = max(m for m in ms if m < mB)
        ans[0] = (f"**Q1：外援價格只要小幅上漲就會轉換；加班倍率要調高到約 {prevM:g}–{mB:g} 倍才會明顯改變決策"
                  f"（改叫外援，或延後完工）。**")
        ans.append(f"- **加班費率（可叫外援的 S2、S3）**：兩級加班倍率同乘 m，m 介於 {prevM:g} 與 {mB:g} 之間時改為大量叫外援（"
                   + "；".join(f"{sc} 外援 {a} → {z} 人日、加班 {oa} → {oz} 小時" for sc, _, a, z, oa, oz, _ in big)
                   + "）" + ("，完工日不變" if all(x[6] for x in big) else "") + "。")
    delays = []
    for sc in SCEN:
        b = row3(sc, 1.0)
        later = [m for m in ms if row3(sc, m).day > b.day]
        if later:
            r = row3(sc, later[0])
            delays.append((sc, later[0], int(b.day), int(r.day), isLim(r)))
    if delays:
        solid = [d for d in delays if not d[4]]
        shaky = [d for d in delays if d[4]]
        txt = "- **加班費率（延後完工）**：加班太貴時，多付一天本場日薪反而比較省，所以會延後完工："
        parts = []
        if solid:
            parts.append("、".join(f"{sc} 在 m = {m:g} 時從第 {d0} 天延到第 {d1} 天" for sc, m, d0, d1, _ in solid))
        if shaky:
            parts.append("、".join(f"{sc} 在 m = {m:g} 時延到第 {d1} 天" for sc, m, d0, d1, _ in shaky)
                         + "（這些點停在時間上限，僅供參考）")
        ans.append(txt + "；".join(parts) + "。"
                   + (f"S1 最先延後：它沒有外援可用，基準加班時數又最多（{int(row3('S1', 1.0).otHours)} 小時）。"
                      if solid and solid[0][0] == "S1" and row3("S1", 1.0).otHours == dfC3[dfC3["otScale"] == 1.0]["otHours"].max() else ""))
    ans.append("")
    ans.append(f"**Q2：外援只要比本場加班貴一點，就會明顯減少叫車；要降到約 {F['kDn']:g}–{F['kDnNext']:g} 倍才會大量增加。**"
               if "kUp" in F and "kDn" in F else "**Q2：**")
    if F["upTxt"] and "kUp" in F:
        ans.append(f"- **明顯減少叫車、改用加班**：k 介於 {F['kUpPrev']:g} 與 {F['kUp']:g} 之間（漲約 "
                   f"{100 * (F['kTier2'] - 1):.0f}–{100 * (F['kUp'] - 1):.0f}%）。k = {F['kUp']:g} 時，" + "；".join(F["upTxt"])
                   + f"。門檻和 C-1 預測的 k ≈ {F['kTier2']:.2f}（外援做滿比本場加班第 3–4 小時貴）一致。")
    if F["dnTxt"] and "kDn" in F:
        ans.append(f"- **大量增加外援**：k 介於 {F['kDn']:g} 與 {F['kDnNext']:g} 之間。k = {F['kDn']:g} 時外援增加到 "
                   + "、".join(f"{sc} {F['dnDays'][sc]} 人日（接駁 {F['dnTrips'][sc]} 趟）" for sc in ["S2", "S3"])
                   + "。")
    resid = "、".join(f"{sc} {v} 人日" for sc, v in F["resid"].items())
    ans.append(f"- **高價時仍保留少量外援**：到 k = {F['kMax']:g} 仍有 {resid}，用來省下一整天日薪（S2）或避開跨工種加班（S3）"
               + (f"；至少要超過 k = {F['kMax']:g} 才會完全不叫外援。" if any(F["resid"].values()) else "。"))
    return "\n".join(ans), "\n".join(out)


# ---------------------------------------------------------------- 問題（各主題的正式題目）與 PDF
TOPICS = [
    ("A", "主題 A：6 單元工期與成本權衡曲線（Pareto Front）", [
        "在基準結果中，S3 最短工期方案（Model A，212h，NT$773,059.20）只要多延後 2 小時變成最低成本方案"
        "（Model B，214h，NT$761,232.40），即可節省 NT$11,826.80。若將各情境（S0–S3）的完工時間從最短極限逐步放寬，"
        "工期與總成本之間的完整權衡曲線呈現什麼型態？",
        "每多壓縮 1 格時段、2 小時或 1 天完工，分別需要付出多少邊際趕工成本？哪一段工期壓縮的性價比最高、"
        "哪一段開始出現成本急遽攀升？"]),
    ("B", "主題 B：最壞情況壓力測試（Worst-Case Stress Test）", [
        "同時對「A6 鋼筋籠工時」與「跨工種支援工率」做了估計假設。若兩項不利情境同時發生（A6 工時大幅低估，"
        "且跨工種支援工率遠低於預期），6 單元全案是否仍能在合約 30 天上限內完工？",
        "在最壞情況下，各方案（S0–S3）的工期與成本排名是否會再次改變？整合方案（S3）相較於基準無應變方案（S0）"
        "與單一方案（S1/S2），是否仍具備足夠的抗變化能力與改善幅度？"]),
    ("C", "主題 C：薪資與費率結構敏感度（外援費用 vs 加班費率）", [
        "目前模型會在「加派外援（負擔半日薪資與接駁成本）」與「本場人員加班（負擔 1.33x / 1.66x 加班費）」之間進行權衡。"
        "若外援聘僱價格上漲或下降，或法定加班費率調高，最佳排程決策何時會轉換？",
        "外援費率變動到什麼門檻時，決策者會明顯減少叫車外援、改以加班吸收工時（或反過來大量增加外援）？"]),
]


def questionMd(qs):
    return "\n".join(f"- **Q{i}** {q}" for i, q in enumerate(qs, 1))


CSS = """
@page { size: A4; margin: 16mm 15mm 16mm 15mm; }
body { font-family: "Microsoft JhengHei", "Noto Sans TC", "PingFang TC", sans-serif; font-size: 10.2pt;
       line-height: 1.62; color: #191919; }
h1 { font-size: 18pt; margin: 0 0 4px 0; }
.sub { color: #666; font-size: 9pt; margin-bottom: 10px; }
.legend { border: 1px solid #ddd; border-radius: 6px; padding: 6px 12px; font-size: 9pt; color: #333; margin-bottom: 6px; }
.legend ul { margin: 2px 0; padding-left: 18px; }
h2 { font-size: 13.5pt; border-bottom: 2px solid #257de0; padding-bottom: 3px; margin: 18px 0 8px 0; }
h3 { font-size: 11pt; margin: 12px 0 4px 0; color: #1f5fa8; break-after: avoid; page-break-after: avoid; }
.ans, .q { break-inside: avoid; }
section + section { break-before: page; }
.q { background: #f4f7fb; border-left: 4px solid #257de0; padding: 4px 12px; margin-bottom: 8px; font-size: 9.6pt; }
.qhead { font-weight: bold; color: #1f5fa8; margin-top: 2px; }
.q ul { margin: 2px 0 4px 0; padding-left: 18px; }
.ans { background: #f2f9f4; border-left: 4px solid #2a9d5c; padding: 4px 12px; margin-bottom: 10px; }
.ahead { font-weight: bold; color: #1e7a46; margin-top: 2px; }
.ans ul { margin: 2px 0 6px 0; padding-left: 18px; }
h3.detail { font-size: 11.5pt; color: #444; border-bottom: 1px solid #ccc; padding-bottom: 2px; margin-top: 14px; }
ul { margin: 3px 0 6px 0; padding-left: 20px; }
li { margin: 2px 0; }
p { margin: 4px 0; }
"""


def buildHtml(topics):
    md = mistune.create_markdown(escape=False)
    body = []
    for title, q, a, f in topics:
        f = re.sub(r"(?m)^#### ", "### ", f)                    # 結論的小標題 -> h3
        qBox = f'<div class="q"><div class="qhead">問題</div>{md(q)}</div>'
        aBox = f'<div class="ans"><div class="ahead">回答</div>{md(a)}</div>'
        body.append(f'<section><h2>{title}</h2>{qBox}{aBox}<h3 class="detail">詳細結果</h3>'
                    f'<div class="f">{md(f)}</div></section>')
    return f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8"><title>主題 A–C 結論</title><style>{CSS}</style></head><body>
<h1>主題 A–C 結論</h1>
<div class="sub">資料來源：OR_Final_Project_Topics_ABC.ipynb（v5.5 模型、6 單元、合約期限第 {DEADLINE_DAYS} 天）。每個主題先直接回答題目，再列出支持回答的詳細結果；數字由各主題的結果表格自動整理而成。</div>
<div class="legend"><b>情境</b>（各情境都允許加班）
<ul><li><b>S0</b>：原工種、不叫外援</li><li><b>S1</b>：跨工種支援、不叫外援</li>
<li><b>S2</b>：原工種、可叫外援</li><li><b>S3</b>：跨工種支援＋外援</li></ul>
<b>模型 A</b>：先求最短工期，再求最低成本。<b>模型 B</b>：先求期限內最低成本，再求最短工期。</div>
{''.join(body)}
</body></html>"""


def findBrowser(given):
    if given:
        return Path(given)
    candidates = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                  r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                  r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                  r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"]
    for c in candidates:
        if Path(c).exists():
            return Path(c)
    for name in ("msedge", "microsoft-edge", "google-chrome", "chrome", "chromium"):
        w = shutil.which(name)
        if w:
            return Path(w)
    raise SystemExit("找不到 Edge 或 Chrome；請用 --browser 指定路徑。")


def killTree(proc):
    """結束瀏覽器以及它開出的所有子行程。"""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        proc.kill()


def printPdf(browser, html, pdf, attempts=3, waitSec=60):
    """用無頭瀏覽器把 HTML 印成 PDF。
    - 暫存檔放在系統暫存資料夾（純英文路徑；瀏覽器設定檔放在含中文的路徑下可能會卡住）。
    - 先印到暫存檔，成功才取代原本的 PDF。
    - 瀏覽器偶爾會沒印出檔案或卡住（例如記憶體吃緊時）：每次最多等 waitSec 秒，逾時就整組結束，最多重試 attempts 次。"""
    with tempfile.TemporaryDirectory(prefix="abc_pdf_", ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        page = tmp / "conclusions.html"
        page.write_text(html, encoding="utf-8")
        for k in range(1, attempts + 1):
            tmpPdf = tmp / f"conclusions_{k}.pdf"
            cmd = [str(browser), "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions",
                   f"--user-data-dir={tmp / f'profile_{k}'}", "--no-pdf-header-footer",
                   f"--print-to-pdf={tmpPdf}", page.as_uri()]
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                proc.wait(timeout=waitSec)
            except subprocess.TimeoutExpired:
                print(f"  第 {k} 次瀏覽器超過 {waitSec} 秒沒有結束，已強制關閉。")
            killTree(proc)                                   # 確保沒有殘留的瀏覽器行程
            if tmpPdf.exists() and tmpPdf.stat().st_size > 0:
                shutil.copyfile(tmpPdf, pdf)
                return
            print(f"  第 {k} 次沒有印出 PDF，重試中…")
            time.sleep(2)
    raise SystemExit("PDF 沒有產生：瀏覽器連續幾次都沒有印出檔案。可以關掉一些程式釋放記憶體後再試，或用 --browser 換成 Chrome。")


def main():
    ap = argparse.ArgumentParser(description="產生主題 A–C 的結論 PDF")
    ap.add_argument("--results", default=HERE / "results_topics_ABC", type=Path)
    ap.add_argument("--out", default=HERE / "Topics_ABC_conclusions.pdf", type=Path)
    ap.add_argument("--md", default=None, type=Path)
    ap.add_argument("--browser", default=None)
    args = ap.parse_args()

    finders = {"A": findingsA, "B": findingsB, "C": findingsC}
    topics = []
    for key, title, qs in TOPICS:
        ans, detail = finders[key](args.results)
        topics.append((title, questionMd(qs), ans, detail))
    if args.md:
        args.md.write_text("\n\n".join(f"## {t}\n\n### 問題\n\n{q}\n\n### 回答\n\n{a}\n\n### 詳細結果\n\n{f}"
                                       for t, q, a, f in topics), encoding="utf-8")
        print(f"[saved] {args.md}")
    out = args.out.resolve()
    printPdf(findBrowser(args.browser), buildHtml(topics), out)
    print(f"[saved] {out}")


if __name__ == "__main__":
    main()
