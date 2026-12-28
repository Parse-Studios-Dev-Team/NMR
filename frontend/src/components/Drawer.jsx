import { createContext, useContext, useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Box, Typography } from "@mui/material";
import { fontFamily, NMR } from "../theme.js";

const DrawerFooterContext = createContext(null);

export const DRAWER_HAIRLINE = "#E6E0D4";
export const DRAWER_QUIET_BORDER = "rgba(0, 9, 43, 0.12)";
export const DRAWER_SCRIM = "rgba(0, 9, 43, 0.27)";
export const DRAWER_WIDTH = 420;
export const DRAWER_MOTION_MS = 280;
const DRAWER_EASE = "cubic-bezier(0.22, 1, 0.36, 1)";

export function DrawerField({
  label,
  value,
  onChange,
  type = "text",
  required,
  select = false,
  placeholder,
  disabled,
  step,
  inputMode,
  onBlur,
  onFocus,
  autoComplete,
  variant = "underline",
  helperText,
  children,
}) {
  const id = useId();
  const [focused, setFocused] = useState(false);
  const boxed = variant === "boxed";
  const underline = focused ? NMR.pink : DRAWER_HAIRLINE;
  const boxedBorder = focused ? NMR.pink : DRAWER_QUIET_BORDER;
  const controlSx = boxed
    ? {
        display: "block",
        width: "100%",
        boxSizing: "border-box",
        height: 38,
        minHeight: 38,
        margin: 0,
        border: `1px solid ${boxedBorder}`,
        borderRadius: "8px",
        bgcolor: "var(--nmr-field-bg)",
        color: value ? "var(--nmr-ink)" : "var(--nmr-muted)",
        fontSize: 15,
        lineHeight: "20px",
        fontFamily: "inherit",
        outline: "none",
        padding: "8px 12px",
        paddingRight: select ? "32px" : "12px",
        appearance: "none",
        WebkitAppearance: "none",
        MozAppearance: "none",
        boxShadow: "none",
      }
    : {
        display: "block",
        width: "100%",
        boxSizing: "border-box",
        height: 22,
        minHeight: 22,
        maxHeight: 22,
        margin: 0,
        border: 0,
        borderBottom: `2px solid ${underline}`,
        borderRadius: 0,
        bgcolor: "transparent",
        color: value ? "var(--nmr-ink)" : "var(--nmr-muted)",
        fontSize: 15,
        lineHeight: "20px",
        fontFamily: "inherit",
        outline: "none",
        padding: 0,
        paddingRight: select ? "22px" : 0,
        appearance: "none",
        WebkitAppearance: "none",
        MozAppearance: "none",
      };

  return (
    <Box
      className={boxed ? "nmr-drawer-field nmr-drawer-field--boxed" : "nmr-drawer-field"}
      data-testid="drawer-field"
      sx={{ display: "grid", rowGap: boxed ? "8px" : "18px" }}
    >
      <Box
        component="label"
        htmlFor={id}
        sx={{
          display: "block",
          color: "var(--nmr-muted)",
          fontSize: 11,
          lineHeight: "14px",
          letterSpacing: "0.5px",
          textTransform: "uppercase",
          m: 0,
        }}
      >
        {label}
      </Box>
      <Box sx={{ position: "relative" }}>
        <Box
          component={select ? "select" : "input"}
          id={id}
          className={boxed ? "nmr-drawer-field__control--boxed" : undefined}
          type={select ? undefined : type}
          value={value}
          onChange={onChange}
          required={required}
          placeholder={placeholder}
          disabled={disabled}
          autoComplete={select ? undefined : autoComplete}
          step={select ? undefined : step}
          inputMode={select ? undefined : inputMode}
          onFocus={(event) => {
            setFocused(true);
            onFocus?.(event);
          }}
          onBlur={(event) => {
            setFocused(false);
            onBlur?.(event);
          }}
          sx={controlSx}
        >
          {select ? children : undefined}
        </Box>
        {select ? (
          <Box
            data-testid="drawer-field-chevron"
            aria-hidden
            sx={{
              position: "absolute",
            right: boxed ? 12 : 0,
            top: "50%",
            transform: "translateY(-50%)",
            width: 12,
            height: 8,
              pointerEvents: "none",
              color: "var(--nmr-muted)",
            }}
          >
            <svg width="12" height="8" viewBox="0 0 12 8" fill="none" xmlns="http://www.w3.org/2000/svg">
              <path d="M1.2 1.6 L6 6.4 L10.8 1.6" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </Box>
        ) : null}
        {helperText ? (
          <Typography
            data-testid="drawer-field-helper"
            sx={{ color: "var(--nmr-muted)", fontSize: 13, lineHeight: "18px", mt: "8px" }}
          >
            {helperText}
          </Typography>
        ) : null}
      </Box>
    </Box>
  );
}

export function DrawerSubmit({ children, disabled, onClick, type = "submit", variant = "primary" }) {
  const primary = variant === "primary";
  const footer = useContext(DrawerFooterContext);
  const formRef = useRef(null);

  function handleClick(event) {
    onClick?.(event);
    if (event.defaultPrevented) {
      return;
    }
    if (type === "submit" && footer && formRef.current) {
      event.preventDefault();
      formRef.current.requestSubmit();
    }
  }

  const button = (
    <Box
      className="nmr-drawer-submit"
      component="button"
      type={type}
      disabled={disabled}
      onClick={handleClick}
      sx={{
        width: "100%",
        height: 48,
        borderRadius: "12px",
        bgcolor: primary ? "var(--nmr-btn-bg)" : "transparent",
        color: primary ? "var(--nmr-btn-text)" : "var(--nmr-ink)",
        border: primary ? 0 : `1px solid ${DRAWER_HAIRLINE}`,
        fontWeight: 700,
        fontSize: 14,
        fontFamily: "inherit",
        cursor: "pointer",
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
        gap: "8px",
        "&:disabled": { opacity: 0.45, cursor: "not-allowed" },
      }}
    >
      {children}
    </Box>
  );

  return (
    <>
      <span
        aria-hidden
        ref={(node) => {
          formRef.current = node?.closest("form") ?? null;
        }}
        hidden
      />
      {footer ? createPortal(button, footer) : button}
    </>
  );
}

function drawerMotionState(open, entered) {
  if (open && entered) {
    return "open";
  }
  if (open) {
    return "opening";
  }
  return "closing";
}

export default function Drawer({ open, title, subtitle, onClose, helperText, titleStrike = true, className, surface = "paper", children }) {
  const titleId = useId();
  const [present, setPresent] = useState(open);
  const [entered, setEntered] = useState(false);
  const [footerNode, setFooterNode] = useState(null);
  if (open && !present) {
    setPresent(true);
  }

  useEffect(() => {
    if (open) {
      const frame = window.requestAnimationFrame(() => {
        setEntered(true);
      });
      return () => window.cancelAnimationFrame(frame);
    }
    setEntered(false);
    const timeout = window.setTimeout(() => {
      setPresent(false);
    }, DRAWER_MOTION_MS);
    return () => window.clearTimeout(timeout);
  }, [open]);

  useEffect(() => {
    if (!open || typeof document === "undefined") {
      return undefined;
    }
    const count = Number(document.body.dataset.drawerCount || "0") + 1;
    document.body.dataset.drawerCount = String(count);
    document.body.dataset.drawerOpen = "true";
    return () => {
      const next = Math.max(0, Number(document.body.dataset.drawerCount || "1") - 1);
      document.body.dataset.drawerCount = String(next);
      if (next === 0) {
        delete document.body.dataset.drawerOpen;
      }
    };
  }, [open]);

  useEffect(() => {
    if (!open) {
      return undefined;
    }
    function onKey(event) {
      if (event.key === "Escape") {
        onClose();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if ((!open && !present) || typeof document === "undefined") {
    return null;
  }

  const motionState = drawerMotionState(open, entered);
  const shown = motionState === "open";

  return createPortal(
    <Box
      sx={{
        position: "fixed",
        inset: 0,
        zIndex: 1300,
        display: "flex",
        justifyContent: "flex-end",
        overflow: "hidden",
        fontFamily: fontFamily(),
      }}
    >
      <Box
        data-testid="drawer-backdrop"
        onClick={onClose}
        sx={{
          position: "absolute",
          inset: 0,
          bgcolor: DRAWER_SCRIM,
          opacity: shown ? 1 : 0,
          transition: `opacity ${DRAWER_MOTION_MS}ms ease`,
        }}
      />
      <Box
        role={open ? "dialog" : undefined}
        aria-modal={open ? "true" : undefined}
        aria-hidden={open ? undefined : "true"}
        aria-labelledby={titleId}
        data-testid="nmr-drawer"
        data-state={motionState}
        data-motion="slide"
        className={["nmr-drawer", surface === "shell" ? "nmr-nav-drawer" : "", className].filter(Boolean).join(" ")}
        sx={{
          position: "relative",
          width: { xs: "100%", sm: DRAWER_WIDTH },
          height: "100%",
          bgcolor: "var(--nmr-drawer-bg)",
          color: "var(--nmr-ink)",
          borderLeft: `1px solid ${DRAWER_HAIRLINE}`,
          boxShadow: "none",
          p: 0,
          overflow: "hidden",
          display: "flex",
          flexDirection: "column",
          alignItems: "stretch",
          justifyContent: "flex-start",
          transform: shown ? "translateX(0)" : "translateX(100%)",
          transition: `transform ${DRAWER_MOTION_MS}ms ${DRAWER_EASE}`,
          willChange: "transform",
        }}
      >
        <DrawerFooterContext.Provider value={footerNode}>
          <Box sx={{ px: "40px", pt: "40px", flexShrink: 0 }}>
            <Box sx={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", mb: subtitle ? "12px" : "40px" }}>
              <Box data-testid="drawer-title-block" sx={{ width: "fit-content" }}>
                <Typography
                  id={titleId}
                  sx={{ color: "var(--nmr-ink)", fontWeight: 700, fontSize: 22, lineHeight: 1.25 }}
                >
                  {title}
                </Typography>
                {titleStrike ? (
                  <Box data-testid="drawer-title-bar" sx={{ height: "4px", bgcolor: NMR.yellow, width: "100%", mt: "6px" }} />
                ) : null}
              </Box>
              <Box
                component="button"
                type="button"
                onClick={onClose}
                sx={{
                  border: 0,
                  background: "none",
                  color: "var(--nmr-muted)",
                  fontSize: 13,
                  cursor: "pointer",
                  p: 0,
                  fontFamily: "inherit",
                  lineHeight: 1,
                }}
              >
                Close
              </Box>
            </Box>
            {subtitle ? (
              <Typography data-testid="drawer-subtitle" sx={{ color: "var(--nmr-muted)", fontSize: 13, lineHeight: "18px", mb: "24px" }}>
                {subtitle}
              </Typography>
            ) : null}
          </Box>
          <Box
            data-testid="drawer-body"
            sx={{
              flex: 1,
              minHeight: 0,
              overflow: "auto",
              overscrollBehavior: "contain",
              WebkitOverflowScrolling: "touch",
              px: "40px",
              pb: "40px",
              display: "grid",
              alignContent: "start",
              "& .nmr-drawer-field + .nmr-drawer-field": { mt: "48px" },
              "& .nmr-drawer-field + .nmr-drawer-submit": { mt: "32px" },
              "& .nmr-drawer-submit + .nmr-drawer-submit": { mt: "12px" },
              "& form": { display: "grid" },
            }}
          >
            {children}
            {helperText ? (
              <Box sx={{ mt: "32px", pt: "16px", borderTop: `1px solid ${DRAWER_HAIRLINE}` }}>
                <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13 }}>{helperText}</Typography>
              </Box>
            ) : null}
          </Box>
          <Box ref={setFooterNode} className="nmr-drawer-footer" data-testid="drawer-footer" />
        </DrawerFooterContext.Provider>
      </Box>
    </Box>,
    document.body,
  );
}
