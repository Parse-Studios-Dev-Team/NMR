import { useEffect, useState } from "react";
import { Card, CardContent, Typography } from "@mui/material";
import useSWR from "swr";
import { plainApiDetail } from "../apiDetail.js";
import { canWriteLedger } from "../auth/roles.js";
import { formatMoney } from "../formatMoney.js";
import api, { swrAuthFetcher } from "../utils/apiClient.js";

function floorDetailText(detail) {
  return plainApiDetail(detail, "Could not save");
}

const FIELDS = [
  ["checking_threshold", "Checking threshold"],
  ["sweep_step", "Sweep step"],
];

export default function FloorPolicyCard() {
  const { data: me } = useSWR("/api/auth/me", swrAuthFetcher);
  const { data, mutate } = useSWR("/api/floor/policy", swrAuthFetcher);
  const [draft, setDraft] = useState(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");
  const canWrite = canWriteLedger(me?.role);

  useEffect(() => {
    if (data) {
      setDraft(data);
    }
  }, [data]);

  async function save(event) {
    event.preventDefault();
    if (!canWrite || !draft || saving) {
      return;
    }
    setSaving(true);
    setMessage("");
    try {
      const response = await api.put("/api/floor/policy", draft);
      await mutate(response.data, { revalidate: false });
      setMessage(`Saved ${formatMoney(response.data?.cash_floor)}`);
    } catch (error) {
      const kept = data?.cash_floor ?? data?.opening_amount;
      const keptText = kept != null && kept !== "" ? ` The saved floor is still ${formatMoney(kept)}.` : "";
      setMessage(`Not saved. ${floorDetailText(error.response?.data?.detail)}.${keptText}`);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card data-testid="floor-policy">
      <CardContent sx={{ display: "grid", gap: 1.25 }}>
        <Typography sx={{ fontWeight: 700, fontSize: 16 }}>Floor rules</Typography>
        <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13, lineHeight: "18px" }}>
          One cash floor across Home, Cash flow, Envelopes, and Export. Checking threshold and sweep
          step are reminders only. The floor is not a transfer, and it does not change Envelopes
          or the checking balance.
        </Typography>
        <BoxForm draft={draft} canWrite={canWrite} saving={saving} onChange={setDraft} onSubmit={save} />
        {message ? (
          <Typography sx={{ fontSize: 13, fontWeight: 600 }}>{message}</Typography>
        ) : null}
      </CardContent>
    </Card>
  );
}

const inputStyle = {
  font: "inherit",
  fontWeight: 500,
  padding: "8px 10px",
  borderRadius: 10,
  border: "1px solid var(--nmr-disabled-border)",
  width: "100%",
  boxSizing: "border-box",
};

function BoxForm({ draft, canWrite, saving, onChange, onSubmit }) {
  if (!draft) {
    return null;
  }
  return (
    <form onSubmit={onSubmit} style={{ display: "grid", gap: 14, maxWidth: 520 }}>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: 12 }}>
        {FIELDS.map(([key, label]) => (
          <label key={key} style={{ display: "grid", gap: 4, fontSize: 13, fontWeight: 600 }}>
            {label}
            <input
              aria-label={label}
              inputMode="decimal"
              value={draft[key] ?? ""}
              disabled={!canWrite}
              onChange={(event) => onChange({ ...draft, [key]: event.target.value })}
              style={inputStyle}
            />
          </label>
        ))}
        <label style={{ display: "grid", gap: 4, fontSize: 13, fontWeight: 600 }}>
          Cash floor
          <input
            aria-label="Cash floor"
            inputMode="decimal"
            value={draft.cash_floor ?? draft.opening_amount ?? ""}
            disabled={!canWrite}
            onChange={(event) =>
              onChange({
                ...draft,
                cash_floor: event.target.value,
              })
            }
            style={inputStyle}
          />
        </label>
        <label style={{ display: "grid", gap: 4, fontSize: 13, fontWeight: 600 }}>
          Opening date
          <input
            aria-label="Opening date"
            type="date"
            value={draft.opening_on ?? ""}
            disabled={!canWrite}
            onChange={(event) => onChange({ ...draft, opening_on: event.target.value })}
            style={inputStyle}
          />
        </label>
      </div>
      {canWrite ? (
        <button
          type="submit"
          className="nmr-btn-primary"
          disabled={saving}
          style={{
            justifySelf: "start",
            borderRadius: 12,
            padding: "9px 16px",
            font: "inherit",
            fontWeight: 600,
            cursor: saving ? "default" : "pointer",
          }}
        >
          Save floor rules
        </button>
      ) : null}
    </form>
  );
}
