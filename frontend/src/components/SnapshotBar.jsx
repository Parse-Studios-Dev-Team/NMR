import { Box, Typography } from "@mui/material";

export default function SnapshotBar({ lastSyncedLabel, cta, ctaEnabled, onCta }) {
  if (!lastSyncedLabel && !cta) {
    return null;
  }
  return (
    <Box
      data-testid="snapshot-bar"
      sx={{
        display: "flex",
        justifyContent: "space-between",
        alignItems: "center",
        gap: 2,
        flexWrap: "wrap",
      }}
    >
      <Typography data-testid="last-synced" sx={{ color: "var(--nmr-muted)", fontSize: 13, lineHeight: "18px" }}>
        {lastSyncedLabel}
      </Typography>
      {cta ? (
        <Box
          component="button"
          type="button"
          data-testid="snapshot-cta"
          disabled={!ctaEnabled}
          onClick={onCta}
          sx={{
            border: 0,
            bgcolor: "transparent",
            fontFamily: "inherit",
            fontSize: 13,
            lineHeight: "18px",
            fontWeight: 600,
            color: ctaEnabled ? "var(--nmr-link)" : "var(--nmr-muted)",
            cursor: ctaEnabled ? "pointer" : "default",
            p: 0,
          }}
        >
          {cta}
        </Box>
      ) : null}
    </Box>
  );
}
