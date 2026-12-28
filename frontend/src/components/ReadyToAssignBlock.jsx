import { Box, Typography } from "@mui/material";
import { formatMoney } from "../formatMoney.js";
import { KpiAmount } from "../kpiMoney.jsx";
import { CheckIcon } from "../icons.jsx";
import { NMR, heroMoneySx } from "../theme.js";

export function isReadyToAssignBalanced(readyToAssign) {
  return readyToAssign != null && Number(readyToAssign) === 0;
}

export function isReadyToAssignOverassigned(readyToAssign) {
  return readyToAssign != null && Number(readyToAssign) < 0;
}

export default function ReadyToAssignBlock({
  readyToAssign,
  unassignedHint,
  overassignedHint = "Over-assigned · covering overspend",
  formatUnassigned = formatMoney,
}) {
  if (isReadyToAssignBalanced(readyToAssign)) {
    return (
      <>
        <Box
          data-testid="rta-balanced-check"
          sx={{
            width: 40,
            height: 40,
            borderRadius: "50%",
            bgcolor: NMR.yellow,
            color: "var(--pill-ink)",
            display: "inline-flex",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          <CheckIcon />
        </Box>
        <Typography data-testid="rta" className="nmr-hero-money nmr-kpi-total" sx={heroMoneySx}>
          All assigned
        </Typography>
        <Typography variant="caption" component="p" data-testid="rta-hint">
          Nothing left to place this month.
        </Typography>
        <Box
          data-testid="rta-balanced-chip"
          sx={{
            display: "inline-flex",
            alignItems: "center",
            gap: 0.75,
            mt: 0.5,
            px: 1.25,
            py: 0.5,
            borderRadius: 99,
            bgcolor: "rgba(10, 168, 168, 0.12)",
            color: "var(--nmr-teal-text)",
            fontSize: 13,
            lineHeight: "18px",
            fontWeight: 600,
          }}
        >
          <CheckIcon size={14} />
          Balanced · $0 to assign
        </Box>
      </>
    );
  }

  return (
    <>
      <Typography
        data-testid="rta"
        className={`nmr-hero-money nmr-kpi-total${isReadyToAssignOverassigned(readyToAssign) ? " nmr-amount--expense" : ""}`}
        sx={{
          ...heroMoneySx,
          color: isReadyToAssignOverassigned(readyToAssign) ? "var(--nmr-expense-text)" : "var(--nmr-ink)",
        }}
      >
        {readyToAssign == null ? "—" : <KpiAmount formatted={formatUnassigned(readyToAssign)} />}
      </Typography>
      <Typography variant="caption" component="p" data-testid="rta-hint">
        {isReadyToAssignOverassigned(readyToAssign) ? overassignedHint : unassignedHint}
      </Typography>
    </>
  );
}
