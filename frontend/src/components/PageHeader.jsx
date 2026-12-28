import { Box, Typography } from "@mui/material";
import MonthStepper from "./MonthStepper.jsx";
import AccountSwitcher from "./AccountSwitcher.jsx";
import { screenDateLabel } from "../round4/chrome.jsx";
import { currentMonthKey } from "../selectedMonth.js";

export default function PageHeader({
  title,
  variant = "plain",
  subtitle,
  today,
  month,
  onMonth,
  minMonth,
  accounts,
  account,
  onAccount,
  action,
  stepperTestId = "books-month-stepper",
  labelTestId = "books-month",
}) {
  const showAccount = Boolean(account && onAccount);
  const current = month && month === currentMonthKey();
  return (
    <Box
      className={`nmr-page-header nmr-page-header--${variant}`}
      data-testid="page-header"
      data-variant={variant}
      sx={{
        display: "flex",
        flexDirection: { xs: "column", md: "row" },
        flexWrap: "wrap",
        alignItems: { md: "flex-end" },
        justifyContent: "space-between",
        gap: 2,
        mb: 2,
      }}
    >
      <Box sx={{ minWidth: 0 }}>
        {variant === "date" && today ? (
          <Typography data-testid="page-header-date" sx={{ color: "var(--nmr-muted)", fontSize: 13, lineHeight: "18px" }}>
            {screenDateLabel(today)}
          </Typography>
        ) : null}
        <Typography
          component="h1"
          className="nmr-page-title"
          sx={{
            fontFamily: "var(--nmr-round-font)",
            fontSize: { xs: 26, md: 28 },
            lineHeight: 1.15,
            fontWeight: 700,
            color: "var(--nmr-ink)",
            m: 0,
          }}
        >
          {title}
        </Typography>
        {subtitle ? (
          <Typography sx={{ color: "var(--nmr-muted)", fontSize: 14, lineHeight: "20px", mt: 0.25 }}>{subtitle}</Typography>
        ) : null}
      </Box>
      <Box
        sx={{
          display: "flex",
          flexDirection: { xs: "column", md: "row" },
          flexWrap: "wrap",
          alignItems: { xs: "stretch", md: "center" },
          gap: 1.25,
          width: { xs: "100%", md: "auto" },
          minWidth: 0,
          maxWidth: "100%",
        }}
      >
        {variant === "date" && month && onMonth ? (
          <Box sx={{ display: "flex", alignItems: "center", gap: 0.75, minHeight: 44 }}>
            <MonthStepper month={month} onChange={onMonth} minMonth={minMonth} testId={stepperTestId} labelTestId={labelTestId} />
            <Box
              component="button"
              type="button"
              className="nmr-today"
              disabled={current}
              onClick={() => onMonth(currentMonthKey())}
              sx={{
                height: 44,
                px: 1.75,
                borderRadius: "12px",
                border: "1px solid var(--nmr-disabled-border)",
                bgcolor: "var(--nmr-surface)",
                color: "var(--nmr-ink)",
                fontWeight: 600,
                fontSize: 14,
                fontFamily: "inherit",
                cursor: current ? "default" : "pointer",
              }}
            >
              Today
            </Box>
          </Box>
        ) : null}
        {showAccount ? <AccountSwitcher accounts={accounts} account={account} onChange={onAccount} /> : null}
        {action}
      </Box>
    </Box>
  );
}
