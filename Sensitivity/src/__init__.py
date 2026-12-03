# v5.5 連續壁排程求解套件公開介面

from .paramsV55 import (
    trades, localCap, extCap, monthlyWage, wageRate, otBaseWage,
    otRate1Cents, otRate2Cents, extPayCents, localDailyPayCents, localDailyPay,
    effOrig, effCross, scenarioConfig, scenarioLattice, pkgDemand,
    kSeat, kPanel, subcontractDur, vbMap, expectedV55Hours, proposalRefCost,
    buildInstance, buildBlockCalendar, getEff, verifyBaseParams, buildWageDf,
)
from .cpmV55 import computeCpmBaseline, buildCpmDf
from .verifierV55 import (
    disaggregateToWorkers, verifySolution,
    buildSummaryDf, buildPanelAuditDf, buildPeakDayRosterDf,
)
from .solverV55 import computeWindowBounds, solveMilp, runScenarioSuite
from .sensitivityV55 import (
    buildCustomCrossEff, extractSensitivityRows,
    runA6Sensitivity, runCrossEffSensitivity,
)

__all__ = [
    "trades", "localCap", "extCap", "monthlyWage", "wageRate", "otBaseWage",
    "otRate1Cents", "otRate2Cents", "extPayCents", "localDailyPayCents", "localDailyPay",
    "effOrig", "effCross", "scenarioConfig", "scenarioLattice", "pkgDemand",
    "kSeat", "kPanel", "subcontractDur", "vbMap", "expectedV55Hours", "proposalRefCost",
    "buildInstance", "buildBlockCalendar", "getEff", "verifyBaseParams", "buildWageDf",
    "computeCpmBaseline", "buildCpmDf",
    "disaggregateToWorkers", "verifySolution",
    "buildSummaryDf", "buildPanelAuditDf", "buildPeakDayRosterDf",
    "computeWindowBounds", "solveMilp", "runScenarioSuite",
    "buildCustomCrossEff", "extractSensitivityRows",
    "runA6Sensitivity", "runCrossEffSensitivity",
]
