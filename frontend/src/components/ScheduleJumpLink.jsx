import { Link } from "react-router-dom";
import { Box } from "@mui/material";

export default function ScheduleJumpLink({ to, children }) {
  return (
    <Box
      component={Link}
      to={to}
      data-testid="schedule-jump"
      sx={{
        color: "var(--nmr-link)",
        fontWeight: 700,
        fontSize: 14,
        lineHeight: "20px",
        textDecoration: "none",
        justifySelf: "start",
      }}
    >
      {children}
    </Box>
  );
}
