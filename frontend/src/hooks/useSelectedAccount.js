import { useCallback, useMemo, useState } from "react";
import useSWR from "swr";
import { swrAuthFetcher } from "../utils/apiClient.js";

export const ACCOUNT_STORAGE_KEY = "nmr.accountId";

export function useSelectedAccount() {
  const { data, error, isLoading } = useSWR("/api/accounts", swrAuthFetcher);
  const accounts = useMemo(() => data?.accounts || [], [data]);
  const [storedId, setStoredId] = useState(() => sessionStorage.getItem(ACCOUNT_STORAGE_KEY) || "");

  const account = useMemo(() => {
    if (!accounts.length) {
      return null;
    }
    const chosen = accounts.find((item) => String(item.id) === String(storedId));
    if (chosen) {
      return chosen;
    }
    const checking = accounts
      .filter((item) => item.type === "checking")
      .sort((left, right) => Number(left.id) - Number(right.id));
    return checking[0] || accounts[0];
  }, [accounts, storedId]);

  const setAccountId = useCallback((id) => {
    const next = String(id);
    sessionStorage.setItem(ACCOUNT_STORAGE_KEY, next);
    setStoredId(next);
  }, []);

  return { accounts, account, setAccountId, isLoading, error };
}
