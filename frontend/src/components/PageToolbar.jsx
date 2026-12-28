import { Box, Typography } from "@mui/material";
import { DRAWER_HAIRLINE } from "./Drawer.jsx";
import { NMR, pageTitleSx } from "../theme.js";

export function ToolbarButton({ variant = "primary", children, type = "button", sx, ...props }) {
  const primary = variant === "primary";
  const paper = variant === "paper";
  return (
    <Box
      component="button"
      type={type}
      {...props}
      className={[paper ? "nmr-toolbar-paper" : null, paper || primary ? null : "nmr-toolbar-outline", props.className].filter(Boolean).join(" ") || undefined}
      sx={{
        height: paper ? "auto" : 34,
        px: paper ? 0 : "14px",
        pb: paper ? "2px" : undefined,
        fontWeight: 600,
        fontSize: 14,
        fontFamily: "inherit",
        lineHeight: "20px",
        cursor: "pointer",
        bgcolor: paper ? "rgba(0, 0, 0, 0)" : primary ? "var(--nmr-btn-bg)" : NMR.surface,
        color: paper ? "var(--nmr-ink)" : primary ? "var(--nmr-btn-text)" : "var(--nmr-ink)",
        border: paper ? 0 : primary ? "1px solid var(--nmr-btn-bg)" : `1px solid ${DRAWER_HAIRLINE}`,
        borderBottom: paper ? `1px solid ${NMR.ink}` : undefined,
        borderRadius: paper ? 0 : "10px",
        "&:disabled": { opacity: 0.45, cursor: "not-allowed" },
        ...sx,
      }}
    >
      {children}
    </Box>
  );
}

export default function PageToolbar({ title, component = "h1", variant = "h5", actions }) {
  return (
    <Box
      data-testid="page-toolbar"
      sx={{
        display: "flex",
        justifyContent: "space-between",
        alignItems: "center",
        gap: 2,
        flexWrap: "wrap",
      }}
    >
      <Typography
        variant={variant}
        component={component}
        className={component === "h1" ? "nmr-page-title" : undefined}
        sx={component === "h1" ? pageTitleSx : undefined}
      >
        {title}
      </Typography>
      {actions ? (
        <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>{actions}</Box>
      ) : null}
    </Box>
  );
}
