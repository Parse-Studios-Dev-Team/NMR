import { useRef, useState } from "react";
import { markDuplicates, parseStatementFile } from "../statementParser.js";
import api from "../utils/apiClient.js";
import { useRunway } from "./RunwayContext.jsx";

const BATCH_CHUNK_SIZE = 100;

function readFileText(file) {
  if (typeof file.text === "function") {
    return file.text();
  }
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("Could not read file."));
    reader.readAsText(file);
  });
}

export default function LocalImportPanel({ compact = false, onImported }) {
  const { accounts, account, showToast, refreshAll } = useRunway();
  const [targetAccountId, setTargetAccountId] = useState(() => (account?.id ? String(account.id) : ""));
  const [dragOver, setDragOver] = useState(false);
  const [parsed, setParsed] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [committedCount, setCommittedCount] = useState(null);
  const fileInputRef = useRef(null);

  const resolvedAccountId = targetAccountId || (account?.id ? String(account.id) : accounts[0]?.id ? String(accounts[0].id) : "");
  const selectedAccount = accounts.find((item) => String(item.id) === resolvedAccountId) || account;

  async function processFile(file) {
    if (!file) {
      return;
    }
    setError("");
    setCommittedCount(null);
    try {
      const content = await readFileText(file);
      const result = parseStatementFile(file.name, content);
      let existingEntries = [];
      if (resolvedAccountId) {
        try {
          const response = await api.get("/api/ledger", {
            params: { account_id: resolvedAccountId, limit: 500 },
          });
          existingEntries = response.data?.entries || [];
        } catch {
          existingEntries = [];
        }
      }
      const rows = markDuplicates(result.rows, existingEntries);
      setParsed({ ...result, rows });
    } catch (err) {
      setParsed(null);
      setError(err?.message || "Only CSV, OFX or QFX files can be imported.");
    }
  }

  async function commitImport() {
    if (!parsed || !resolvedAccountId || busy) {
      return;
    }
    const freshRows = parsed.rows.filter((row) => !row.duplicate);
    if (freshRows.length === 0) {
      showToast("All rows in this file are already in your ledger.");
      return;
    }
    setBusy(true);
    setError("");
    let totalCreated = 0;
    let totalSkipped = 0;
    const totalChunks = Math.ceil(freshRows.length / BATCH_CHUNK_SIZE);
    try {
      for (let start = 0; start < freshRows.length; start += BATCH_CHUNK_SIZE) {
        const chunk = freshRows.slice(start, start + BATCH_CHUNK_SIZE);
        const response = await api.post("/api/ledger/batch", {
          account_id: Number(resolvedAccountId),
          import_key: parsed.importKey,
          default_status: "cleared",
          entries: chunk.map((row) => ({
            client_id: row.client_id,
            payee: row.payee,
            amount: row.amount,
            occurred_on: row.occurred_on,
            posted_on: row.posted_on,
            memo: row.memo,
          })),
        });
        totalCreated += response.data?.created?.length ?? chunk.length;
        totalSkipped += (response.data?.existing?.length ?? 0) + (response.data?.matched_existing ?? 0);
      }
      setCommittedCount(totalCreated);
      const skippedNote = totalSkipped > 0 ? ` (${totalSkipped} already matched)` : "";
      showToast(
        `Imported ${totalCreated} transaction${totalCreated === 1 ? "" : "s"}${skippedNote} into ${selectedAccount?.name || "account"}`,
      );
      await refreshAll();
      onImported?.(totalCreated);
    } catch (err) {
      const detail = err?.response?.data?.detail;
      const reason = typeof detail === "string" && detail.trim() ? detail : "Could not save imported transactions.";
      if (totalCreated > 0) {
        setError(
          `Imported ${totalCreated} of ${freshRows.length} transactions across ${totalChunks} batches before an error stopped the rest: ${reason}`,
        );
        await refreshAll();
      } else {
        setError(reason);
      }
    } finally {
      setBusy(false);
    }
  }

  const newCount = parsed ? parsed.rows.filter((r) => !r.duplicate).length : 0;
  const dupCount = parsed ? parsed.rows.length - newCount : 0;

  return (
    <div data-testid="local-import-panel">
      {accounts.length > 0 ? (
        <div className="zc-field" style={{ marginTop: 0, marginBottom: 12 }}>
          <label htmlFor="zc-import-account">Import into account</label>
          <select
            id="zc-import-account"
            className="zc-sel"
            value={resolvedAccountId}
            onChange={(event) => {
              setTargetAccountId(event.target.value);
              setParsed(null);
              setCommittedCount(null);
            }}
          >
            {accounts.map((item) => (
              <option key={item.id} value={String(item.id)}>
                {item.name}
              </option>
            ))}
          </select>
        </div>
      ) : null}

      <div
        className={`zc-drop${dragOver ? " over" : ""}`}
        style={compact ? { padding: "24px 16px" } : undefined}
        onDragOver={(event) => {
          event.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragOver(false);
          processFile(event.dataTransfer.files?.[0]);
        }}
        onClick={(event) => {
          if (event.target.closest("button")) {
            return;
          }
          fileInputRef.current?.click();
        }}
      >
        <div className="zc-big">Drag a statement file here</div>
        <div className="zc-sm">
          or choose a local file: <span className="zc-fmt">CSV</span>
          <span className="zc-fmt">OFX</span>
          <span className="zc-fmt">QFX</span>
        </div>
        <div style={{ display: "flex", gap: 8, justifyContent: "center", flexWrap: "wrap" }}>
          <button
            type="button"
            className="zc-tact"
            onClick={() => fileInputRef.current?.click()}
          >
            Choose statement file
          </button>
        </div>
        <input
          ref={fileInputRef}
          type="file"
          accept=".csv,.ofx,.qfx"
          className="zc-sr"
          aria-label="Choose a local statement file"
          onChange={(event) => {
            processFile(event.target.files?.[0]);
            event.target.value = "";
          }}
        />
      </div>

      {error ? (
        <p role="alert" className="zc-note zc-hib">
          {error}
        </p>
      ) : null}

      {parsed ? (
        <div className="zc-preview" aria-live="polite">
          <div className="zc-kv">
            <span>File</span>
            <b>
              {parsed.filename} · {parsed.format}
            </b>
          </div>
          <div className="zc-kv">
            <span>Account</span>
            <b>{selectedAccount?.name || "—"}</b>
          </div>
          <div className="zc-kv">
            <span>Duplicate check</span>
            <b>
              <span className="zc-new">{newCount} new</span> ·{" "}
              <span className="zc-dup">{dupCount} already imported</span>
            </b>
          </div>
          <table style={{ marginTop: 10 }}>
            <thead>
              <tr>
                <th>Date</th>
                <th>Description</th>
                <th style={{ textAlign: "right" }}>Amount</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {parsed.rows.slice(0, 12).map((row) => (
                <tr key={row.client_id}>
                  <td>{row.occurred_on}</td>
                  <td>{row.payee}</td>
                  <td style={{ textAlign: "right" }} className="zc-num">
                    {row.amount}
                  </td>
                  <td className={row.duplicate ? "zc-dup" : "zc-new"}>
                    {row.duplicate ? "Duplicate · skip" : "New"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {parsed.rows.length > 12 ? (
            <p className="zc-note">Showing first 12 of {parsed.rows.length} rows.</p>
          ) : null}
          <div className="zc-tools">
            <button
              type="button"
              className="zc-tact primary"
              disabled={busy || newCount === 0 || committedCount !== null}
              onClick={commitImport}
            >
              {committedCount !== null
                ? `Imported ${committedCount} ✓`
                : busy
                  ? "Importing…"
                  : `Add ${newCount} new transaction${newCount === 1 ? "" : "s"}`}
            </button>
          </div>
          <p className="zc-note">
            Parsed locally in your browser and saved directly to your local NMR ledger. No bank login is ever requested.
          </p>
        </div>
      ) : null}
    </div>
  );
}
