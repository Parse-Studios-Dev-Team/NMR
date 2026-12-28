import { Box, Typography } from "@mui/material";
import { CloudSlashIcon, WarningIcon } from "../icons.jsx";
import { NMR } from "../theme.js";

export default function ConnectionBanner({ banner }) {
  if (!banner) {
    return null;
  }
  const offline = banner.kind === "offline";
  return (
    <Box
      data-testid="connection-banner"
      role="status"
      sx={{
        display: "flex",
        alignItems: "center",
        gap: 1,
        px: 1.5,
        py: 1,
        borderRadius: "10px",
        bgcolor: offline ? NMR.paper : "rgba(224, 74, 50, 0.08)",
        border: offline ? `1px solid ${NMR.ink}14` : `1px solid ${NMR.coral}33`,
        boxShadow: offline ? `inset 0 3px 0 ${NMR.yellow}` : "none",
        color: "var(--nmr-ink)",
      }}
    >
      <Box className="nmr-icon" sx={{ color: offline ? NMR.ink : NMR.coral, display: "inline-flex" }}>
        {offline ? <CloudSlashIcon /> : <WarningIcon />}
      </Box>
      <Typography sx={{ fontSize: 13, lineHeight: "18px", fontWeight: 600 }}>{banner.text}</Typography>
    </Box>
  );
}
