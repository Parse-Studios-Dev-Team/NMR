import { Box, Typography } from "@mui/material";
import { availableStatusChips } from "../availableStatus.js";
import { KpiAmount } from "../kpiMoney.jsx";
import { ClockIcon, WalletIcon } from "../icons.jsx";
import { heroMoneySx } from "../theme.js";

function chipColors(accent) {
  switch (accent) {
    case "teal":
      return { bgcolor: "rgba(10, 168, 168, 0.12)", color: "var(--nmr-teal-text)" };
    case "ink":
      return { bgcolor: "rgba(0, 9, 43, 0.06)", color: "var(--nmr-ink)" };
    case "muted":
      return { bgcolor: "rgba(107, 115, 133, 0.12)", color: "var(--nmr-muted)" };
    default: {
      const unexpected = accent;
      throw new Error(`Unknown available chip accent: ${unexpected}`);
    }
  }
}

function StatusChip({ chip }) {
  const colors = chipColors(chip.accent);
  return (
    <Box
      className={chip.accent === "teal" ? "nmr-status-chip" : "nmr-secondary-chip"}
      data-testid={`available-chip-${chip.id}`}
      sx={{
        display: "inline-flex",
        alignItems: "center",
        gap: 0.75,
        px: 1.25,
        py: 0.5,
        borderRadius: 99,
        fontSize: 13,
        lineHeight: "18px",
        fontWeight: 600,
        ...colors,
      }}
    >
      {chip.id === "spendable" ? <ClockIcon size={14} /> : null}
      {chip.label}
    </Box>
  );
}

export default function AvailableBlock({ available }) {
  const chips = availableStatusChips(available);
  return (
    <>
      <Box
        className="nmr-glyph"
        data-testid="available-wallet"
        sx={{
          width: 40,
          height: 40,
          borderRadius: "50%",
          bgcolor: "rgba(10, 168, 168, 0.12)",
          color: "var(--nmr-teal-text)",
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        <WalletIcon />
      </Box>
      <Typography data-testid="available" className="nmr-hero-money nmr-kpi-total" sx={heroMoneySx}>
        {available == null ? "—" : <KpiAmount value={available} />}
      </Typography>
      <Typography variant="caption" component="p" data-testid="available-hint">
        Spendable cash in this account right now
      </Typography>
      {chips.length ? (
        <Box
          data-testid="available-chips"
          sx={{ display: "flex", flexWrap: "wrap", gap: 1, mt: 0.5 }}
        >
          {chips.map((chip) => (
            <StatusChip key={chip.id} chip={chip} />
          ))}
        </Box>
      ) : null}
    </>
  );
}
