import { useState } from "react";
import { Box, Button, Typography } from "@mui/material";
import { coverPresentation } from "../coverHonesty.js";
import { CategoryIcon } from "../icons.jsx";
import { NMR } from "../theme.js";

const ACCENT = {
  coral: NMR.coral,
  pink: NMR.pink,
};

function accentColor(accent) {
  return ACCENT[accent] ?? NMR.coral;
}

function IssueCard({ issue, readyToAssign, canWrite, onCover }) {
  const fill = accentColor(issue.accent);
  const color = issue.accent === "pink" ? "var(--nmr-link)" : "var(--nmr-expense-text)";
  const cover = canWrite
    ? coverPresentation({
        overage: issue.overage,
        readyToAssign,
        readyToAssignUse: issue.readyToAssignUse,
      })
    : null;
  return (
    <Box
      component="article"
      className="nmr-theme-paper"
      data-testid={`issue-card-${issue.category}`}
      sx={{
        flex: "0 0 calc(100% - 64px)",
        maxWidth: 520,
        scrollSnapAlign: "start",
        bgcolor: "var(--nmr-card-bg)",
        color: "var(--nmr-ink)",
        borderRadius: "16px",
        boxShadow: "0 8px 24px rgba(0, 9, 43, 0.06)",
        border: "1px solid rgba(0, 9, 43, 0.08)",
        p: 2,
        display: "grid",
        gap: 1,
        minHeight: 148,
      }}
    >
      <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
        <Box
          aria-hidden
          className="nmr-issue-accent"
          sx={{
            width: 3,
            height: 16,
            borderRadius: 999,
            bgcolor: NMR.pink,
            flexShrink: 0,
          }}
        />
        <Box className="nmr-icon" sx={{ color: "var(--nmr-ink)", display: "inline-flex" }}>
          <CategoryIcon category={issue.category} />
        </Box>
        <Typography sx={{ fontWeight: 600, fontSize: 14, lineHeight: "20px" }}>
          {issue.category}
        </Typography>
      </Box>
      <Typography
        data-testid={`issue-overage-${issue.category}`}
        sx={{
          color,
          fontWeight: 700,
          fontSize: 32,
          lineHeight: "40px",
          fontVariantNumeric: "tabular-nums",
        }}
      >
        {issue.overageLabel}
      </Typography>
      <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13, lineHeight: "18px" }}>
        {issue.why}
      </Typography>
      <Box
        aria-hidden
        sx={{
          mt: 0.5,
          mx: -2,
          px: 2,
          overflow: "hidden",
        }}
      >
        <Box
          data-testid={`issue-bar-track-${issue.category}`}
          sx={{
            height: 8,
            borderRadius: 999,
            bgcolor: "var(--nmr-raised)",
            overflow: "visible",
          }}
        >
          <Box
            data-testid={`issue-bar-fill-${issue.category}`}
            sx={{
              width: `${Math.max(0, issue.fill ?? 0)}%`,
              height: "100%",
              borderRadius: 999,
              backgroundColor: fill,
            }}
          />
        </Box>
      </Box>
      {cover ? (
        <Box sx={{ display: "grid", gap: 0.75, justifyItems: "start", mt: 0.5 }}>
          <Button
            className="nmr-secondary-button"
            variant="outlined"
            size="small"
            disabled={!cover.enabled}
            title={cover.hint || undefined}
            onClick={() => onCover?.(issue)}
            sx={
              cover.enabled
                ? {
                    borderColor: NMR.ink,
                    color: "var(--nmr-ink)",
                    "&:hover": { borderColor: NMR.ink, bgcolor: "var(--nmr-raised)" },
                  }
                : undefined
            }
          >
            {cover.label}
          </Button>
          {cover.hint ? (
            <Typography
              data-testid={`issue-cover-hint-${issue.category}`}
              sx={{ color: "var(--nmr-muted)", fontSize: 13, lineHeight: "18px", bgcolor: "var(--nmr-raised)", borderRadius: 1, px: 1, py: 0.5 }}
            >
              {cover.hint}
            </Typography>
          ) : null}
        </Box>
      ) : null}
    </Box>
  );
}

export default function IssuesStrip({
  issues = [],
  heading = "This month",
  readyToAssign,
  canWrite = false,
  onCover,
}) {
  const [active, setActive] = useState(0);
  if (issues.length === 0) {
    return null;
  }

  function onScroll(event) {
    const scroller = event.currentTarget;
    const card = scroller.firstElementChild;
    if (!card) {
      return;
    }
    const gap = 12;
    const width = card.getBoundingClientRect().width + gap;
    const index = Math.round(scroller.scrollLeft / width);
    setActive(Math.max(0, Math.min(issues.length - 1, index)));
  }

  return (
    <Box data-testid="this-month" sx={{ display: "grid", gap: 1.25 }}>
      <Box
        sx={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "baseline",
          gap: 2,
        }}
      >
        <Typography
          component="h2"
          sx={{ color: "var(--nmr-muted)", fontSize: 15, fontWeight: 600, lineHeight: "20px" }}
        >
          {heading}
        </Typography>
        {issues.length > 1 ? (
          <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13, lineHeight: "18px" }}>
            swipe →
          </Typography>
        ) : null}
      </Box>
      <Box
        data-testid="this-month-scroller"
        onScroll={onScroll}
        sx={{
          display: "flex",
          gap: 1.5,
          overflowX: "auto",
          scrollSnapType: "x mandatory",
          WebkitOverflowScrolling: "touch",
          pb: 0.5,
          mx: { xs: -0.5, sm: 0 },
          px: { xs: 0.5, sm: 0 },
          scrollbarWidth: "none",
          "&::-webkit-scrollbar": { display: "none" },
        }}
      >
        {issues.map((issue) => (
          <IssueCard
            key={issue.id}
            issue={issue}
            readyToAssign={readyToAssign}
            canWrite={canWrite}
            onCover={onCover}
          />
        ))}
      </Box>
      {issues.length > 1 ? (
        <Box
          data-testid="this-month-dots"
          sx={{ display: "flex", gap: 0.75, pl: 0.5 }}
          aria-hidden
        >
          {issues.map((issue, index) => (
            <Box
              key={issue.id}
              sx={{
                width: 6,
                height: 6,
                borderRadius: "50%",
                bgcolor: index === active ? NMR.ink : "rgba(0, 9, 43, 0.22)",
              }}
            />
          ))}
        </Box>
      ) : null}
    </Box>
  );
}
