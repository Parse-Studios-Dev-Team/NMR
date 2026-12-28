import { Box } from "@mui/material";
import { CaretLeftIcon, CaretRightIcon } from "../icons.jsx";
import { canStepPrevMonth, formatMonthLabel, shiftMonthKey } from "../selectedMonth.js";

export default function MonthStepper({
  month,
  onChange,
  minMonth,
  testId = "budget-month-stepper",
  labelTestId = "budget-month",
}) {
  const canPrev = canStepPrevMonth(month, minMonth);
  return (
    <Box data-testid={testId} className="nmr-month-stepper">
      <Box
        component="button"
        type="button"
        aria-label="Previous month"
        className="nmr-month-chevron"
        disabled={!canPrev}
        onClick={() => {
          if (!canPrev) {
            return;
          }
          onChange(shiftMonthKey(month, -1));
        }}
      >
        <CaretLeftIcon />
      </Box>
      <Box
        component="span"
        data-testid={labelTestId}
        className="nmr-month-stepper__label"
        title={formatMonthLabel(month)}
      >
        {formatMonthLabel(month)}
      </Box>
      <Box
        component="button"
        type="button"
        aria-label="Next month"
        className="nmr-month-chevron"
        onClick={() => onChange(shiftMonthKey(month, 1))}
      >
        <CaretRightIcon />
      </Box>
    </Box>
  );
}
