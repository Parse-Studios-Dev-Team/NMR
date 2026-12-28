import { Box, CircularProgress, Collapse, Typography } from "@mui/material";
import { linkedRegisterHint } from "../ledgerLink.js";
import { CATEGORY_STATUS_SEPARATOR } from "../registerRow.js";
import { NMR } from "../theme.js";
import { suggestionSourceLabel } from "../suggestionSource.js";

function PaperLink({ className, children, onClick, disabled }) {
  return (
    <Box
      component="button"
      type="button"
      className={className}
      disabled={disabled}
      onClick={onClick}
    >
      {children}
    </Box>
  );
}

export default function RegisterEntryDetails({
  entry,
  category,
  statusLabel,
  suggestion,
  selected,
  canWrite,
  confirming,
  splitsOpen,
  onToggleSplits,
  onRename,
  onEdit,
  onConfirm,
  onDelete,
  onUndo,
}) {
  const hint = linkedRegisterHint(entry);
  return (
    <Box className="nmr-ledger-row__body">
      <Box className="nmr-ledger-row__main">
        <Typography
          className="nmr-ledger-row__payee"
          noWrap
          sx={{
            fontFamily: '"IBM Plex Sans", var(--nmr-font)',
            fontSize: "15px",
            lineHeight: "20px",
            fontWeight: 600,
            color: "var(--nmr-register-ink)",
          }}
        >
          {entry.payee}
        </Typography>
        {entry.memo ? (
          <Typography
            className="nmr-ledger-row__desc"
            title={entry.memo}
            noWrap
            sx={{
              display: "block",
              maxWidth: "100%",
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
            }}
          >
            {entry.memo}
          </Typography>
        ) : null}
      </Box>
      <Typography
        className="nmr-ledger-row__meta"
        data-testid="ledger-row-category-status"
        sx={{
          fontFamily: '"IBM Plex Sans", var(--nmr-font)',
          fontSize: "12.5px",
          lineHeight: "16px",
          fontWeight: 400,
          color: "var(--nmr-register-muted)",
        }}
      >
        <Box component="span" data-testid="ledger-row-category" className="nmr-ledger-row__category">
          {category}
        </Box>
        <Box component="span" className="nmr-ledger-row__sep">
          {CATEGORY_STATUS_SEPARATOR}
        </Box>
        <Box component="span" data-testid="ledger-row-status">
          {statusLabel}
        </Box>
        {hint ? <Box component="span">{` ${hint}`}</Box> : null}
      </Typography>
      {!entry.splits?.length && suggestion?.ok ? (
        <>
          <Typography className="nmr-ledger-row__desc" sx={{ color: "var(--nmr-ink)", boxShadow: `inset 0 -3px 0 ${NMR.yellow}` }} noWrap>
            Suggested: {suggestion.category}
            {suggestion.model_available ? " (model)" : ""}
          </Typography>
          {selected && suggestion.reason ? (
            <Typography className="nmr-ledger-row__meta">{suggestion.reason}</Typography>
          ) : null}
          {selected && suggestionSourceLabel(suggestion) ? (
            <Typography className="nmr-ledger-row__meta" data-testid="suggestion-source">
              {suggestionSourceLabel(suggestion)}
            </Typography>
          ) : null}
        </>
      ) : null}
      {entry.splits?.length > 1 ? (
        <>
          <PaperLink
            className="nmr-paper-link nmr-paper-link--quiet"
            onClick={(event) => {
              event.stopPropagation();
              onToggleSplits(entry.id);
            }}
          >
            Splits
          </PaperLink>
          <Collapse in={Boolean(splitsOpen)}>
            {entry.splits.map((split) => (
              <Typography key={`${split.category}-${split.amount}`} className="nmr-ledger-row__meta">
                {split.category} {split.amount}
              </Typography>
            ))}
          </Collapse>
        </>
      ) : null}
      <Box className="nmr-ledger-row__actions">
        {canWrite ? (
          <>
            <PaperLink
              className="nmr-paper-link nmr-paper-link--edit nmr-row-action"
              onClick={(event) => {
                event.stopPropagation();
                onRename(entry);
              }}
            >
              Rename
            </PaperLink>
            <PaperLink
              className="nmr-paper-link nmr-paper-link--quiet nmr-paper-link--touch nmr-row-action"
              onClick={(event) => {
                event.stopPropagation();
                onEdit(entry);
              }}
            >
              Edit
            </PaperLink>
          </>
        ) : null}
        {canWrite && !entry.splits?.length && suggestion?.ok ? (
          <PaperLink
            className="nmr-paper-link nmr-paper-link--quiet"
            disabled={confirming}
            onClick={(event) => onConfirm(event, entry, suggestion)}
          >
            {confirming ? <CircularProgress size={14} color="inherit" aria-label="Saving" /> : null}
            Confirm {suggestion.category}
          </PaperLink>
        ) : null}
        {canWrite && entry.payee === "Bank balance correction" && onUndo ? (
          <PaperLink
            className="nmr-paper-link nmr-paper-link--quiet"
            onClick={(event) => onUndo(event, entry)}
          >
            Undo
          </PaperLink>
        ) : null}
        {canWrite ? (
          <PaperLink
            className="nmr-paper-link nmr-paper-link--delete nmr-paper-link--touch nmr-row-action"
            onClick={(event) => onDelete(event, entry)}
          >
            Delete
          </PaperLink>
        ) : null}
      </Box>
    </Box>
  );
}
