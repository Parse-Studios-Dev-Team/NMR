import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  clampMonthKey,
  coerceMonthKey,
  currentMonthKey,
  readStoredMonth,
  resolveSelectedMonth,
  writeMonthSearch,
  writeStoredMonth,
} from "../selectedMonth.js";

export function useSelectedMonth({ persistSearch = false, minMonth = null } = {}) {
  const [searchParams, setSearchParams] = useSearchParams();
  const [rawMonth, setMonthState] = useState(() => {
    const initial = resolveSelectedMonth({
      search: searchParams,
      stored: readStoredMonth(),
    });
    writeStoredMonth(initial);
    return initial;
  });
  const month = clampMonthKey(rawMonth, minMonth);

  useEffect(() => {
    const fromUrl = coerceMonthKey(searchParams.get("month"), null);
    if (!fromUrl) {
      return;
    }
    const next = clampMonthKey(fromUrl, minMonth);
    if (next !== month) {
      setMonthState(next);
      writeStoredMonth(next);
    }
  }, [month, minMonth, searchParams]);

  useEffect(() => {
    if (month !== rawMonth) {
      setMonthState(month);
      writeStoredMonth(month);
    }
  }, [month, rawMonth]);

  useEffect(() => {
    if (!persistSearch || searchParams.get("month") === month) {
      return;
    }
    setSearchParams((current) => writeMonthSearch(current, month), { replace: true });
  }, [month, persistSearch, searchParams, setSearchParams]);

  function setMonth(next) {
    const proposed = typeof next === "function" ? next(month) : next;
    const coerced = coerceMonthKey(proposed, month || currentMonthKey());
    const clamped = clampMonthKey(coerced, minMonth);
    setMonthState(clamped);
    writeStoredMonth(clamped);
    if (persistSearch) {
      setSearchParams((current) => writeMonthSearch(current, clamped), { replace: true });
    }
  }

  return [month, setMonth];
}
