import { useState } from "react";
import { Box, Stack, TextField, Typography } from "@mui/material";
import useSWR from "swr";
import AccountSelect from "../components/AccountSelect.jsx";
import PageToolbar from "../components/PageToolbar.jsx";
import { formatMoney } from "../formatMoney.js";
import { formatFriendlyDate } from "../leftoverCaptions.js";
import { useSelectedAccount } from "../hooks/useSelectedAccount.js";
import { swrAuthFetcher } from "../utils/apiClient.js";

const LABEL_COLOR = {
  CALM: "var(--nmr-teal-text)",
  TIGHT: "var(--nmr-ink)",
  SHORT: "var(--nmr-low-text)",
};

function moneyOrDash(value) {
  if (value == null || value === "") {
    return "—";
  }
  return formatMoney(value);
}

export default function RunwayPage() {
  const { accounts, account, setAccountId, isLoading } = useSelectedAccount();
  const [horizonDays, setHorizonDays] = useState(90);
  const [step, setStep] = useState("week");
  const [goalDate, setGoalDate] = useState("");
  const horizon = Number(horizonDays);
  const horizonReady = Number.isInteger(horizon) && horizon >= 1 && horizon <= 365;
  const goalQuery = goalDate ? `&goal_date=${goalDate}` : "";
  const { data, error } = useSWR(
    account && horizonReady
      ? `/api/runway?account_id=${account.id}&horizon_days=${horizon}&step=${step}${goalQuery}`
      : null,
    swrAuthFetcher,
  );

  return (
    <Stack spacing={2.5} data-testid="runway-page">
      <PageToolbar title="Runway" />
      <Stack direction={{ xs: "column", sm: "row" }} spacing={1.5} alignItems={{ sm: "center" }}>
        <AccountSelect accounts={accounts} account={account} onChange={setAccountId} />
        <TextField
          label="Horizon (days)"
          type="number"
          size="small"
          value={horizonDays}
          onChange={(event) => setHorizonDays(event.target.value)}
          inputProps={{ min: 1, max: 365, "data-testid": "runway-horizon" }}
          sx={{ width: { xs: "100%", sm: 160 } }}
        />
        <TextField
          label="Step"
          select
          size="small"
          SelectProps={{ native: true }}
          value={step}
          onChange={(event) => setStep(event.target.value)}
          sx={{ width: { xs: "100%", sm: 160 } }}
        >
          <option value="week">Week</option>
          <option value="pay_period">Pay period</option>
        </TextField>
        <TextField
          label="Survive until"
          type="date"
          size="small"
          value={goalDate}
          onChange={(event) => setGoalDate(event.target.value)}
          InputLabelProps={{ shrink: true }}
          inputProps={{ "data-testid": "runway-goal" }}
          sx={{ width: { xs: "100%", sm: 180 } }}
        />
      </Stack>
      {isLoading ? <Typography color="var(--nmr-muted)">Loading accounts…</Typography> : null}
      {error ? (
        <Typography color="var(--nmr-low-text)" role="alert">
          The runway could not be loaded.
        </Typography>
      ) : null}
      {data ? (
        <>
          {data.goal ? <GoalGap goal={data.goal} /> : null}
          <RunwayAlerts alerts={data.alerts || []} />
          <RunwayLevers runway={data} />
          <RunwayWalk runway={data} />
        </>
      ) : null}
    </Stack>
  );
}

export function GoalGap({ goal }) {
  return (
    <Box
      data-testid="runway-goal-gap"
      sx={{
        display: "grid",
        gridTemplateColumns: { xs: "1fr", sm: "1fr 1fr" },
        gap: 1.5,
      }}
    >
      <Figure label="Gap to close" value={moneyOrDash(goal.total_gap)} testId="runway-total-gap" />
      <Figure
        label="Peak gap"
        value={
          goal.peak_gap_date
            ? `${moneyOrDash(goal.peak_gap)} · ${formatFriendlyDate(goal.peak_gap_date)}`
            : "Above the floor"
        }
        testId="runway-peak-gap"
      />
    </Box>
  );
}

export function RunwayAlerts({ alerts }) {
  if (!alerts.length) {
    return null;
  }
  return (
    <Stack spacing={1} data-testid="runway-alerts">
      {alerts.map((alert) => (
        <Box
          key={alert.id}
          data-testid={`runway-alert-${alert.id}`}
          role="status"
          sx={{
            px: 1.5,
            py: 1.25,
            borderRadius: "10px",
            bgcolor: "var(--nmr-cream)",
            borderLeft: "4px solid var(--nmr-yellow)",
          }}
        >
          <Typography sx={{ fontWeight: 700 }}>{alertTitle(alert.id)}</Typography>
          <Typography>{alertCopy(alert)}</Typography>
        </Box>
      ))}
    </Stack>
  );
}

function alertTitle(id) {
  if (id === "envelopes_spent") {
    return "Envelopes are spent";
  }
  if (id === "essentials_underfunded") {
    return "Essentials are underfunded";
  }
  if (id === "rta_held_for_rent") {
    return "Next rent is still ahead";
  }
  if (id === "shortfall_month") {
    return "A shortfall month is ahead";
  }
  return id;
}

function alertCopy(alert) {
  if (alert.id === "envelopes_spent") {
    const days = alert.days_left;
    const pays = alert.paychecks_left;
    return `${days} ${days === 1 ? "day" : "days"} and ${pays} ${pays === 1 ? "paycheck" : "paychecks"} left.`;
  }
  if (alert.id === "essentials_underfunded") {
    return (alert.categories || [])
      .map((row) => `${row.category} is short ${moneyOrDash(row.gap)} versus the trailing average.`)
      .join(" ");
  }
  if (alert.id === "rta_held_for_rent") {
    return `Ready to assign is ${moneyOrDash(alert.ready_to_assign)}. Next rent is ${moneyOrDash(alert.next_rent)}.`;
  }
  if (alert.id === "shortfall_month") {
    return `${alert.month} low ${moneyOrDash(alert.low)}. ${alert.short_months} short ${
      alert.short_months === 1 ? "month" : "months"
    } in this horizon.`;
  }
  return "";
}

export function RunwayLevers({ runway }) {
  const months = runway.months || [];
  const levers = runway.levers || [];
  if (!months.length && !levers.length) {
    return null;
  }
  return (
    <Stack spacing={1.5} data-testid="runway-levers">
      {months.length ? (
        <Box>
          <Typography sx={{ fontWeight: 700, mb: 0.5 }}>Shortfall by month</Typography>
          <Box component="ul" sx={{ listStyle: "none", m: 0, p: 0, display: "grid", gap: 0.5 }}>
            {months.map((row) => (
              <Box component="li" key={row.month} data-testid="runway-month">
                {row.month} · low {moneyOrDash(row.low)} · short {moneyOrDash(row.shortfall)}
              </Box>
            ))}
          </Box>
        </Box>
      ) : null}
      {levers.length ? (
        <Box>
          <Typography sx={{ fontWeight: 700 }}>Levers, ranked by dollars</Typography>
          <Typography sx={{ color: "var(--nmr-muted)", mb: 0.5 }}>
            Suggestions only. Nothing is changed.
          </Typography>
          <Box component="ol" sx={{ m: 0, pl: 2.5, display: "grid", gap: 0.5 }}>
            {levers.map((row) => (
              <Box component="li" key={`${row.kind}:${row.payee}`} data-testid="runway-lever">
                {row.payee} · {moneyOrDash(row.impact)} · {row.note}
              </Box>
            ))}
          </Box>
        </Box>
      ) : null}
    </Stack>
  );
}

export function RunwayWalk({ runway }) {
  const below = runway.first_below_floor;
  const low = runway.payday?.next_dip ?? runway.low_point;
  const floorLabel = moneyOrDash(runway.cash_floor);
  return (
    <Stack spacing={2.5}>
      <Box
        sx={{
          display: "grid",
          gridTemplateColumns: { xs: "1fr", sm: "1fr 1fr 1fr" },
          gap: 1.5,
        }}
      >
        <Figure label="Starting" value={moneyOrDash(runway.starting_balance)} testId="runway-starting" />
        <Figure
          label={`First below ${floorLabel}`}
          value={
            below
              ? `${moneyOrDash(below.projected)} · ${formatFriendlyDate(below.date)}`
              : "Stays above the floor"
          }
          testId="runway-first-below"
        />
        <Figure
          label={runway.payday?.next_dip ? "Next dip" : "Low point"}
          value={low ? `${moneyOrDash(low.projected)} · ${formatFriendlyDate(low.date)}` : "—"}
          testId="runway-low-point"
        />
      </Box>
      {runway.payday ? (
        <Typography data-testid="ok-until-payday" sx={{ color: "var(--nmr-muted)" }}>
          {runway.payday.ok_until_payday ? "Above the cash floor until payday" : "Short before payday"}
        </Typography>
      ) : null}
      <Box component="ul" sx={{ listStyle: "none", m: 0, p: 0, display: "grid", gap: 1 }}>
        {(runway.periods || []).map((period) => (
          <Box
            component="li"
            key={`${period.start}:${period.end}`}
            data-testid="runway-period"
            data-label={period.label}
            sx={{
              display: "grid",
              gridTemplateColumns: { xs: "1fr auto", sm: "1.4fr 1fr 1fr auto" },
              gap: 1,
              alignItems: "baseline",
              px: 1.5,
              py: 1.25,
              bgcolor: "var(--nmr-card-bg)",
              border: "1px solid var(--nmr-card-hairline)",
              borderRadius: "10px",
            }}
          >
            <Typography sx={{ fontWeight: 600 }}>
              {formatFriendlyDate(period.start)} – {formatFriendlyDate(period.end)}
            </Typography>
            <Typography sx={{ color: "var(--nmr-muted)" }}>End {moneyOrDash(period.projected)}</Typography>
            <Typography>Low {moneyOrDash(period.low)}</Typography>
            <Typography sx={{ fontWeight: 700, color: LABEL_COLOR[period.label] || "inherit" }}>
              {period.label}
            </Typography>
          </Box>
        ))}
      </Box>
      {runway.variable_spend?.length ? (
        <Box>
          <Typography sx={{ fontWeight: 700, mb: 0.5 }}>Trailing weekly spend</Typography>
          {runway.variable_spend.map((row) => (
            <Typography key={row.category} data-testid="runway-variable">
              {row.category} {moneyOrDash(row.weekly_average)} / week
            </Typography>
          ))}
        </Box>
      ) : null}
    </Stack>
  );
}

function Figure({ label, value, testId }) {
  return (
    <Box data-testid={testId} sx={{ p: 1.5, bgcolor: "var(--nmr-cream)", borderRadius: "10px" }}>
      <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13 }}>{label}</Typography>
      <Typography sx={{ fontWeight: 700, fontSize: 20 }}>{value}</Typography>
    </Box>
  );
}
