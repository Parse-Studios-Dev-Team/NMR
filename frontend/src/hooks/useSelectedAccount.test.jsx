import { renderHook, waitFor } from "@testing-library/react";
import { SWRConfig } from "swr";
import { http, HttpResponse } from "msw";
import { server } from "../test/server.js";
import { ACCOUNT_STORAGE_KEY, useSelectedAccount } from "./useSelectedAccount.js";

function Wrapper({ children }) {
  return <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>{children}</SWRConfig>;
}

test("default account picks the first checking account over savings", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [
          { id: 2, name: "Personal Savings", type: "savings", active: true },
          { id: 20, name: "Joint Checking", type: "checking", active: true },
          { id: 12, name: "Checking", type: "checking", active: true },
        ],
      }),
    ),
  );

  const { result } = renderHook(() => useSelectedAccount(), { wrapper: Wrapper });

  await waitFor(() => expect(result.current.account?.id).toBe(12));
  expect(result.current.account.name).toBe("Checking");
});

test("a stored account choice beats the checking default", async () => {
  sessionStorage.setItem(ACCOUNT_STORAGE_KEY, "2");
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [
          { id: 2, name: "Personal Savings", type: "savings", active: true },
          { id: 12, name: "Checking", type: "checking", active: true },
        ],
      }),
    ),
  );

  const { result } = renderHook(() => useSelectedAccount(), { wrapper: Wrapper });

  await waitFor(() => expect(result.current.account?.name).toBe("Personal Savings"));
});
