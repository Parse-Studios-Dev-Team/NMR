import { useState } from "react";
import useSWR from "swr";
import { useSelectedAccount } from "../hooks/useSelectedAccount.js";
import { useSelectedMonth } from "../hooks/useSelectedMonth.js";
import {
  readRunwayRange,
  RUNWAY_RANGE_KEY,
  runwayRangeById,
  runwayWindow,
  todayIso,
} from "../projectionRange.js";
import { swrAuthFetcher } from "../utils/apiClient.js";
import { booksMonthWindow, paydayDates, previousMonthKey, projectionProcessingEntries, throughPaydayWindow, windowPayday } from "./pulse.js";

export const HORIZON_DAYS = 45;

export function useBooks({ span = "month" } = {}) {
  const selected = useSelectedAccount();
  const { account } = selected;
  const requestedToday = todayIso();
  const [month, setMonth] = useSelectedMonth({ minMonth: account?.first_ledger_month || null });
  const prior = previousMonthKey(month);
  const monthWindow = booksMonthWindow(month);
  const [runwayRangeId, setRunwayRangeId] = useState(() => readRunwayRange());
  const runwayRange = runwayRangeById(runwayRangeId);
  const chartWindow = runwayWindow(requestedToday, month, runwayRange.id);
  const id = account?.id;
  function setRunwayRange(rangeId) {
    const next = runwayRangeById(rangeId).id;
    sessionStorage.setItem(RUNWAY_RANGE_KEY, next);
    setRunwayRangeId(next);
  }
  const { data: balance } = useSWR(id ? `/api/accounts/${id}/balance` : null, swrAuthFetcher);
  const { data: runway } = useSWR(
    id ? `/api/runway?account_id=${id}&horizon_days=${HORIZON_DAYS}&step=week` : null,
    swrAuthFetcher,
  );
  const paydayHorizon = runwayRange.id === "payday"
    ? windowPayday(chartWindow.from, paydayDates([], runway?.payday?.next_payday, runway?.payday_dates))
    : null;
  const effectiveChartWindow = paydayHorizon && paydayHorizon > chartWindow.from
    ? { from: chartWindow.from, to: paydayHorizon }
    : chartWindow;
  const shown = span === "runway"
    ? effectiveChartWindow
    : span === "through-payday"
      ? throughPaydayWindow(month, requestedToday, HORIZON_DAYS)
      : monthWindow;
  const { data: projection } = useSWR(
    id
      ? `/api/projection?account_id=${id}&from=${shown.from}&to=${shown.to}&today=${requestedToday}`
      : null,
    swrAuthFetcher,
  );
  const { data: scheduledData } = useSWR(id ? `/api/scheduled?account_id=${id}` : null, swrAuthFetcher);
  const { data: envelopes } = useSWR(
    id ? `/api/envelopes?account_id=${id}&month=${month}` : null,
    swrAuthFetcher,
  );
  const { data: priorEnvelopes } = useSWR(
    id ? `/api/envelopes?account_id=${id}&month=${prior}` : null,
    swrAuthFetcher,
  );
  const { data: debtsData } = useSWR("/api/debts?view=active", swrAuthFetcher);
  return {
    ...selected,
    today: projection?.today || requestedToday,
    month,
    setMonth,
    prior,
    balance,
    runway,
    projection,
    history: projection?.history || [],
    upcoming: projection?.upcoming || [],
    overdue: projection?.overdue || [],
    points: projection?.points || [],
    chartPoints: span === "runway" ? projection?.points || [] : [],
    runwayRange,
    setRunwayRange,
    scheduled: scheduledData?.scheduled || [],
    envelopes: envelopes?.envelopes || [],
    priorEnvelopes: priorEnvelopes?.envelopes || [],
    incomeActivity: envelopes?.income_activity || [],
    priorIncomeActivity: priorEnvelopes?.income_activity || [],
    debts: debtsData?.debts || [],
    processingEntries: projectionProcessingEntries(projection?.processing || []),
  };
}
