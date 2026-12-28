import { useEffect, useRef, useState } from "react";
import { Box, Button, Card, Chip, TextField, Typography } from "@mui/material";
import { assignedAmountError } from "../assignedAmount.js";
import { coverPresentation, coverReadyToAssignUse } from "../coverHonesty.js";
import { extraFromPriorMonth } from "../leftoverCaptions.js";
import { formatMoney } from "../formatMoney.js";
import { CategoryIcon } from "../icons.jsx";
import { NMR, rowAmountSx } from "../theme.js";
import { envelopeStatus } from "../tightEnvelope.js";

function asNumber(value) {
  return Number(value);
}

function money(value) {
  return asNumber(value).toFixed(2);
}

function percentUsed(assigned, spent) {
  const assignedNumber = asNumber(assigned);
  const spentNumber = asNumber(spent);
  if (assignedNumber <= 0) {
    return spentNumber > 0 ? 100 : 0;
  }
  return Math.min(100, (spentNumber / assignedNumber) * 100);
}

export function assignmentAction({ assigned, spent, draft, rolledIn = 0, remaining }) {
  const assignedNumber = asNumber(assigned);
  const spentNumber = asNumber(spent);
  const draftNumber = asNumber(draft);
  const rolledInNumber = Number.isFinite(asNumber(rolledIn)) ? asNumber(rolledIn) : 0;
  if (!Number.isFinite(draftNumber)) {
    return null;
  }
  if (draftNumber !== assignedNumber) {
    const delta = draftNumber - assignedNumber;
    if (delta > 0) {
      return { kind: "move", assigned: draft, label: `Move $${money(delta)} here` };
    }
    return { kind: "return", assigned: draft, label: `Return $${money(Math.abs(delta))}` };
  }
  const funded = assignedNumber + rolledInNumber;
  const remainingNumber =
    remaining == null || remaining === "" ? null : asNumber(remaining);
  const hole =
    remainingNumber != null && Number.isFinite(remainingNumber)
      ? Number(money(-remainingNumber))
      : Number(money(spentNumber - funded));
  if (hole > 0) {
    const target =
      remainingNumber != null && Number.isFinite(remainingNumber)
        ? money(assignedNumber - remainingNumber)
        : money(spentNumber);
    return { kind: "cover", assigned: target, label: `Cover $${money(hole)}` };
  }
  return null;
}

export function moveOverReadyToAssign({ assigned, draft, readyToAssign }) {
  const assignedNumber = asNumber(assigned);
  const draftNumber = asNumber(draft);
  const rtaNumber = asNumber(readyToAssign);
  if (!Number.isFinite(assignedNumber) || !Number.isFinite(draftNumber) || !Number.isFinite(rtaNumber)) {
    return null;
  }
  const move = Number(money(draftNumber - assignedNumber));
  const rta = Number(money(rtaNumber));
  if (move <= 0 || move <= rta) {
    return null;
  }
  return {
    move: money(move),
    readyToAssign: money(rta),
    nextReadyToAssign: money(rta - move),
  };
}

function formatOccurredOn(iso) {
  const parsed = new Date(`${iso}T00:00:00`);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return parsed.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

function activityRows(envelope) {
  if (Array.isArray(envelope.activity)) {
    return envelope.activity;
  }
  return envelope.pending || [];
}

export function activityByStatus(activity, status) {
  return (activity || []).filter((row) => row.status === status);
}

export function activityTotal(rows) {
  return (rows || []).reduce((sum, row) => {
    const amount = Math.abs(Number(row.amount));
    return sum + (Number.isFinite(amount) ? amount : 0);
  }, 0);
}

function LedgerLine({ row, category, pending = false }) {
  return (
    <Box
      sx={{
        display: "grid",
        gridTemplateColumns: "minmax(0, 1fr) auto",
        gap: 1,
        alignItems: "start",
        py: 1,
        borderBottom: "1px solid rgba(0, 9, 43, 0.08)",
        "&:last-of-type": { borderBottom: 0 },
      }}
    >
      <Box sx={{ minWidth: 0 }}>
        <Typography
          sx={{
            fontWeight: 600,
            minWidth: 0,
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
          }}
        >
          {row.payee || category}
        </Typography>
        <Typography variant="caption" sx={{ color: "var(--nmr-muted)" }}>
          {formatOccurredOn(row.occurred_on)}
          {pending ? " · pending" : ""}
        </Typography>
      </Box>
      <Box sx={{ textAlign: "right" }}>
        <Typography className="nmr-row-amount" sx={{ ...rowAmountSx, fontWeight: 600 }}>
          {formatMoney(row.amount)}
        </Typography>
        {pending ? (
          <Typography variant="caption" sx={{ fontStyle: "italic", color: "var(--nmr-muted)", display: "block" }}>
            pending
          </Typography>
        ) : null}
      </Box>
    </Box>
  );
}

function ClearedThisMonth({ rows, category }) {
  if (rows.length === 0) {
    return null;
  }
  const total = activityTotal(rows);

  return (
    <Box data-testid={`envelope-cleared-${category}`} sx={{ display: "grid" }}>
      <Typography variant="overline">Cleared this month</Typography>
      {rows.map((row, index) => (
        <LedgerLine key={`${row.occurred_on}-${row.payee}-${index}`} row={row} category={category} />
      ))}
      <Typography
        data-testid={`envelope-cleared-caption-${category}`}
        variant="caption"
        component="p"
        sx={{ fontStyle: "italic", color: "var(--nmr-muted)", mt: 0.5 }}
      >
        Bank feed lines · cleared only · sum {formatMoney(total)}
      </Typography>
    </Box>
  );
}

function PendingLines({ rows, category }) {
  if (rows.length === 0) {
    return null;
  }

  return (
    <Box
      data-testid={`envelope-pending-${category}`}
      sx={{
        display: "grid",
        borderTop: "1px solid rgba(0, 9, 43, 0.12)",
        pt: 0.5,
        mt: 0.5,
      }}
    >
      {rows.map((row, index) => (
        <LedgerLine
          key={`${row.occurred_on}-${row.payee}-${index}`}
          row={row}
          category={category}
          pending
        />
      ))}
    </Box>
  );
}

function remainingColor(remaining) {
  const left = asNumber(remaining);
  if (left < 0) {
    return "var(--nmr-expense-text)";
  }
  if (left === 0) {
    return "var(--nmr-muted)";
  }
  return "var(--nmr-ink)";
}

function shownRemainingAmount(envelope, spendableRemaining) {
  if (spendableRemaining != null && spendableRemaining !== "") {
    return asNumber(spendableRemaining);
  }
  const raw = asNumber(envelope.remaining);
  if (!Number.isFinite(raw)) {
    return raw;
  }
  return Math.max(0, raw);
}

export default function EnvelopeCard({
  envelope,
  draft,
  onDraftChange,
  onAssign,
  locked = false,
  canWrite = true,
  readyToAssign,
  month,
  spendableRemaining,
  shortfall = null,
  startOpen = false,
  assignError = "",
}) {
  const [open, setOpen] = useState(startOpen);
  const [confirmOverAssign, setConfirmOverAssign] = useState(false);
  const ctaRef = useRef(null);
  const rolledIn = asNumber(envelope.rolled_in);
  const hasRolledIn = Number.isFinite(rolledIn) && rolledIn !== 0;
  const fundedAssigned = asNumber(envelope.assigned) + (hasRolledIn ? rolledIn : 0);
  const progress = percentUsed(fundedAssigned, envelope.spent);
  const status = envelopeStatus(envelope);
  const remainingNegative = status === "Overspent";
  const shownRemaining = shownRemainingAmount(envelope, spendableRemaining);
  const attention = status === "Low" || status === "Allocated";
  const cleared = asNumber(envelope.spent_cleared ?? envelope.spent);
  const planned = asNumber(envelope.spent_planned ?? 0);
  const activity = activityRows(envelope);
  const clearedLines = activityByStatus(activity, "cleared");
  const pending = activityByStatus(activity, "planned");
  const basis = Math.max(fundedAssigned, asNumber(envelope.spent), 0);
  const clearedShare = basis > 0 ? Math.min(100, (cleared / basis) * 100) : 0;
  const plannedShare = basis > 0 ? Math.min(100 - clearedShare, (planned / basis) * 100) : 0;
  const splitBar = remainingNegative && (cleared > 0 || planned > 0);
  const barColor = remainingNegative ? NMR.coral : attention ? NMR.yellow : NMR.teal;
  const action = assignmentAction({
    assigned: envelope.assigned,
    spent: envelope.spent,
    draft,
    rolledIn: hasRolledIn ? rolledIn : 0,
    remaining: envelope.remaining,
  });
  const assignedError = assignedAmountError(draft);
  const coverOverage =
    envelope.remaining == null || envelope.remaining === ""
      ? asNumber(envelope.spent) - fundedAssigned
      : Math.max(0, -asNumber(envelope.remaining));
  const overAssign = action?.kind === "move"
    ? moveOverReadyToAssign({
        assigned: envelope.assigned,
        draft,
        readyToAssign,
      })
    : null;
  const cover =
    action?.kind === "cover"
      ? coverPresentation({
          overage: coverOverage,
          readyToAssign,
          readyToAssignUse: coverReadyToAssignUse({
            overage: coverOverage,
            spentCleared: envelope.spent_cleared,
            spentProcessing: envelope.spent_processing ?? 0,
            assigned: envelope.assigned,
            rolledIn: hasRolledIn ? rolledIn : 0,
            category: envelope.category,
          }),
        })
      : null;
  const actionKey = confirmOverAssign ? "confirm-over-assign" : (action?.label ?? null);

  useEffect(() => {
    if (!open || !actionKey) {
      return undefined;
    }
    function keepVisible() {
      const node = ctaRef.current;
      if (typeof node?.scrollIntoView === "function") {
        node.scrollIntoView({ block: "nearest", inline: "nearest" });
      }
    }
    keepVisible();
    window.visualViewport?.addEventListener("resize", keepVisible);
    return () => {
      window.visualViewport?.removeEventListener("resize", keepVisible);
    };
  }, [open, actionKey]);

  const chipSx = remainingNegative
    ? { color: "var(--nmr-expense-text)", borderColor: NMR.coral, bgcolor: "transparent" }
    : attention
      ? { color: "var(--nmr-ink)", borderColor: NMR.yellow, bgcolor: "rgba(252, 234, 7, 0.28)" }
      : { color: "var(--nmr-teal-text)", borderColor: NMR.teal, bgcolor: "transparent" };

  function commit() {
    if (!action) {
      return;
    }
    if (cover && !cover.enabled) {
      return;
    }
    if (overAssign && !confirmOverAssign) {
      setConfirmOverAssign(true);
      return;
    }
    setConfirmOverAssign(false);
    onAssign(action.assigned);
  }

  function changeDraft(value) {
    setConfirmOverAssign(false);
    onDraftChange(value);
  }

  return (
    <Card className="nmr-theme-paper" data-testid={`envelope-card-${envelope.category}`} sx={{ borderLeft: `4px solid ${barColor}` }}>
      <Box
        role="button"
        tabIndex={0}
        aria-expanded={open}
        onClick={() => setOpen((current) => !current)}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            setOpen((current) => !current);
          }
        }}
        sx={{
          display: "grid",
          gap: 1,
          width: "100%",
          textAlign: "left",
          border: 0,
          bgcolor: "transparent",
          color: "inherit",
          cursor: "pointer",
          font: "inherit",
          p: 2,
        }}
      >
        <Box
          className="nmr-envelope-header"
          data-testid="envelope-header"
          sx={{ display: "grid", rowGap: "12px", minWidth: 0 }}
        >
          <Box
            className="nmr-envelope-header__identity"
            data-testid="envelope-header-identity"
            sx={{
              display: "grid",
              gridTemplateColumns: "minmax(0, 1fr) auto",
              alignItems: "start",
              columnGap: "8px",
              minWidth: 0,
            }}
          >
            <Box
              className="nmr-envelope-header__lead"
              data-testid="envelope-header-lead"
              sx={{
                display: "flex",
                flexWrap: "wrap",
                alignItems: "center",
                columnGap: "8px",
                rowGap: "8px",
                minWidth: 0,
              }}
            >
              <Box
                className="nmr-envelope-header__title"
                sx={{
                  display: "flex",
                  alignItems: "center",
                  gap: "8px",
                  flex: "0 0 auto",
                  maxWidth: "100%",
                  minWidth: 0,
                }}
              >
                <Box className="nmr-icon" sx={{ color: "var(--nmr-ink)", display: "inline-flex", flex: "0 0 auto" }}>
                  <CategoryIcon category={envelope.category} />
                </Box>
                <Typography
                  className="nmr-envelope-header__name"
                  variant="h6"
                  sx={{
                    fontSize: 14,
                    lineHeight: "20px",
                    fontWeight: 600,
                    minWidth: 0,
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                  }}
                  data-testid={`envelope-${envelope.category}`}
                >
                  {envelope.category}
                </Typography>
              </Box>
              <Chip
                className={`nmr-envelope-status nmr-envelope-status--${status.toLowerCase().replace(" ", "-")}`}
                label={status}
                size="small"
                variant="outlined"
                sx={{ fontWeight: 600, flex: "0 0 auto", maxWidth: "100%", ...chipSx }}
              />
            </Box>
            <Typography
              aria-hidden
              className="nmr-envelope-header__caret"
              data-testid="envelope-header-caret"
              sx={{ marginTop: "2px", color: "var(--nmr-muted)", fontSize: 18, lineHeight: "20px" }}
            >
              {open ? "▾" : "▸"}
            </Typography>
          </Box>
          <Box
            className="nmr-envelope-header__stats"
            data-testid="envelope-header-stats"
            sx={{
              display: "grid",
              gridTemplateColumns: "minmax(0, 1fr) 1px minmax(0, 1fr)",
              columnGap: "16px",
              alignItems: "stretch",
            }}
          >
            <Box
              className="nmr-envelope-header__stat"
              data-testid={`envelope-assigned-${envelope.category}`}
              sx={{ display: "grid", alignContent: "start", rowGap: "2px", minWidth: 0 }}
            >
              <Typography variant="overline">Assigned</Typography>
              <Typography className="nmr-row-amount" sx={rowAmountSx}>
                {formatMoney(envelope.assigned)}
              </Typography>
            </Box>
            <Box
              aria-hidden
              className="nmr-envelope-header__divider"
              data-testid="envelope-header-divider"
              sx={{ width: "1px", background: "var(--nmr-card-hairline)" }}
            />
            <Box
              className="nmr-envelope-header__stat"
              data-testid={`envelope-remaining-stat-${envelope.category}`}
              sx={{ display: "grid", alignContent: "start", rowGap: "2px", minWidth: 0 }}
            >
              <Typography variant="overline">Remaining</Typography>
              <Typography
                data-testid={`envelope-remaining-${envelope.category}`}
                className={`nmr-row-amount${Number(shownRemaining) < 0 ? " nmr-amount--expense" : ""}`}
                sx={{
                  ...rowAmountSx,
                  color: remainingColor(shownRemaining),
                }}
              >
                {formatMoney(shownRemaining)}
                {shortfall != null && Number(shortfall) > 0 ? (
                  <Box
                    component="span"
                    data-testid={`envelope-shortfall-${envelope.category}`}
                    sx={{ display: "block", color: "var(--nmr-expense-text)", fontSize: 12, fontWeight: 600 }}
                  >
                    {`Short ${formatMoney(shortfall)}`}
                  </Box>
                ) : null}
              </Typography>
            </Box>
          </Box>
        </Box>
        <Box
          data-testid={`envelope-progress-${envelope.category}`}
          role="progressbar"
          aria-valuenow={Math.round(progress)}
          aria-valuemin={0}
          aria-valuemax={100}
          sx={{
            display: "flex",
            height: open ? 10 : 4,
            borderRadius: 99,
            overflow: "hidden",
            bgcolor: "rgba(0, 9, 43, 0.08)",
          }}
        >
          {splitBar ? (
            <>
              <Box sx={{ width: `${clearedShare}%`, bgcolor: NMR.coral }} />
              <Box sx={{ width: `${plannedShare}%`, bgcolor: NMR.yellow }} />
            </>
          ) : (
            <Box sx={{ width: `${progress}%`, bgcolor: barColor }} />
          )}
        </Box>
      </Box>
      {open ? (
        <Box sx={{ display: "grid", gap: 1.5, px: 2, pb: 2 }}>
          {splitBar ? (
            <Typography variant="caption">coral = cleared · yellow = pending</Typography>
          ) : null}
          {hasRolledIn ? (
            <Box
              sx={{
                display: "flex",
                alignItems: "center",
                gap: 1,
                flexWrap: "wrap",
              }}
            >
              <Box
                data-testid={`envelope-extra-chip-${envelope.category}`}
                sx={{
                  display: "inline-flex",
                  alignItems: "center",
                  height: 24,
                  px: "10px",
                  borderRadius: "999px",
                  border: `1px solid ${NMR.yellow}`,
                  bgcolor: "rgba(252, 234, 7, 0.16)",
                  color: "var(--nmr-ink)",
                  fontSize: 12,
                  lineHeight: "16px",
                  fontWeight: 600,
                }}
              >
                {extraFromPriorMonth(month)}
              </Box>
              <Typography
                data-testid={`envelope-rolled-in-${envelope.category}`}
                sx={{
                  color: "var(--nmr-muted)",
                  fontSize: 13,
                  lineHeight: "18px",
                  fontWeight: 500,
                  fontVariantNumeric: "tabular-nums",
                }}
              >
                {formatMoney(envelope.rolled_in)}
              </Typography>
            </Box>
          ) : null}
          <Box sx={{ display: "grid", gap: 1, gridTemplateColumns: { xs: "1fr", sm: "1fr 1fr" } }}>
            {locked ? (
              <>
                <Box className="nmr-paper-box" sx={{ bgcolor: "var(--nmr-raised)", borderRadius: 2, p: 1.5 }}>
                  <Typography variant="overline">Originally budgeted</Typography>
                  <Typography
                    data-testid={`envelope-originally-${envelope.category}`}
                    sx={{ fontWeight: 700, fontVariantNumeric: "tabular-nums" }}
                  >
                    {formatMoney(envelope.originally_budgeted ?? 0)}
                  </Typography>
                </Box>
                <Box className="nmr-paper-box" sx={{ bgcolor: "var(--nmr-raised)", borderRadius: 2, p: 1.5 }}>
                  <Typography variant="overline">Added mid-month</Typography>
                  <Typography
                    data-testid={`envelope-added-${envelope.category}`}
                    sx={{ fontWeight: 700, fontVariantNumeric: "tabular-nums" }}
                  >
                    {formatMoney(envelope.added_mid_month ?? 0)}
                  </Typography>
                </Box>
              </>
            ) : null}
            <Box className="nmr-paper-box" sx={{ bgcolor: "var(--nmr-raised)", borderRadius: 2, p: 1.5 }}>
              <Typography variant="overline">Spent (cleared)</Typography>
              <Typography
                data-testid={`envelope-spent-cleared-${envelope.category}`}
                sx={{ fontWeight: 700, fontVariantNumeric: "tabular-nums" }}
              >
                {formatMoney(envelope.spent_cleared ?? envelope.spent)}
              </Typography>
              <Typography variant="caption">Posted this month</Typography>
            </Box>
            <Box className="nmr-paper-box" sx={{ bgcolor: "var(--nmr-raised)", borderRadius: 2, p: 1.5 }}>
              <Typography variant="overline">Pending (planned)</Typography>
              <Typography
                data-testid={`envelope-spent-planned-${envelope.category}`}
                sx={{ fontWeight: 700, fontVariantNumeric: "tabular-nums" }}
              >
                {formatMoney(envelope.spent_planned ?? 0)}
              </Typography>
              <Typography variant="caption">
                {pending.length === 0 ? "None this month" : `${pending.length} planned`}
              </Typography>
            </Box>
          </Box>
          <ClearedThisMonth rows={clearedLines} category={envelope.category} />
          <PendingLines rows={pending} category={envelope.category} />
          {activity.length === 0 ? (
            <Typography variant="caption">No activity this month</Typography>
          ) : null}
          {locked || !canWrite ? null : (
            <Box
              ref={ctaRef}
              className={action ? "nmr-sticky-cta" : undefined}
              data-testid={action ? `envelope-cta-${envelope.category}` : undefined}
              sx={{ display: "grid", gap: 1.5 }}
            >
              <Box sx={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 1.5 }}>
                <Typography variant="overline" component="span">
                  Assigned
                </Typography>
                <TextField
                  size="small"
                  value={draft}
                  onChange={(event) => changeDraft(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      event.preventDefault();
                      commit();
                    }
                  }}
                  inputProps={{ "aria-label": `${envelope.category} assigned`, inputMode: "decimal" }}
                  sx={{ width: 128, "& input": { textAlign: "right", fontWeight: 600 } }}
                />
              </Box>
              {assignedError ? (
                <Typography
                  role="alert"
                  data-testid={`envelope-assigned-error-${envelope.category}`}
                  sx={{ color: "var(--nmr-expense-text)", fontSize: 13, lineHeight: "18px" }}
                >
                  {assignedError}
                </Typography>
              ) : null}
              {overAssign && confirmOverAssign ? (
                <Box
                  className="nmr-paper-box"
                  data-testid="move-over-rta-confirm"
                  sx={{
                    display: "grid",
                    gap: 1,
                    px: 1.5,
                    py: 1.25,
                    borderRadius: "8px",
                    bgcolor: "var(--nmr-raised)",
                    borderLeft: `6px solid ${NMR.yellow}`,
                  }}
                >
                  <Typography sx={{ color: "var(--nmr-ink)", fontSize: 13, lineHeight: "18px" }}>
                    Moving {formatMoney(overAssign.move)} is more than Ready to assign (
                    {formatMoney(overAssign.readyToAssign)}). Ready to assign will become{" "}
                    {formatMoney(overAssign.nextReadyToAssign)}.
                  </Typography>
                  <Box sx={{ display: "flex", alignItems: "center", gap: 2 }}>
                    <Box
                      component="button"
                      type="button"
                      className="nmr-text-cta"
                      onClick={commit}
                    >
                      Move anyway
                    </Box>
                    <Box
                      component="button"
                      type="button"
                      className="nmr-text-cta nmr-text-cta--muted"
                      onClick={() => setConfirmOverAssign(false)}
                    >
                      Cancel
                    </Box>
                  </Box>
                </Box>
              ) : action ? (
                <Box sx={{ display: "grid", gap: 0.75, justifyItems: "start" }}>
                  <Button
                    className="nmr-secondary-button"
                    variant="outlined"
                    title={cover?.hint || undefined}
                    onClick={commit}
                    disabled={Boolean(cover) && !cover.enabled}
                    sx={
                      action.kind === "cover" && cover?.enabled
                        ? {
                            borderColor: NMR.coral,
                            color: "var(--nmr-expense-text)",
                            alignSelf: "start",
                            "&:hover": { borderColor: NMR.coral, bgcolor: "rgba(224, 74, 50, 0.08)" },
                          }
                        : { alignSelf: "start" }
                    }
                  >
                    {cover?.label ?? action.label}
                  </Button>
                  {cover?.hint ? (
                    <Typography
                      className="nmr-paper-box"
                      data-testid={`envelope-cover-hint-${envelope.category}`}
                      variant="caption"
                      component="p"
                      sx={{ color: "var(--nmr-muted)", bgcolor: "var(--nmr-raised)", borderRadius: 1, px: 1, py: 0.5 }}
                    >
                      {cover.hint}
                    </Typography>
                  ) : null}
                </Box>
              ) : null}
              {assignError ? (
                <Typography
                  role="alert"
                  data-testid={`envelope-assign-error-${envelope.category}`}
                  sx={{ color: "var(--nmr-expense-text)", fontSize: 13, lineHeight: "18px" }}
                >
                  {assignError}
                </Typography>
              ) : null}
            </Box>
          )}
        </Box>
      ) : null}
    </Card>
  );
}
