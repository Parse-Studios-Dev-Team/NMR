import { Box, Typography } from "@mui/material";
import { NMR } from "../theme.js";

export default function HonestyStrip({ honesty }) {
  if (!honesty) {
    return null;
  }
  return (
    <Box
      data-testid="honesty-chip"
      sx={
        honesty.kind === "unstarted"
          ? {
              justifySelf: "start",
              px: 1.5,
              py: 0.75,
              borderRadius: 999,
              backgroundColor: "rgba(0, 9, 43, 0.04)",
              border: "1px dashed rgba(0, 9, 43, 0.16)",
            }
          : {
              px: 1.5,
              py: 1.25,
              borderRadius: 1,
              backgroundColor: NMR.paper,
              borderBottom: `3px solid ${NMR.yellow}`,
            }
      }
    >
      <Typography
        variant="body2"
        sx={{
          color: "var(--nmr-ink)",
          fontWeight: honesty.kind === "unstarted" ? 500 : 600,
          lineHeight: 1.5,
        }}
      >
        {honesty.text}
      </Typography>
    </Box>
  );
}
