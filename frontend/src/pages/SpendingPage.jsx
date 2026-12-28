import { Box, Typography } from "@mui/material";
import { useTheme } from "@mui/material/styles";
import useMediaQuery from "@mui/material/useMediaQuery";
import { Link } from "react-router-dom";
import { formatMoney, formatSignedMoney } from "../formatMoney.js";
import { formatShortDate } from "../scheduledDisplay.js";
import { monthEndIso, monthStartIso } from "../projectionRange.js";
import { MonthControls, monthName as monthTitle, roundCardSx, ScreenHeader } from "../round4/chrome.jsx";
import { soFarFlow } from "../round4/pulse.js";
import { useBooks } from "../round4/useBooks.js";

const MIX_COLORS = [
  "var(--nmr-ink)",
  "var(--nmr-pos)",
  "var(--nmr-teal)",
  "var(--nmr-coral)",
  "var(--nmr-yellow)",
  "var(--nmr-pink)",
];

export default function SpendingPage() {
  const books = useBooks();
  const theme = useTheme();
  const desktop = useMediaQuery(theme.breakpoints.up("md"), { noSsr: true });
  const flow = soFarFlow({
    envelopes: books.envelopes,
    incomeActivity: books.incomeActivity,
    today: books.today,
  });
  const priorFlow = soFarFlow({
    envelopes: books.priorEnvelopes,
    incomeActivity: books.priorIncomeActivity,
    today: books.today,
  });
  const totals = flow;
  const mix = flow.mix;
  const priorMix = priorFlow.mix;
  const name = monthTitle(books.month);
  const priorName = monthTitle(books.prior);

  return (
    <Box data-testid="spending-page" sx={{ display: "grid", gap: 2 }}>
      <Box sx={{ display: "grid", gap: 1 }}>
        <ScreenHeader
          today={books.today}
          title={`Where it went · ${name}`}
          subtitle={`${formatShortDate(monthStartIso(books.month))}–${formatShortDate(monthEndIso(books.month))} so far · through today`}
        />
        <MonthControls month={books.month} onChange={books.setMonth} minMonth={books.account?.first_ledger_month} />
      </Box>
      <Box sx={{ display: "grid", gridTemplateColumns: { xs: "1fr", md: "repeat(3, 1fr)" }, gap: 1.5 }}>
        <Box sx={roundCardSx}>
          <Typography sx={{ color: "var(--nmr-muted)", fontSize: 11, letterSpacing: "0.06em", fontWeight: 700 }}>MONEY IN</Typography>
          <Typography sx={{ fontSize: 28, fontWeight: 700, color: "var(--nmr-income-text)" }}>{formatSignedMoney(totals.moneyIn)}</Typography>
          <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13 }}>Through today</Typography>
        </Box>
        <Box sx={roundCardSx}>
          <Typography sx={{ color: "var(--nmr-muted)", fontSize: 11, letterSpacing: "0.06em", fontWeight: 700 }}>MONEY OUT</Typography>
          <Typography sx={{ fontSize: 28, fontWeight: 700 }}>{formatMoney(Math.abs(totals.moneyOut))}</Typography>
          <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13 }}>Through today</Typography>
        </Box>
        <Box sx={roundCardSx}>
          <Typography sx={{ color: "var(--nmr-muted)", fontSize: 11, letterSpacing: "0.06em", fontWeight: 700 }}>NET</Typography>
          <Typography sx={{ fontSize: 28, fontWeight: 700, color: totals.net >= 0 ? "var(--nmr-income-text)" : "var(--nmr-ink)" }}>{formatSignedMoney(totals.net)}</Typography>
          <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13 }}>This month so far</Typography>
        </Box>
      </Box>
      <Box sx={roundCardSx}>
        <Typography sx={{ fontWeight: 700, mb: 1 }}>Spending mix</Typography>
        {mix.length ? (
          <Box sx={{ display: "flex", height: 14, borderRadius: "999px", overflow: "hidden" }}>
            {mix.map((row, index) => (
              <Box key={row.category} sx={{ width: `${row.share * 100}%`, bgcolor: MIX_COLORS[index % MIX_COLORS.length] }} />
            ))}
          </Box>
        ) : (
          <Typography sx={{ color: "var(--nmr-muted)" }}>No spending in the envelopes yet.</Typography>
        )}
        {mix.map((row, index) => (
          <Box key={row.category} sx={{ display: "grid", gridTemplateColumns: "1fr auto auto", gap: 2, alignItems: "center", py: 1.25, borderTop: "1px solid var(--nmr-border)" }}>
            <Box>
              <Box sx={{ display: "flex", alignItems: "center", gap: 1, mb: 0.75 }}>
                <Box sx={{ width: 10, height: 10, borderRadius: "50%", bgcolor: MIX_COLORS[index % MIX_COLORS.length] }} />
                <Typography>{row.category}</Typography>
              </Box>
              <Box sx={{ height: 6, borderRadius: "999px", bgcolor: "var(--nmr-flow-pill-bg)", overflow: "hidden" }}>
                <Box sx={{ width: `${Math.max(row.share * 100, 2)}%`, height: "100%", bgcolor: MIX_COLORS[index % MIX_COLORS.length] }} />
              </Box>
            </Box>
            <Typography sx={{ color: "var(--nmr-muted)" }}>{Math.round(row.share * 100)}%</Typography>
            <Typography sx={{ fontWeight: 700 }}>{formatMoney(row.spent)}</Typography>
          </Box>
        ))}
      </Box>
      <Box sx={{ ...roundCardSx, borderStyle: "dashed" }} data-testid="compared-last-month">
        <Typography sx={{ fontWeight: 700 }}>Compared with last month</Typography>
        {priorMix.length ? (
          <Typography sx={{ mt: 1 }}>
            {priorName} spending in envelopes was {formatMoney(priorMix[0].total)}.
          </Typography>
        ) : (
          <Typography sx={{ mt: 1, color: "var(--nmr-muted)" }}>No {priorName} data yet</Typography>
        )}
      </Box>
      <Box component={Link} to="/budget" sx={{ color: "var(--nmr-ink)", fontWeight: 700 }}>
        Open envelopes ›
      </Box>
    </Box>
  );
}
