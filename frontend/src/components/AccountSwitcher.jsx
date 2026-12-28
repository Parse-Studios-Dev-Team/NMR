import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Box, Typography } from "@mui/material";
import { CaretDown, Check } from "@phosphor-icons/react";
import { Link } from "react-router-dom";
import useSWR from "swr";
import { formatMoney } from "../formatMoney.js";
import api, { swrAuthFetcher } from "../utils/apiClient.js";

function uniqueAccounts(accounts) {
  const seen = new Set();
  const rows = [];
  for (const account of accounts || []) {
    const id = String(account?.id ?? "");
    if (!id || seen.has(id)) {
      continue;
    }
    seen.add(id);
    rows.push(account);
  }
  return rows;
}

function moneyLabel(value) {
  if (value == null || value === "") {
    return "—";
  }
  return formatMoney(value);
}

export default function AccountSwitcher({ accounts, account, onChange }) {
  const listId = useId();
  const buttonRef = useRef(null);
  const [open, setOpen] = useState(false);
  const [balances, setBalances] = useState({});
  const [activeIndex, setActiveIndex] = useState(0);
  const rows = useMemo(() => uniqueAccounts(accounts), [accounts]);
  const { data: selectedBalance } = useSWR(
    account ? `/api/accounts/${account.id}/balance` : null,
    swrAuthFetcher,
  );
  const phone = typeof window !== "undefined"
    && typeof window.matchMedia === "function"
    && window.matchMedia("(max-width: 767px)").matches;

  useEffect(() => {
    if (!open) {
      return undefined;
    }
    let cancelled = false;
    Promise.all(
      rows.map(async (item) => {
        const response = await api.get(`/api/accounts/${item.id}/balance`);
        return [String(item.id), response.data?.available];
      }),
    ).then((pairs) => {
      if (!cancelled) {
        setBalances(Object.fromEntries(pairs));
      }
    }).catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [open, rows]);

  useEffect(() => {
    if (!open) {
      return undefined;
    }
    function onKey(event) {
      if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
        buttonRef.current?.focus();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  if (!account) {
    return null;
  }

  const selectedIndex = Math.max(0, rows.findIndex((item) => String(item.id) === String(account.id)));
  const balanceText = moneyLabel(selectedBalance?.available);
  const accessibleName = `Account: ${account.name}, balance ${balanceText}. Switch account`;

  function choose(item) {
    onChange(String(item.id));
    setOpen(false);
    buttonRef.current?.focus();
  }

  function onButtonKeyDown(event) {
    if (event.key === "ArrowDown" || event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      setActiveIndex(selectedIndex);
      setOpen(true);
    }
  }

  function onListKeyDown(event) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActiveIndex((index) => Math.min(rows.length - 1, index + 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActiveIndex((index) => Math.max(0, index - 1));
    } else if (event.key === "Home") {
      event.preventDefault();
      setActiveIndex(0);
    } else if (event.key === "End") {
      event.preventDefault();
      setActiveIndex(rows.length - 1);
    } else if (event.key === "Enter") {
      event.preventDefault();
      const item = rows[activeIndex];
      if (item) {
        choose(item);
      }
    } else if (event.key.length === 1 && /\S/.test(event.key)) {
      const next = rows.findIndex((item, index) => index > activeIndex && item.name.toLowerCase().startsWith(event.key.toLowerCase()));
      const wrap = next === -1
        ? rows.findIndex((item) => item.name.toLowerCase().startsWith(event.key.toLowerCase()))
        : next;
      if (wrap >= 0) {
        setActiveIndex(wrap);
      }
    }
  }

  const list = (
    <Box
      role="listbox"
      id={listId}
      aria-label="Switch account"
      tabIndex={-1}
      onKeyDown={onListKeyDown}
      data-testid="account-switcher-list"
      sx={{ display: "grid", gap: 0.5, maxHeight: phone ? "none" : "70vh", overflowY: "auto" }}
    >
      <Typography sx={{ fontSize: 12, fontWeight: 600, color: "var(--nmr-muted)", px: 1.5, py: 1 }}>
        Switch account
      </Typography>
      {rows.map((item, index) => {
        const selected = String(item.id) === String(account.id);
        const amount = balances[String(item.id)] ?? (selected ? selectedBalance?.available : null);
        return (
          <Box
            key={item.id}
            role="option"
            aria-selected={selected}
            data-testid={`account-switcher-option-${item.id}`}
            onClick={() => choose(item)}
            sx={{
              position: "relative",
              display: "flex",
              alignItems: "center",
              gap: 1.5,
              minHeight: phone ? 64 : 56,
              px: 1.5,
              borderRadius: "10px",
              cursor: "pointer",
              bgcolor: selected ? "var(--nmr-nav-active-bg)" : "transparent",
              boxShadow: selected ? "inset 3px 0 0 var(--nmr-nav-bar)" : "none",
              outline: index === activeIndex && open ? "2px solid var(--nmr-ink)" : "none",
            }}
          >
            <Box sx={{ width: 20, flexShrink: 0, color: "var(--nmr-ink)" }}>
              {selected ? <Check size={18} /> : null}
            </Box>
            <Box sx={{ flex: 1, minWidth: 0 }}>
              <Typography sx={{ fontWeight: 600, fontSize: 15 }}>{item.name}</Typography>
              <Typography sx={{ fontSize: 13, color: "var(--nmr-muted)" }}>
                {item.type || "account"}
              </Typography>
            </Box>
            <Typography sx={{ fontWeight: 700, fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" }}>
              {moneyLabel(amount)}
            </Typography>
          </Box>
        );
      })}
      <Box sx={{ display: "flex", justifyContent: "space-between", gap: 1, px: 1.5, pt: 1, borderTop: "1px solid var(--nmr-hairline)", color: "var(--nmr-muted)", fontSize: 13 }}>
        <span>{rows.length} {rows.length === 1 ? "account" : "accounts"}</span>
        <Box component={Link} to="/accounts" onClick={() => setOpen(false)} sx={{ color: "var(--nmr-ink)", fontWeight: 700 }}>
          Manage accounts ›
        </Box>
      </Box>
    </Box>
  );

  return (
    <Box className="nmr-account-switcher" sx={{ position: "relative", minWidth: 0 }}>
      <Box
        component="button"
        type="button"
        ref={buttonRef}
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={listId}
        aria-label={accessibleName}
        data-testid="account-switcher"
        onClick={() => {
          setActiveIndex(selectedIndex);
          setOpen((value) => !value);
        }}
        onKeyDown={onButtonKeyDown}
        sx={{
          width: { xs: "100%", md: "auto" },
          minWidth: { md: 300 },
          minHeight: { xs: 56, md: 52 },
          display: "flex",
          alignItems: "center",
          gap: 1.5,
          px: 2,
          textAlign: "left",
          bgcolor: "var(--nmr-raise, var(--nmr-surface))",
          color: "var(--nmr-ink)",
          border: "1px solid var(--nmr-disabled-border)",
          borderRadius: "12px",
          font: "inherit",
          cursor: "pointer",
        }}
      >
        <Box sx={{ flex: 1, minWidth: 0 }}>
          <Typography sx={{ fontSize: 12, lineHeight: "14px", color: "var(--nmr-muted)" }}>Account</Typography>
          <Typography sx={{ fontSize: 15, fontWeight: 600, lineHeight: "20px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {account.name}
          </Typography>
        </Box>
        <Box sx={{ textAlign: "right" }}>
          <Typography sx={{ fontSize: 12, lineHeight: "14px", color: "var(--nmr-muted)" }}>Balance</Typography>
          <Typography sx={{ fontSize: 15, fontWeight: 700, lineHeight: "20px", fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" }}>
            {balanceText}
          </Typography>
        </Box>
        <CaretDown size={18} />
      </Box>
      {open && !phone ? (
        <Box
          data-testid="account-switcher-popover"
          sx={{
            position: "absolute",
            right: 0,
            top: "calc(100% + 8px)",
            width: 380,
            maxWidth: "min(380px, 100vw - 32px)",
            zIndex: 20,
            bgcolor: "var(--nmr-raise, var(--nmr-surface))",
            border: "1px solid var(--nmr-hairline)",
            borderRadius: "14px",
            p: 1,
          }}
        >
          {list}
        </Box>
      ) : null}
      {open && phone ? (
        <Box
          data-testid="account-switcher-sheet"
          sx={{ position: "fixed", inset: 0, zIndex: 1400, display: "flex", alignItems: "flex-end" }}
        >
          <Box sx={{ position: "absolute", inset: 0, bgcolor: "var(--nmr-scrim)" }} onClick={() => setOpen(false)} />
          <Box
            role="dialog"
            aria-label="Switch account"
            sx={{
              position: "relative",
              width: "100%",
              maxHeight: "92%",
              overflowY: "auto",
              bgcolor: "var(--nmr-chrome)",
              borderRadius: "16px 16px 0 0",
              p: 1.5,
            }}
          >
            <Box sx={{ width: 36, height: 4, borderRadius: 999, bgcolor: "var(--nmr-muted)", mx: "auto", mb: 1 }} />
            {list}
          </Box>
        </Box>
      ) : null}
    </Box>
  );
}
