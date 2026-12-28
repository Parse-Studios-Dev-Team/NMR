import { createTheme } from "@mui/material/styles";
import tokens from "./theme.json";
import "./theme.css";

const light = tokens.modes.light;

export const NMR = {
  paper: light.paper,
  surface: light.surface,
  ink: light.ink,
  cream: light.cream,
  pink: light.pink,
  yellow: light.yellow,
  teal: light.teal,
  coral: light.coral,
  muted: light.muted,
};

export const FONT_STACK = tokens.fonts.ui;
export const DISPLAY_FONT_STACK = tokens.fonts.display;
export const FORBIDDEN_FACES = tokens.fonts.doNotUse;

const GENERIC_FAMILIES = new Set(["serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui"]);

export function fontFamily() {
  return FONT_STACK.map((name) => (name.includes(" ") ? `"${name}"` : name)).join(", ");
}

export function displayFontFamily() {
  return DISPLAY_FONT_STACK.map((name) => {
    if (GENERIC_FAMILIES.has(name) || name === "Palatino") {
      return name;
    }
    return `"${name}"`;
  }).join(", ");
}

export const pageTitleSx = {
  fontFamily: "var(--nmr-round-font)",
  fontSize: { xs: 26, md: 28 },
  lineHeight: 1.15,
  fontWeight: 700,
};

export const heroMoneySx = {
  fontFamily: displayFontFamily(),
  fontSize: 40,
  lineHeight: "48px",
  fontWeight: 500,
  fontOpticalSizing: "auto",
  fontVariantNumeric: "tabular-nums lining-nums",
};

export const rowAmountSx = {
  fontFamily: fontFamily(),
  fontSize: 14,
  lineHeight: "20px",
  fontWeight: 500,
  fontVariantNumeric: "tabular-nums lining-nums",
};

export function amountColor(amount) {
  return Number(amount) >= 0 ? "var(--nmr-amount-income)" : "var(--nmr-amount-expense)";
}

export function amountClass(amount) {
  return Number(amount) >= 0 ? "nmr-amount--income" : "nmr-amount--expense";
}

const family = fontFamily();
const displayFamily = displayFontFamily();
const border = "rgba(0, 9, 43, 0.08)";
const shadow = "0 8px 24px rgba(0, 9, 43, 0.06)";

const theme = createTheme({
  palette: {
    mode: "light",
    primary: { main: NMR.pink },
    secondary: { main: NMR.yellow },
    success: { main: NMR.teal },
    error: { main: NMR.coral },
    warning: { main: NMR.yellow },
    info: { main: NMR.teal },
    background: { default: NMR.paper, paper: NMR.surface },
    text: { primary: NMR.ink, secondary: NMR.muted },
    divider: border,
  },
  typography: {
    fontFamily: family,
    h1: {
      fontFamily: displayFamily,
      fontSize: 32,
      lineHeight: "40px",
      fontWeight: 600,
      fontOpticalSizing: "auto",
    },
    h2: { fontFamily: family, fontSize: 24, lineHeight: "32px", fontWeight: 600 },
    body1: { fontFamily: family, fontSize: 14, lineHeight: "20px", fontWeight: 400 },
    body2: { fontFamily: family, fontSize: 14, lineHeight: "20px", fontWeight: 400 },
    caption: { fontFamily: family, fontSize: 12, lineHeight: "16px", fontWeight: 400, color: "var(--nmr-muted)" },
    button: { fontFamily: family, textTransform: "none", fontWeight: 600, fontSize: 14, lineHeight: "20px" },
    overline: {
      fontFamily: family,
      fontSize: 11,
      lineHeight: "16px",
      fontWeight: 500,
      letterSpacing: "0.12em",
      color: "var(--nmr-muted)",
    },
  },
  shape: { borderRadius: 12 },
  components: {
    MuiTypography: {
      styleOverrides: {
        root: { color: "var(--nmr-ink)" },
      },
    },
    MuiCssBaseline: {
      styleOverrides: {
        body: {
          backgroundColor: NMR.paper,
          color: "var(--nmr-ink)",
          fontFamily: family,
        },
      },
    },
    MuiPaper: {
      styleOverrides: {
        root: {
          backgroundImage: "none",
          backgroundColor: "var(--nmr-card-bg)",
          color: "var(--nmr-card-text)",
          boxShadow: shadow,
          border: "1px solid var(--nmr-card-hairline)",
        },
      },
    },
    MuiCard: {
      styleOverrides: {
        root: {
          backgroundImage: "none",
          backgroundColor: "var(--nmr-card-bg)",
          color: "var(--nmr-card-text)",
          boxShadow: shadow,
          border: "1px solid var(--nmr-card-hairline)",
        },
      },
    },
    MuiButton: {
      styleOverrides: {
        text: { color: "var(--nmr-link)" },
        containedPrimary: {
          backgroundColor: "var(--nmr-btn-bg)",
          color: "var(--nmr-btn-text)",
          "&:hover": { backgroundColor: "var(--nmr-btn-bg)", filter: "brightness(0.95)" },
        },
        outlined: {
          borderColor: NMR.yellow,
          color: "var(--nmr-ink)",
          "&:hover": { borderColor: NMR.yellow, backgroundColor: "rgba(252, 234, 7, 0.16)" },
        },
      },
    },
    MuiOutlinedInput: {
      styleOverrides: {
        root: {
          "& .MuiOutlinedInput-notchedOutline": {
            borderColor: "rgba(0, 9, 43, 0.16)",
          },
          "&:hover .MuiOutlinedInput-notchedOutline": {
            borderColor: NMR.muted,
          },
          "&.Mui-focused .MuiOutlinedInput-notchedOutline": {
            borderColor: NMR.yellow,
          },
        },
      },
    },
    MuiInputLabel: {
      styleOverrides: {
        root: { color: "var(--nmr-muted)", "&.Mui-focused": { color: "var(--nmr-ink)" } },
      },
    },
  },
});

export default theme;
