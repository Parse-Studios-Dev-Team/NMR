import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Box, Card, CardContent, MenuItem, TextField, Typography } from "@mui/material";
import useSWR from "swr";
import { canWriteLedger } from "../auth/roles.js";
import AccountSelect from "../components/AccountSelect.jsx";
import CashFlowCard from "../components/CashFlowCard.jsx";
import HonestyStrip from "../components/HonestyStrip.jsx";
import ConnectionBanner from "../components/ConnectionBanner.jsx";
import Drawer, { DRAWER_HAIRLINE, DrawerField, DrawerSubmit } from "../components/Drawer.jsx";
import { formatMoney } from "../formatMoney.js";
import IssuesStrip from "../components/IssuesStrip.jsx";
import MonthStepper from "../components/MonthStepper.jsx";
import PageToolbar, { ToolbarButton } from "../components/PageToolbar.jsx";
import AvailableBlock from "../components/AvailableBlock.jsx";
import ReadyToAssignBlock, { isReadyToAssignBalanced } from "../components/ReadyToAssignBlock.jsx";
import ScheduleJumpLink from "../components/ScheduleJumpLink.jsx";
import SnapshotBar from "../components/SnapshotBar.jsx";
import { AVAILABLE_TWIN_MIN_HEIGHT } from "../availableStatus.js";
import { useConnection } from "../offline/ConnectionContext.jsx";
import { useSelectedAccount } from "../hooks/useSelectedAccount.js";
import { useSelectedMonth } from "../hooks/useSelectedMonth.js";
import { monthIssues } from "../monthIssues.js";
import {
  addUtcDays,
  APPLY_WINDOW_DAYS,
  DEFAULT_PROJECTION_DIRECTION,
  DEFAULT_PROJECTION_RANGE,
  projectionAnchor,
  projectionFailureMessage,
  projectionOutOfRangeMessage,
  projectionWindow,
  todayIso,
} from "../projectionRange.js";
import {
  filterScheduled,
  formatSignedAmount,
  historicalScheduled,
  isArchivedScheduled,
  SCHEDULED_FILTERS,
  scheduledDrawerHelperText,
  scheduledDrawerSubtitle,
  scheduledEmptyHint,
  scheduledMeta,
  scheduledStatusLabel,
} from "../scheduledDisplay.js";
import {
  parseScheduledSortValue,
  SCHEDULED_SORT_OPTIONS,
  scheduledSortValue,
  sortScheduledTemplates,
} from "../scheduledSort.js";
import { CategoryIcon, ScheduledIcon } from "../icons.jsx";
import { amountClass, amountColor, NMR, rowAmountSx } from "../theme.js";
import {
  cashFlowHonestyChip,
  homeOverassignedHint,
  homeReadyToAssignHint,
  issuesStripHeading,
  leftoverDrawerSubtitle,
  scheduledClimb,
  unscheduledRemaining,
} from "../leftoverCaptions.js";
import { isMonthUnstarted, monthRelation } from "../selectedMonth.js";
import { scheduleDrawerJump, shouldOpenScheduledList } from "../scheduleJump.js";
import { labeledBalances } from "../round4/pulse.js";
import { suggestIncomeType } from "../incomeType.js";
import { isLeftover, leftoverAssignedAfterTrim } from "../tightEnvelope.js";
import api, { swrAuthFetcher } from "../utils/apiClient.js";

function emptyScheduled() {
  return {
    payee: "",
    amount: "",
    category: "",
    cadence: "monthly",
    next_date: todayIso(),
    transfer_account_id: "",
    income_type: "",
    incomeTypeTouched: false,
    storedIncomeType: null,
    keep_planned: false,
  };
}

const INCOME_CHOICES = [
  ["payroll", "Paycheck"],
  ["bonus", "Bonus"],
  ["shared_bill", "Shared bill or payback"],
  ["transfer", "Transfer"],
  ["other", "Other"],
];

function schedulePreview(form) {
  const kind = INCOME_CHOICES.find(([value]) => value === form.income_type)?.[1] || "Other";
  const amount = form.amount || "0.00";
  const when = form.next_date || "the next date";
  return `${kind} of ${amount} on ${when}.`;
}

function FilterChip({ label, selected, onClick }) {
  return (
    <Box
      component="button"
      type="button"
      aria-pressed={selected}
      onClick={onClick}
      sx={{
        height: 28,
        px: "12px",
        borderRadius: "999px",
        fontSize: 13,
        lineHeight: "18px",
        fontWeight: 600,
        fontFamily: "inherit",
        cursor: "pointer",
        bgcolor: selected ? "var(--nmr-ink)" : "transparent",
        color: selected ? "var(--nmr-on-ink)" : "var(--nmr-ink)",
        border: selected ? "1px solid var(--nmr-ink)" : `1px solid ${DRAWER_HAIRLINE}`,
      }}
    >
      {label}
    </Box>
  );
}

function ScheduledToggle({ payee, active, onToggle }) {
  return (
    <Box
      component="button"
      type="button"
      role="switch"
      aria-checked={active}
      aria-label={active ? `Pause ${payee}` : `Resume ${payee}`}
      onClick={onToggle}
      sx={{
        width: 40,
        height: 24,
        borderRadius: "999px",
        border: active ? 0 : `1px solid ${DRAWER_HAIRLINE}`,
        bgcolor: active ? NMR.teal : "rgba(0, 9, 43, 0.12)",
        p: 0,
        cursor: "pointer",
        position: "relative",
        flexShrink: 0,
      }}
    >
      <Box
        aria-hidden
        sx={{
          position: "absolute",
          top: "3px",
          left: active ? "19px" : "3px",
          width: 18,
          height: 18,
          borderRadius: "50%",
          bgcolor: NMR.surface,
        }}
      />
    </Box>
  );
}

function NewScheduleCta({ onClick }) {
  return (
    <Box
      component="button"
      type="button"
      onClick={onClick}
      sx={{
        height: 40,
        px: "16px",
        borderRadius: "12px",
        bgcolor: "var(--nmr-btn-bg)",
        color: "var(--nmr-btn-text)",
        border: 0,
        fontWeight: 700,
        fontSize: 14,
        fontFamily: "inherit",
        cursor: "pointer",
        justifySelf: "start",
      }}
    >
      New schedule
    </Box>
  );
}

export default function HomePage() {
  const { accounts, account, setAccountId, isLoading, error } = useSelectedAccount();
  const { data: me } = useSWR("/api/auth/me", swrAuthFetcher);
  const { readOnly, view, saveSnapshot } = useConnection();
  const [searchParams] = useSearchParams();
  const [month, setMonth] = useSelectedMonth({
    persistSearch: true,
    minMonth: account?.first_ledger_month,
  });
  const openMonth = monthRelation(month) === "current";
  const canWrite = canWriteLedger(me?.role) && !readOnly;
  const [drawer, setDrawer] = useState(null);
  const [editingId, setEditingId] = useState(null);
  const [scheduledFilter, setScheduledFilter] = useState("all");
  const [scheduledSort, setScheduledSort] = useState({ column: "date", direction: "asc" });
  const [scheduledForm, setScheduledForm] = useState(emptyScheduled);
  const [projectionRange, setProjectionRange] = useState(DEFAULT_PROJECTION_RANGE);
  const [projectionDirection, setProjectionDirection] = useState(DEFAULT_PROJECTION_DIRECTION);
  const { data: balance } = useSWR(
    account ? `/api/accounts/${account.id}/balance` : null,
    swrAuthFetcher,
  );
  const { data: envelopes, mutate: mutateEnvelopes } = useSWR(
    account ? `/api/envelopes?account_id=${account.id}&month=${month}` : null,
    swrAuthFetcher,
  );
  const { data: categoriesData } = useSWR("/api/categories", swrAuthFetcher);
  const today = todayIso();
  const span = projectionWindow(
    projectionAnchor(today, month, projectionDirection),
    projectionDirection,
    projectionRange,
    today,
  );
  const projectionQuery = `from=${span.from}&to=${span.to}&month=${month}&today=${today}`;
  const liveBooks = view.kind === "live" || view.kind === "empty";
  const projectionBlocked = Boolean(span.outOfRange);
  const applyCap = addUtcDays(today, APPLY_WINDOW_DAYS);
  const applyTo = span.to > applyCap ? applyCap : span.to;
  const [previewToken, setPreviewToken] = useState("");
  const [previewRows, setPreviewRows] = useState([]);
  const { data: projection, error: projectionError, mutate: mutateProjection } = useSWR(
    account && liveBooks && !projectionBlocked
      ? `/api/projection?account_id=${account.id}&${projectionQuery}`
      : null,
    swrAuthFetcher,
  );
  const { data: floorLine } = useSWR(
    account && liveBooks && !projectionBlocked
      ? `/api/floor/line?account_id=${account.id}&from=${span.from}&to=${span.to}`
      : null,
    swrAuthFetcher,
  );
  useEffect(() => {
    setPreviewToken("");
    setPreviewRows([]);
    if (!account || !liveBooks || !canWrite || projectionBlocked || applyTo <= today) {
      return undefined;
    }
    let cancelled = false;
    api
      .post("/api/projection/apply", {
        account_id: account.id,
        dry_run: true,
        to: applyTo,
      })
      .then((response) => {
        if (!cancelled) {
          setPreviewToken(response.data?.preview_token || "");
          setPreviewRows(Array.isArray(response.data?.would_retire) ? response.data.would_retire : []);
          mutateProjection();
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [account, liveBooks, canWrite, projectionBlocked, applyTo, today, mutateProjection]);
  const { data: scheduledData, mutate: mutateScheduled } = useSWR(
    account && liveBooks ? `/api/scheduled?account_id=${account.id}` : null,
    swrAuthFetcher,
  );
  const categories = categoriesData?.categories || [];

  function closeDrawer() {
    setDrawer(null);
    setEditingId(null);
    setScheduledFilter("all");
    setScheduledForm(emptyScheduled());
  }

  function scheduleFields(form) {
    return {
      amount: form.amount,
      payee: form.payee,
      category: form.category,
      transferAccountId: form.transfer_account_id,
    };
  }

  function applySchedulePatch(patch) {
    setScheduledForm((current) => {
      const next = { ...current, ...patch };
      if (!next.incomeTypeTouched && !next.storedIncomeType) {
        next.income_type = suggestIncomeType(scheduleFields(next)) || "";
      }
      return next;
    });
  }

  function openCreate() {
    setEditingId(null);
    setScheduledForm(emptyScheduled());
    setDrawer("schedule");
  }

  function openEdit(template) {
    const suggested = suggestIncomeType({
      amount: template.amount,
      payee: template.payee,
      category: template.category,
      transferAccountId: template.transfer_account_id,
    });
    setEditingId(template.id);
    setScheduledForm({
      payee: template.payee || "",
      amount: formatSignedAmount(template.amount),
      category: template.category || "",
      cadence: template.cadence || "monthly",
      next_date: template.next_date || todayIso(),
      transfer_account_id: template.transfer_account_id ? String(template.transfer_account_id) : "",
      income_type: template.income_type || suggested || "",
      incomeTypeTouched: Boolean(template.income_type),
      storedIncomeType: template.income_type || null,
      keep_planned: false,
    });
    setDrawer("schedule");
  }

  async function refreshHome() {
    await mutateScheduled();
    await mutateProjection();
  }

  async function saveScheduled(event) {
    event.preventDefault();
    const payload = {
      payee: scheduledForm.payee,
      amount: formatSignedAmount(scheduledForm.amount),
      cadence: scheduledForm.cadence,
      next_date: scheduledForm.next_date,
    };
    if (scheduledForm.category) {
      payload.category = scheduledForm.category;
    }
    if (scheduledForm.transfer_account_id) {
      payload.transfer_account_id = Number(scheduledForm.transfer_account_id);
    }
    if (Number(payload.amount) > 0) {
      const suggested = suggestIncomeType(scheduleFields(scheduledForm));
      if (scheduledForm.incomeTypeTouched && scheduledForm.income_type) {
        payload.income_type = scheduledForm.income_type;
      } else if (!editingId && suggested) {
        payload.income_type = suggested;
      } else if (editingId && !scheduledForm.storedIncomeType && suggested && suggested !== "other") {
        payload.income_type = suggested;
      }
    }
    if (scheduledForm.keep_planned) {
      payload.keep_planned = true;
    }
    if (editingId) {
      await api.patch(`/api/scheduled/${editingId}`, payload);
    } else {
      await api.post("/api/scheduled", { ...payload, account_id: account.id });
    }
    setEditingId(null);
    setScheduledForm(emptyScheduled());
    setDrawer("scheduled");
    await refreshHome();
  }

  async function setActive(template, active) {
    await api.patch(`/api/scheduled/${template.id}`, { active });
    await refreshHome();
  }

  async function deletePlanned(template) {
    const confirmed = window.confirm(
      `Move ${template.payee} to Historical? Unposted planned rows go away · cleared history stays.`,
    );
    if (!confirmed) {
      return;
    }
    const archived = await api.delete(`/api/scheduled/${template.id}`, { params: { confirm: true } });
    await mutateScheduled(
      (current) => ({
        ...current,
        scheduled: (current?.scheduled || []).map((row) =>
          row.id === template.id ? { ...row, ...archived.data, active: false, occurrences: [] } : row,
        ),
      }),
      { revalidate: true },
    );
    await mutateProjection();
  }

  async function trimLeftover(envelope) {
    if (!openMonth) {
      return;
    }
    const response = await api.put("/api/envelopes", {
      account_id: account.id,
      month,
      category: envelope.category,
      assigned: leftoverAssignedAfterTrim(envelope),
    });
    await mutateEnvelopes(response.data, { revalidate: false });
  }

  const envelopeRows = envelopes?.envelopes || [];

  async function coverOverspend(issue) {
    if (!openMonth) {
      return;
    }
    const envelope = envelopeRows.find((row) => row.category === issue.category);
    if (!envelope) {
      return;
    }
    const response = await api.put("/api/envelopes", {
      account_id: account.id,
      month,
      category: envelope.category,
      assigned: leftoverAssignedAfterTrim(envelope),
    });
    await mutateEnvelopes(response.data, { revalidate: false });
  }

  const issues = monthIssues(envelopeRows);
  const leftover = openMonth ? envelopeRows.filter(isLeftover) : [];
  const leftoverHonesty = unscheduledRemaining(envelopeRows);
  const leftoverAmount =
    leftoverHonesty.leftover > 0
      ? leftoverHonesty.leftover
      : Number(projection?.summary?.unscheduled_remaining || 0);
  const honesty = cashFlowHonestyChip({
    unstarted: isMonthUnstarted(month, envelopes),
    climb: scheduledClimb(projection?.points || []),
    leftover: leftoverAmount,
    highlight: leftoverHonesty.highlight || projection?.summary?.unscheduled_highlight || null,
  });
  const rta = envelopes?.ready_to_assign;
  const scheduled = useMemo(() => scheduledData?.scheduled || [], [scheduledData]);
  const visibleScheduled = useMemo(
    () => sortScheduledTemplates(filterScheduled(scheduled, scheduledFilter), scheduledSort),
    [scheduled, scheduledFilter, scheduledSort],
  );
  const historical = useMemo(
    () => sortScheduledTemplates(historicalScheduled(scheduled), scheduledSort),
    [scheduled, scheduledSort],
  );
  const currentScheduled = scheduled.filter((row) => !isArchivedScheduled(row));
  const scheduleJump = scheduleDrawerJump({
    templates: currentScheduled,
    accountId: account?.id,
    monthKey: month,
  });
  const showScheduleJump = scheduleJump.to.startsWith("/ledger");

  const focusScheduleId = searchParams.get("schedule");

  useEffect(() => {
    const accountId = searchParams.get("account_id");
    if (accountId) {
      setAccountId(accountId);
    }
    if (shouldOpenScheduledList(searchParams)) {
      setDrawer("scheduled");
    }
  }, [searchParams, setAccountId]);

  return (
    <Box sx={{ display: "grid", gap: 2, opacity: readOnly ? 0.92 : 1 }}>
      <ConnectionBanner banner={view.banner} />
      <PageToolbar
        title="Home"
        actions={
          <>
            <ToolbarButton variant="outline" onClick={() => setDrawer("scheduled")}>
              Scheduled Transactions
            </ToolbarButton>
            <ToolbarButton variant="outline" onClick={() => setDrawer("leftover")}>
              Leftover Money
            </ToolbarButton>
          </>
        }
      />
      <AccountSelect accounts={accounts} account={account} onChange={setAccountId} />
      {isLoading ? (
        <Typography>Loading accounts…</Typography>
      ) : error ? (
        <Typography>Could not load accounts.</Typography>
      ) : !account ? (
        <Typography>No accounts yet.</Typography>
      ) : (
        <>
          <Card className="nmr-theme-chrome nmr-month-band">
            <CardContent sx={{ py: 1.5 }}>
              <MonthStepper month={month} onChange={setMonth} minMonth={account?.first_ledger_month} />
            </CardContent>
          </Card>
          <HonestyStrip honesty={honesty} />
          <Box sx={{ display: "grid", gap: 1 }}>
            <Box
              sx={{
                display: "grid",
                gap: 2,
                gridTemplateColumns: { xs: "1fr", sm: "2fr 1fr" },
                alignItems: "stretch",
              }}
            >
              <Card
                className="nmr-theme-paper"
                data-testid="available-card"
                sx={{
                  minHeight: AVAILABLE_TWIN_MIN_HEIGHT,
                  height: "100%",
                  display: "flex",
                  flexDirection: "column",
                }}
              >
                <CardContent sx={{ display: "grid", justifyItems: "start", gap: 1, flex: 1 }}>
                  <Typography variant="overline">Available</Typography>
                  <AvailableBlock available={balance?.available} />
                  <Box data-testid="balance-labels" sx={{ display: "grid", gap: 0.25 }}>
                    {labeledBalances(balance).map(([label, value]) => (
                      <Typography key={label} sx={{ fontSize: 13, color: "var(--nmr-muted)" }}>
                        {label} {value == null ? "—" : formatMoney(value)}
                      </Typography>
                    ))}
                  </Box>
                  {leftover.length ? (
                    <Box sx={{ display: "flex", flexWrap: "wrap", gap: 1 }}>
                      {leftover.map((envelope) => (
                        <Box
                          key={envelope.category}
                          data-testid={`low-pill-${envelope.category}`}
                          sx={{
                            display: "inline-flex",
                            alignItems: "center",
                            height: 24,
                            px: "10px",
                            borderRadius: "999px",
                            bgcolor: "rgba(253, 47, 128, 0.12)",
                            color: "var(--nmr-low-text)",
                            fontSize: 11,
                            lineHeight: "16px",
                            fontWeight: 700,
                            letterSpacing: "0.04em",
                          }}
                        >
                          {`LOW · ${String(envelope.category).toUpperCase()}`}
                        </Box>
                      ))}
                    </Box>
                  ) : null}
                </CardContent>
              </Card>
              <Card
                className="nmr-theme-paper"
                data-testid="rta-card"
                sx={{
                  minHeight: AVAILABLE_TWIN_MIN_HEIGHT,
                  height: "100%",
                  display: "flex",
                  flexDirection: "column",
                  ...(isReadyToAssignBalanced(rta)
                    ? { borderLeft: `6px solid ${NMR.yellow}` }
                    : {}),
                }}
              >
                <CardContent sx={{ display: "grid", justifyItems: "start", gap: 1, flex: 1 }}>
                  <Typography variant="overline">Ready to assign</Typography>
                  <ReadyToAssignBlock
                    readyToAssign={rta}
                    unassignedHint={homeReadyToAssignHint(month)}
                    overassignedHint={homeOverassignedHint(month)}
                  />
                </CardContent>
              </Card>
            </Box>
            <Typography variant="caption" component="p" data-testid="available-rta-explain">
              Available and Ready to Assign are not the same pile of money.
            </Typography>
          </Box>
          <IssuesStrip
            issues={issues}
            heading={issuesStripHeading(month)}
            readyToAssign={rta}
            canWrite={canWrite && openMonth}
            onCover={coverOverspend}
          />
          {liveBooks && canWrite && !projectionBlocked && applyTo > today ? (
            <Box sx={{ display: "grid", justifyItems: "start", gap: 1 }}>
              <Box data-testid="apply-preview">
                {previewRows.length ? (
                  previewRows.map((row) => (
                    <Typography key={row.id ?? row.payee} data-testid="apply-preview-row">
                      {row.payee}
                    </Typography>
                  ))
                ) : (
                  <Typography>No planned rows to retire.</Typography>
                )}
              </Box>
              <Box
                component="button"
                type="button"
                disabled={!previewToken}
                onClick={() => {
                  if (!previewToken) {
                    return;
                  }
                  api
                    .post("/api/projection/apply", {
                      account_id: account.id,
                      dry_run: false,
                      to: applyTo,
                      preview_token: previewToken,
                    })
                    .then(() => mutateProjection())
                    .catch(() => {});
                }}
                sx={{
                  justifySelf: "start",
                  border: "1px solid var(--nmr-disabled-border)",
                  borderRadius: "999px",
                  background: "var(--nmr-surface)",
                  color: "var(--nmr-ink)",
                  fontWeight: 700,
                  px: 1.5,
                  py: 0.75,
                  cursor: "pointer",
                }}
              >
                Apply projection
              </Box>
            </Box>
          ) : null}
          {liveBooks ? (
            <CashFlowCard
              projection={projection}
              range={projectionRange}
              direction={projectionDirection}
              onRangeChange={setProjectionRange}
              onDirectionChange={setProjectionDirection}
              today={projection?.today || today}
              month={month}
              budget={envelopes}
              floorLine={floorLine}
              errorMessage={
                projectionBlocked
                  ? projectionOutOfRangeMessage()
                  : projectionFailureMessage(projectionError)
              }
            />
          ) : null}
        </>
      )}
      {view.lastSyncedLabel ? (
        <SnapshotBar
          lastSyncedLabel={view.lastSyncedLabel}
          cta={view.cta}
          ctaEnabled={view.ctaEnabled}
          onCta={saveSnapshot}
        />
      ) : null}
      <Drawer
        open={drawer === "scheduled"}
        title="Scheduled"
        subtitle={account ? scheduledDrawerSubtitle(account.name) : undefined}
        onClose={closeDrawer}
        helperText={scheduledDrawerHelperText(
          canWrite,
          Boolean(currentScheduled.length || historical.length),
        )}
      >
        {currentScheduled.length === 0 && historical.length === 0 ? (
          <Box data-testid="scheduled-list" sx={{ display: "grid", justifyItems: "start", gap: 1.5, pt: 2 }}>
            <Typography sx={{ color: "var(--nmr-ink)", fontWeight: 700, fontSize: 16 }}>
              No schedules on this account
            </Typography>
            <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13, lineHeight: "18px" }}>
              {scheduledEmptyHint(canWrite)}
            </Typography>
            {canWrite ? <NewScheduleCta onClick={openCreate} /> : null}
            {showScheduleJump ? (
              <ScheduleJumpLink to={scheduleJump.to}>{scheduleJump.label}</ScheduleJumpLink>
            ) : null}
          </Box>
        ) : (
          <Box sx={{ display: "grid", gap: 2 }}>
            {canWrite ? <NewScheduleCta onClick={openCreate} /> : null}
            {showScheduleJump ? (
              <ScheduleJumpLink to={scheduleJump.to}>{scheduleJump.label}</ScheduleJumpLink>
            ) : null}
            <Box sx={{ display: "flex", flexWrap: "wrap", gap: 1, alignItems: "center" }} data-testid="scheduled-filters">
              {SCHEDULED_FILTERS.map((chip) => (
                <FilterChip
                  key={chip.id}
                  label={chip.label}
                  selected={scheduledFilter === chip.id}
                  onClick={() => setScheduledFilter(chip.id)}
                />
              ))}
              <TextField
                label="Sort"
                select
                size="small"
                value={scheduledSortValue(scheduledSort)}
                onChange={(event) => setScheduledSort(parseScheduledSortValue(event.target.value))}
                sx={{ minWidth: 168, ml: "auto" }}
              >
                {SCHEDULED_SORT_OPTIONS.map((option) => (
                  <MenuItem key={option.value} value={option.value}>
                    {option.label}
                  </MenuItem>
                ))}
              </TextField>
            </Box>
            <Box data-testid="scheduled-list" sx={{ display: "grid" }}>
              {visibleScheduled.map((template) => {
                const muted = !template.active;
                const status = scheduledStatusLabel(template);
                return (
                  <Box
                    key={template.id}
                    data-testid={`scheduled-row-${template.id}`}
                    data-schedule-focus={
                      focusScheduleId && String(template.id) === String(focusScheduleId) ? "true" : undefined
                    }
                    className={muted ? "nmr-scheduled-paused" : undefined}
                    sx={{
                      display: "grid",
                      gridTemplateColumns: "auto 1fr auto",
                      columnGap: 1,
                      alignItems: "start",
                      py: 1.5,
                      px: muted ? 1 : 0,
                      mx: muted ? -1 : 0,
                      borderRadius: muted ? "8px" : 0,
                      borderBottom: muted ? 0 : `1px solid ${DRAWER_HAIRLINE}`,
                      bgcolor: muted ? NMR.cream : "transparent",
                      color: muted ? "var(--nmr-muted)" : "var(--nmr-ink)",
                    }}
                  >
                    <Box className="nmr-icon" sx={{ color: "inherit", display: "inline-flex", mt: "2px" }}>
                      <ScheduledIcon />
                    </Box>
                    <Box sx={{ minWidth: 0 }}>
                      <Typography sx={{ color: "inherit", fontWeight: 700 }}>{template.payee}</Typography>
                      <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13 }}>{scheduledMeta(template)}</Typography>
                      {status ? (
                        <Typography
                          sx={{
                            color: muted ? "var(--nmr-muted)" : "var(--nmr-income-text)",
                            fontSize: 13,
                            lineHeight: "18px",
                          }}
                        >
                          {status}
                        </Typography>
                      ) : null}
                      {canWrite ? (
                        <Box sx={{ display: "flex", gap: 1.5, mt: 0.5 }}>
                          <Box
                            component="button"
                            type="button"
                            className={`nmr-paper-link nmr-paper-link--touch ${muted ? "nmr-paper-link--quiet" : "nmr-paper-link--edit"}`}
                            onClick={() => openEdit(template)}
                            sx={{ color: "var(--nmr-link)", textDecorationColor: "var(--nmr-link)" }}
                          >
                            Edit
                          </Box>
                          <Box
                            component="button"
                            type="button"
                            className="nmr-paper-link nmr-paper-link--delete nmr-paper-link--touch"
                            onClick={() => deletePlanned(template)}
                            sx={{ color: "var(--nmr-expense-text)", textDecorationColor: "var(--nmr-expense-text)" }}
                          >
                            Delete
                          </Box>
                        </Box>
                      ) : null}
                    </Box>
                    <Box sx={{ display: "grid", justifyItems: "end", rowGap: 1 }}>
                      <Typography
                        className={`${amountClass(template.amount)} nmr-row-amount`}
                        sx={{
                          ...rowAmountSx,
                          color: muted ? "var(--nmr-muted)" : amountColor(template.amount),
                        }}
                      >
                        {template.amount}
                      </Typography>
                      {canWrite ? (
                        <ScheduledToggle
                          payee={template.payee}
                          active={template.active}
                          onToggle={() => setActive(template, !template.active)}
                        />
                      ) : null}
                    </Box>
                  </Box>
                );
              })}
            </Box>
            {historical.length ? (
              <Box sx={{ display: "grid", gap: 1.5, pt: 1 }}>
                <Box>
                  <Typography sx={{ color: "var(--nmr-ink)", fontWeight: 700, fontSize: 15 }}>Historical</Typography>
                  <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13, lineHeight: "18px", mt: 0.5 }}>
                    Deleted schedules kept for the record. Cleared transactions stay linked. Cannot be reactivated.
                  </Typography>
                </Box>
                <Box data-testid="scheduled-historical-list" sx={{ display: "grid" }}>
                  {historical.map((template) => (
                    <Box
                      key={template.id}
                      data-testid={`scheduled-row-${template.id}`}
                      data-schedule-focus={
                        focusScheduleId && String(template.id) === String(focusScheduleId) ? "true" : undefined
                      }
                      className="nmr-scheduled-paused"
                      sx={{
                        display: "grid",
                        gridTemplateColumns: "auto 1fr auto",
                        columnGap: 1,
                        alignItems: "start",
                        py: 1.5,
                        px: 1,
                        mx: -1,
                        borderRadius: "8px",
                        bgcolor: NMR.cream,
                        color: "var(--nmr-muted)",
                      }}
                    >
                      <Box className="nmr-icon" sx={{ color: "inherit", display: "inline-flex", mt: "2px" }}>
                        <ScheduledIcon />
                      </Box>
                      <Box sx={{ minWidth: 0 }}>
                        <Typography sx={{ color: "inherit", fontWeight: 700 }}>{template.payee}</Typography>
                        <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13 }}>{scheduledMeta(template)}</Typography>
                        <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13, lineHeight: "18px" }}>
                          {scheduledStatusLabel(template)}
                        </Typography>
                      </Box>
                      <Typography
                        className={`${amountClass(template.amount)} nmr-row-amount`}
                        sx={{ ...rowAmountSx, color: "var(--nmr-muted)" }}
                      >
                        {template.amount}
                      </Typography>
                    </Box>
                  ))}
                </Box>
              </Box>
            ) : null}
          </Box>
        )}
      </Drawer>
      <Drawer
        open={drawer === "leftover"}
        title="Leftover"
        subtitle={leftoverDrawerSubtitle(canWrite, { openMonth })}
        onClose={closeDrawer}
      >
        {leftover.length === 0 ? (
          <Box data-testid="leftover-empty" />
        ) : (
          leftover.map((envelope) => (
            <Box
              key={envelope.category}
              data-testid={`leftover-row-${envelope.category}`}
              sx={{
                display: "grid",
                gridTemplateColumns: "1fr auto auto auto",
                alignItems: "center",
                columnGap: 1.5,
                py: 1.5,
                borderBottom: `1px solid ${DRAWER_HAIRLINE}`,
              }}
            >
              <Typography sx={{ color: "var(--nmr-ink)", fontWeight: 700 }}>{envelope.category}</Typography>
              <Typography className="nmr-row-amount" sx={{ ...rowAmountSx, color: "var(--nmr-ink)" }}>
                {formatMoney(envelope.remaining)}
              </Typography>
              <Box className="nmr-icon" sx={{ color: "var(--nmr-ink)", display: "inline-flex" }}>
                <CategoryIcon category={envelope.category} />
              </Box>
              {canWrite ? (
                <Box
                  component="button"
                  type="button"
                  onClick={() => trimLeftover(envelope)}
                  sx={{
                    border: 0,
                    background: "none",
                    color: "var(--nmr-link)",
                    fontWeight: 700,
                    fontSize: 14,
                    lineHeight: "20px",
                    fontFamily: "inherit",
                    cursor: "pointer",
                    p: 0,
                  }}
                >
                  Trim
                </Box>
              ) : null}
            </Box>
          ))
        )}
      </Drawer>
      <Drawer
        open={drawer === "schedule"}
        title={editingId ? "Edit schedule" : "New schedule"}
        onClose={closeDrawer}
        helperText="Writes planned rows the projection already reads."
      >
        <Box component="form" onSubmit={saveScheduled}>
          <DrawerField
            label="Payee"
            placeholder="Rent"
            value={scheduledForm.payee}
            onChange={(event) => applySchedulePatch({ payee: event.target.value })}
            required
          />
          <DrawerField
            label="Amount"
            inputMode="decimal"
            value={scheduledForm.amount}
            onChange={(event) => applySchedulePatch({ amount: event.target.value })}
            onBlur={() =>
              setScheduledForm((current) => ({
                ...current,
                amount: formatSignedAmount(current.amount),
              }))
            }
            required
          />
          <DrawerField
            label="Category"
            select
            value={scheduledForm.category}
            onChange={(event) => applySchedulePatch({ category: event.target.value })}
          >
            <option value="">Select…</option>
            {categories.map((item) => (
              <option key={item.id} value={item.name}>
                {item.name}
              </option>
            ))}
          </DrawerField>
          <DrawerField
            label="Cadence"
            select
            value={scheduledForm.cadence}
            onChange={(event) => setScheduledForm({ ...scheduledForm, cadence: event.target.value })}
          >
            <option value="weekly">Weekly</option>
            <option value="every_2_weeks">Every 2 weeks</option>
            <option value="monthly">Monthly</option>
          </DrawerField>
          <DrawerField
            label="Next date"
            type="date"
            value={scheduledForm.next_date}
            onChange={(event) =>
              setScheduledForm({ ...scheduledForm, next_date: event.target.value })
            }
            required
          />
          <DrawerField
            label="What kind of money is this?"
            select
            value={scheduledForm.income_type || ""}
            onChange={(event) =>
              setScheduledForm({
                ...scheduledForm,
                income_type: event.target.value,
                incomeTypeTouched: true,
              })
            }
          >
            <option value="">Choose…</option>
            {INCOME_CHOICES.map(([value, label]) => (
              <option key={value} value={value}>{label}</option>
            ))}
          </DrawerField>
          <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13, mb: 1 }}>
            Only Paycheck and Bonus start a new pay period.
          </Typography>
          <Typography data-testid="schedule-preview" sx={{ fontSize: 14, fontWeight: 600, mb: 1 }}>
            {schedulePreview(scheduledForm)}
          </Typography>
          <DrawerField
            label="Planned rows"
            select
            value={scheduledForm.keep_planned ? "keep" : "update"}
            onChange={(event) =>
              setScheduledForm({ ...scheduledForm, keep_planned: event.target.value === "keep" })
            }
          >
            <option value="update">Update planned rows</option>
            <option value="keep">Keep planned rows</option>
          </DrawerField>
          <DrawerField
            label="Transfer to"
            select
            value={scheduledForm.transfer_account_id}
            onChange={(event) => applySchedulePatch({ transfer_account_id: event.target.value })}
          >
            <option value="">None</option>
            {accounts
              .filter((item) => !account || item.id !== account.id)
              .map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
          </DrawerField>
          <DrawerSubmit disabled={!account}>Save schedule</DrawerSubmit>
        </Box>
      </Drawer>
    </Box>
  );
}
