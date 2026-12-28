import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import useSWR, { useSWRConfig } from "swr";
import { useSelectedAccount } from "../hooks/useSelectedAccount.js";
import { useSelectedMonth } from "../hooks/useSelectedMonth.js";
import { addUtcDays, todayIso } from "../projectionRange.js";
import {
  DEFAULT_CASH_FLOOR,
  buildRunwaySeries,
  formatCashFloor,
  formatExactMoney,
  formatIsoWeekday,
  formatWholeMoney,
  wiScenarioKey,
} from "../runwayMath.js";
import api, { swrAuthFetcher } from "../utils/apiClient.js";

const RunwayContext = createContext(null);

export function formatWhatIfLabel(scenario, bills = []) {
  const dayName = (d) => {
    if (d === 0) return "Today";
    if (d === 1) return "Tomorrow";
    return `Day ${d}`;
  };
  if (scenario.type === "purchase") {
    return `Buy ${formatWholeMoney(scenario.amt)} at ${scenario.who} · ${dayName(scenario.day)}`;
  }
  if (scenario.type === "transfer") {
    return `${scenario.dir === "toSavings" ? "Move" : "Pull"} ${formatWholeMoney(scenario.amt)} ${scenario.dir === "toSavings" ? "Checking → Savings" : "Savings → Checking"} · ${dayName(scenario.day)}`;
  }
  if (scenario.type === "income") {
    return `+${formatWholeMoney(scenario.amt)} ${scenario.label} · ${dayName(scenario.day)}`;
  }
  if (scenario.type === "debt") {
    return `Extra ${formatWholeMoney(scenario.amt)} to ${scenario.who} · ${dayName(scenario.day)}`;
  }
  if (scenario.type === "bill") {
    const bill = bills.find((item) => item.id === scenario.billId);
    const name = bill?.name || scenario.billName || "Bill";
    if (scenario.mode === "early") {
      return `${name} paid early (today)`;
    }
    const shift = Number(scenario.shift || 0);
    return `${name} ${shift > 0 ? `${shift} day${shift > 1 ? "s" : ""} later` : `${-shift} day${shift < -1 ? "s" : ""} earlier`}`;
  }
  return "Scenario";
}

export function formatWhatIfSigned(scenario) {
  if (scenario.type === "bill") {
    return "";
  }
  const neg =
    scenario.type === "purchase"
    || scenario.type === "debt"
    || (scenario.type === "transfer" && scenario.dir === "toSavings");
  return `${neg ? "\u2212" : "+"}${formatWholeMoney(scenario.amt)}`;
}

export function verdictSentence(low, floor) {
  if (!low) {
    return "Add a statement or schedule to see your runway.";
  }
  const f = formatCashFloor(floor);
  if (low.bal >= floor) {
    return `Stays ${formatExactMoney(low.bal - floor)} above your ${f} floor`;
  }
  return `Dips ${formatExactMoney(floor - low.bal)} below your ${f} floor on ${formatIsoWeekday(low.date)}`;
}

export function RunwayProvider({ children }) {
  const { mutate } = useSWRConfig();
  const selected = useSelectedAccount();
  const { accounts, account, setAccountId } = selected;
  const [month, setMonth] = useSelectedMonth({ minMonth: account?.first_ledger_month || null });
  const [horizon, setHorizon] = useState(14);
  const [whatIfScenarios, setWhatIfScenarios] = useState([]);
  const [whatIfDraft, setWhatIfDraft] = useState(null);
  const [committedKey, setCommittedKey] = useState(null);
  const [previewPaidIds, setPreviewPaidIds] = useState(() => new Set());
  const [activeDrawer, setActiveDrawer] = useState(null);
  const [toastMessage, setToastMessage] = useState("");
  const toastTimerRef = useRef(null);
  const wiSeqRef = useRef(0);

  const requestedToday = todayIso();
  const id = account?.id ?? null;
  const fetchDays = Math.max(horizon, 45);
  const toIso = addUtcDays(requestedToday, fetchDays);

  const { data: balance } = useSWR(id ? `/api/accounts/${id}/balance` : null, swrAuthFetcher);
  const { data: floorPolicy, mutate: mutateFloorPolicy } = useSWR("/api/floor/policy", swrAuthFetcher);
  const { data: runwayData } = useSWR(
    id ? `/api/runway?account_id=${id}&horizon_days=${Math.max(horizon, 45)}&step=week` : null,
    swrAuthFetcher,
  );
  const { data: projection } = useSWR(
    id ? `/api/projection?account_id=${id}&from=${requestedToday}&to=${toIso}&today=${requestedToday}` : null,
    swrAuthFetcher,
  );
  const { data: scheduledData } = useSWR(id ? `/api/scheduled?account_id=${id}` : null, swrAuthFetcher);
  const { data: debtsData } = useSWR("/api/debts?view=active", swrAuthFetcher);

  const cashFloor = useMemo(() => {
    const raw = floorPolicy?.cash_floor ?? runwayData?.cash_floor;
    if (raw == null || raw === "") {
      return DEFAULT_CASH_FLOOR;
    }
    const parsed = Number(raw);
    return Number.isFinite(parsed) ? parsed : DEFAULT_CASH_FLOOR;
  }, [floorPolicy?.cash_floor, runwayData?.cash_floor]);

  const today = projection?.today || requestedToday;
  const runwayModel = useMemo(
    () =>
      buildRunwaySeries({
        points: projection?.points || [],
        upcoming: projection?.upcoming || [],
        projectedOccurrences: projection?.projected_occurrences || [],
        today,
        horizonDays: horizon,
        available: balance?.available != null ? Number(balance.available) : null,
        paydayDates: [
          ...(runwayData?.payday?.next_payday ? [runwayData.payday.next_payday] : []),
          ...(runwayData?.payday_dates || []),
        ],
        floor: cashFloor,
        whatIfScenarios,
        whatIfDraft,
        committedKey,
        previewPaidIds,
      }),
    [
      projection?.points,
      projection?.upcoming,
      projection?.projected_occurrences,
      today,
      horizon,
      balance?.available,
      runwayData?.payday?.next_payday,
      runwayData?.payday_dates,
      cashFloor,
      whatIfScenarios,
      whatIfDraft,
      committedKey,
      previewPaidIds,
    ],
  );

  useEffect(() => {
    if (typeof document !== "undefined") {
      document.body.dataset.state = runwayModel.state;
    }
  }, [runwayModel.state]);

  const showToast = useCallback((message) => {
    setToastMessage(message);
    window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => {
      setToastMessage("");
    }, 2800);
  }, []);

  const refreshAll = useCallback(async () => {
    await mutate(() => true);
  }, [mutate]);

  const addWhatIf = useCallback((scenario) => {
    wiSeqRef.current += 1;
    const next = { ...scenario, id: `w${wiSeqRef.current}` };
    const key = wiScenarioKey(next);
    setCommittedKey(key);
    setWhatIfScenarios((current) => {
      if (next.type === "bill") {
        return current
          .filter((item) => !(item.type === "bill" && item.billId === next.billId))
          .concat([next]);
      }
      return current.concat([next]);
    });
  }, []);

  const removeWhatIf = useCallback((scenarioId) => {
    setWhatIfScenarios((current) => current.filter((item) => item.id !== scenarioId));
  }, []);

  const resetWhatIf = useCallback(() => {
    setWhatIfScenarios([]);
    setWhatIfDraft(null);
    setCommittedKey(null);
  }, []);

  const togglePreviewPaid = useCallback((billId) => {
    setPreviewPaidIds((current) => {
      const next = new Set(current);
      if (next.has(billId)) {
        next.delete(billId);
      } else {
        next.add(billId);
      }
      return next;
    });
  }, []);

  const saveCashFloor = useCallback(
    async (value) => {
      const amount = Math.max(0, Number(value) || DEFAULT_CASH_FLOOR);
      const body = {
        emergency_floor: floorPolicy?.emergency_floor ?? "1000.00",
        checking_threshold: floorPolicy?.checking_threshold ?? "1500.00",
        sweep_step: floorPolicy?.sweep_step ?? "500.00",
        opening_amount: floorPolicy?.opening_amount ?? "50.00",
        opening_on: floorPolicy?.opening_on ?? "2026-10-01",
        cash_floor: amount.toFixed(2),
      };
      const response = await api.put("/api/floor/policy", body);
      await mutateFloorPolicy(response.data, { revalidate: false });
      await mutate((key) => typeof key === "string" && (key.startsWith("/api/runway") || key.startsWith("/api/floor")));
      return response.data;
    },
    [floorPolicy, mutate, mutateFloorPolicy],
  );

  const openDrawer = useCallback((drawerSpec) => {
    setActiveDrawer(drawerSpec);
  }, []);

  const closeDrawer = useCallback(() => {
    setActiveDrawer(null);
    setWhatIfDraft(null);
    setCommittedKey(null);
  }, []);

  const setWhatIfDraftSafe = useCallback((next) => {
    setWhatIfDraft((prev) => {
      if (wiScenarioKey(prev) === wiScenarioKey(next)) {
        return prev;
      }
      return next;
    });
  }, []);

  const value = useMemo(
    () => ({
      accounts,
      account,
      setAccountId,
      isLoading: selected.isLoading,
      error: selected.error,
      month,
      setMonth,
      today,
      horizon,
      setHorizon,
      balance,
      floorPolicy,
      cashFloor,
      saveCashFloor,
      runwayData,
      projection,
      scheduled: scheduledData?.scheduled || [],
      debts: debtsData?.debts || [],
      runwayModel,
      whatIfScenarios,
      addWhatIf,
      removeWhatIf,
      resetWhatIf,
      whatIfDraft,
      setWhatIfDraft: setWhatIfDraftSafe,
      committedKey,
      setCommittedKey,
      previewPaidIds,
      togglePreviewPaid,
      activeDrawer,
      openDrawer,
      closeDrawer,
      toastMessage,
      showToast,
      refreshAll,
    }),
    [
      accounts,
      account,
      setAccountId,
      selected.isLoading,
      selected.error,
      month,
      setMonth,
      today,
      horizon,
      balance,
      floorPolicy,
      cashFloor,
      saveCashFloor,
      runwayData,
      projection,
      scheduledData?.scheduled,
      debtsData?.debts,
      runwayModel,
      whatIfScenarios,
      addWhatIf,
      removeWhatIf,
      resetWhatIf,
      whatIfDraft,
      committedKey,
      previewPaidIds,
      togglePreviewPaid,
      activeDrawer,
      openDrawer,
      closeDrawer,
      toastMessage,
      showToast,
      refreshAll,
    ],
  );

  return <RunwayContext.Provider value={value}>{children}</RunwayContext.Provider>;
}

export function useRunway() {
  return useContext(RunwayContext);
}

export function EnsureRunwayProvider({ children }) {
  const existing = useContext(RunwayContext);
  if (existing) {
    return children;
  }
  return <RunwayProvider>{children}</RunwayProvider>;
}
