import { useState } from "react";
import { Box, Card, Typography } from "@mui/material";
import { formatMoney } from "../formatMoney.js";
import { ArrowUpIcon } from "../icons.jsx";
import { NMR, rowAmountSx } from "../theme.js";
import { activityByStatus, activityTotal } from "./EnvelopeCard.jsx";

function formatOccurredOn(iso) {
  const parsed = new Date(`${iso}T00:00:00`);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return parsed.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

function LedgerLine({ row, pending = false }) {
  return (
    <Box
      sx={{
        display: "grid",
        gridTemplateColumns: "minmax(0, 1fr) auto",
        gap: 1,
        alignItems: "start",
        py: 1,
        borderBottom: "1px solid rgba(0, 9, 43, 0.08)",
        "&:last-of-type": { borderBottom: 0 },
      }}
    >
      <Box sx={{ minWidth: 0 }}>
        <Typography
          sx={{
            fontWeight: 600,
            minWidth: 0,
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
          }}
        >
          {row.payee || "Income"}
        </Typography>
        <Typography variant="caption" sx={{ color: "var(--nmr-muted)" }}>
          {formatOccurredOn(row.occurred_on)}
          {pending ? " · pending" : ""}
        </Typography>
      </Box>
      <Box sx={{ textAlign: "right" }}>
        <Typography className="nmr-row-amount" sx={{ ...rowAmountSx, fontWeight: 600, color: "var(--nmr-teal-text)" }}>
          {formatMoney(row.amount)}
        </Typography>
        {pending ? (
          <Typography variant="caption" sx={{ fontStyle: "italic", color: "var(--nmr-muted)", display: "block" }}>
            pending
          </Typography>
        ) : null}
      </Box>
    </Box>
  );
}

export default function IncomeActivityCard({ income, activity = [] }) {
  const [open, setOpen] = useState(false);
  const rows = activity || [];
  const cleared = activityByStatus(rows, "cleared");
  const pending = activityByStatus(rows, "planned");

  return (
    <Box sx={{ display: "grid", gap: 1.25 }}>
      <Typography variant="overline">Income</Typography>
      <Card className="nmr-theme-paper" data-testid="income-activity" sx={{ borderLeft: `4px solid ${NMR.teal}` }}>
        <Box
          role="button"
          tabIndex={0}
          aria-expanded={open}
          onClick={() => setOpen((current) => !current)}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              setOpen((current) => !current);
            }
          }}
          sx={{
            display: "grid",
            gap: 1,
            width: "100%",
            textAlign: "left",
            border: 0,
            bgcolor: "transparent",
            color: "inherit",
            cursor: "pointer",
            font: "inherit",
            p: 2,
          }}
        >
          <Box
            sx={{
              display: "grid",
              gap: 1,
              gridTemplateColumns: "minmax(0, 1fr) auto auto",
              alignItems: "center",
            }}
          >
            <Box sx={{ display: "flex", alignItems: "center", gap: 1, minWidth: 0 }}>
              <Box className="nmr-icon" sx={{ color: "var(--nmr-teal-text)", display: "inline-flex" }}>
                <ArrowUpIcon />
              </Box>
              <Typography variant="h6" sx={{ fontSize: 14, lineHeight: "20px", fontWeight: 600 }}>
                Income
              </Typography>
            </Box>
            <Typography className="nmr-row-amount" sx={{ ...rowAmountSx, color: "var(--nmr-teal-text)", fontWeight: 600 }}>
              {formatMoney(income)}
            </Typography>
            <Typography aria-hidden sx={{ color: "var(--nmr-muted)", fontSize: 18, lineHeight: 1 }}>
              {open ? "▾" : "▸"}
            </Typography>
          </Box>
        </Box>
        {open ? (
          <Box sx={{ display: "grid", gap: 1.5, px: 2, pb: 2 }}>
            {cleared.length === 0 && pending.length === 0 ? (
              <Typography variant="caption" sx={{ color: "var(--nmr-muted)" }}>
                No income this month
              </Typography>
            ) : null}
            {cleared.length > 0 ? (
              <Box data-testid="income-activity-cleared" sx={{ display: "grid" }}>
                <Typography variant="overline">Cleared this month</Typography>
                {cleared.map((row, index) => (
                  <LedgerLine key={`${row.occurred_on}-${row.payee}-${index}`} row={row} />
                ))}
                <Typography variant="caption" component="p" sx={{ fontStyle: "italic", color: "var(--nmr-muted)", mt: 0.5 }}>
                  Cash in · cleared only · sum {formatMoney(activityTotal(cleared))}
                </Typography>
              </Box>
            ) : null}
            {pending.length > 0 ? (
              <Box
                data-testid="income-activity-pending"
                sx={{
                  display: "grid",
                  borderTop: cleared.length > 0 ? "1px solid rgba(0, 9, 43, 0.12)" : 0,
                  pt: cleared.length > 0 ? 0.5 : 0,
                  mt: cleared.length > 0 ? 0.5 : 0,
                }}
              >
                {pending.map((row, index) => (
                  <LedgerLine key={`${row.occurred_on}-${row.payee}-${index}`} row={row} pending />
                ))}
              </Box>
            ) : null}
          </Box>
        ) : null}
      </Card>
    </Box>
  );
}
