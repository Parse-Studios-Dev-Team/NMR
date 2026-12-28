import { useEffect, useState } from "react";
import { Box, Typography } from "@mui/material";
import { DownloadSimple, Warning } from "@phosphor-icons/react";
import { Link } from "react-router-dom";
import { formatFriendlyDate } from "../leftoverCaptions.js";
import { todayIso } from "../projectionRange.js";
import api from "../utils/apiClient.js";
import { PayeeMark, roundCardSx } from "./chrome.jsx";
import { cashBalancePresentation, debtBalancePresentation, rosterCounts } from "./pulse.js";

function debtKind(type) {
  return type === "credit_card" ? "credit_card" : "loan";
}

function BalanceLine({ line }) {
  return (
    <Box sx={{ display: "flex", gap: 1.5, alignItems: "flex-start", py: 1.25, borderTop: "1px solid var(--nmr-border)" }}>
      <PayeeMark name={line.name} />
      <Box sx={{ flex: "1 1 120px", minWidth: 0 }}>
        <Typography sx={{ fontWeight: 700 }}>{line.name}</Typography>
        <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13 }}>{line.meta}</Typography>
      </Box>
      <Box sx={{ flex: "1 1 150px", minWidth: 0, textAlign: "right" }}>
        <Typography data-testid={`roster-${line.id}`} sx={{ fontWeight: 700 }}>
          {line.label}
        </Typography>
        {line.imported ? (
          <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13 }}>{formatFriendlyDate(todayIso())}</Typography>
        ) : null}
        {line.belowFloor ? (
          <Box component="span" sx={{ display: "inline-flex", alignItems: "center", gap: 0.5, mt: 0.5, px: 1, py: 0.25, borderRadius: "999px", bgcolor: "var(--nmr-floor-span)", color: "var(--nmr-over-chip-text)", fontSize: 11, fontWeight: 700 }}>
            <Warning size={12} weight="fill" /> Below floor
          </Box>
        ) : null}
        {!line.imported && !line.pending ? (
          <Box
            component="button"
            type="button"
            onClick={() => document.getElementById("books")?.scrollIntoView({ block: "start" })}
            sx={{ display: "inline-flex", alignItems: "center", justifyContent: "center", gap: 0.5, mt: 0.5, px: 1.25, py: 0.4, maxWidth: "100%", borderRadius: "999px", border: "1px solid var(--nmr-disabled-border)", bgcolor: "transparent", color: "var(--nmr-ink)", fontSize: 12, fontWeight: 600, lineHeight: 1.3, textAlign: "left", cursor: "pointer" }}
          >
            <DownloadSimple size={14} /> Import a statement to see balance
          </Box>
        ) : null}
      </Box>
    </Box>
  );
}

export default function AccountRoster({ accounts }) {
  const [cash, setCash] = useState([]);
  const [debts, setDebts] = useState([]);
  const [floor, setFloor] = useState(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all(
      accounts.map(async (account) => {
        const response = await api.get(`/api/accounts/${account.id}/balance`);
        const presentation = cashBalancePresentation(account, response.data);
        return {
          id: `account-${account.id}`,
          name: account.name,
          kind: account.type || "checking",
          meta: account.type === "checking" ? "Bank account" : (account.type || "Cash"),
          available: Number(response.data?.available),
          ...presentation,
        };
      }),
    ).then((rows) => {
      if (!cancelled) {
        setCash(rows);
      }
    }).catch(() => {
      if (!cancelled) {
        setCash([]);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [accounts]);

  useEffect(() => {
    let cancelled = false;
    api.get("/api/floor/policy").then((response) => {
      if (!cancelled) {
        setFloor(Number(response.data?.cash_floor));
      }
    }).catch(() => {
      if (!cancelled) {
        setFloor(null);
      }
    });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    api.get("/api/debts", { params: { view: "active" } }).then((response) => {
      if (cancelled) {
        return;
      }
      const rows = (response.data?.debts || []).map((debt) => {
        const presentation = debtBalancePresentation(debt);
        return {
          id: `debt-${debt.id}`,
          name: debt.name,
          kind: debtKind(debt.type),
          meta: debt.type === "credit_card" ? "Credit card" : "Loan",
          ...presentation,
        };
      });
      setDebts(rows);
    }).catch(() => {
      if (!cancelled) {
        setDebts([]);
      }
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const cashLines = cash.map((line) => ({
    ...line,
    belowFloor: line.imported && Number.isFinite(floor) && Number.isFinite(line.available) && line.available < floor,
  }));
  const lines = [...cashLines, ...debts];
  const counts = rosterCounts(lines.filter((line) => !line.pending));
  const known = cashLines.find((line) => line.imported);
  const cards = debts.filter((line) => line.kind === "credit_card");
  const loans = debts.filter((line) => line.kind === "loan");
  const missingBits = [
    counts.cards ? `${counts.cards} credit card${counts.cards === 1 ? "" : "s"}` : null,
    counts.loans ? `${counts.loans} loan${counts.loans === 1 ? "" : "s"}` : null,
  ].filter(Boolean);

  return (
    <Box data-testid="account-roster" sx={{ display: "grid", gap: 2 }}>
      <Typography sx={{ color: "var(--nmr-muted)" }}>
        Balances from your data only, nothing estimated.
      </Typography>
      <Box sx={{ ...roundCardSx, p: 0, display: "grid", gridTemplateColumns: { xs: "1fr", md: "1.4fr 1fr" }, overflow: "hidden" }}>
        <Box sx={{ p: 2 }}>
          <Typography sx={{ color: "var(--nmr-muted)", fontSize: 11, letterSpacing: "0.06em", fontWeight: 700, textTransform: "uppercase" }}>
            {known ? `${known.name} · known balance` : "Known balance"}
          </Typography>
          <Typography sx={{ fontSize: 32, fontWeight: 700, mt: 0.5 }}>{known ? known.label : "—"}</Typography>
          <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13 }}>
            {counts.total
              ? `As of ${formatFriendlyDate(todayIso())} · ${counts.known} of ${counts.total} accounts ${counts.known === 1 ? "has" : "have"} a balance`
              : "No accounts yet"}
          </Typography>
        </Box>
        <Box sx={{ p: 2, borderTop: { xs: "1px solid var(--nmr-border)", md: 0 }, borderLeft: { md: "1px solid var(--nmr-border)" } }}>
          <Typography sx={{ color: "var(--nmr-muted)", fontSize: 11, letterSpacing: "0.06em", fontWeight: 700, textTransform: "uppercase" }}>Not imported yet</Typography>
          <Typography sx={{ fontSize: 28, fontWeight: 700, mt: 0.5 }}>
            {counts.missing ? `${counts.missing} account${counts.missing === 1 ? "" : "s"}` : "None"}
          </Typography>
          <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13 }}>{missingBits.join(" · ") || "Every balance shown is from your books."}</Typography>
        </Box>
      </Box>
      <Box sx={roundCardSx}>
        <Typography sx={{ fontWeight: 700 }}>Cash</Typography>
        {cashLines.length ? cashLines.map((line) => <BalanceLine key={line.id} line={line} />) : (
          <Typography sx={{ color: "var(--nmr-muted)", mt: 1 }}>No cash accounts.</Typography>
        )}
      </Box>
      <Box sx={roundCardSx}>
        <Typography sx={{ fontWeight: 700 }}>Credit cards</Typography>
        {cards.length ? cards.map((line) => <BalanceLine key={line.id} line={line} />) : (
          <Typography sx={{ color: "var(--nmr-muted)", mt: 1 }}>No credit cards.</Typography>
        )}
      </Box>
      <Box sx={roundCardSx}>
        <Typography sx={{ fontWeight: 700 }}>Loans</Typography>
        {loans.length ? loans.map((line) => <BalanceLine key={line.id} line={line} />) : (
          <Typography sx={{ color: "var(--nmr-muted)", mt: 1 }}>No loans.</Typography>
        )}
      </Box>
      <Box component={Link} to="/ledger" sx={{ color: "var(--nmr-ink)", fontWeight: 700 }}>
        Open the register ›
      </Box>
    </Box>
  );
}
