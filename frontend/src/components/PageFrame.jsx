import { Box } from "@mui/material";

export const PAGE_FRAME_MAX = "1200px";

export default function PageFrame({ children }) {
  return (
    <Box
      data-testid="page-frame"
      sx={{
        width: "100%",
        maxWidth: PAGE_FRAME_MAX,
        ml: "auto",
        mr: "auto",
      }}
    >
      {children}
    </Box>
  );
}
