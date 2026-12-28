/**
 * Local-only CSV / OFX / QFX statement parser and duplicate detector.
 * Parsed completely in the browser; never connects to a bank API.
 */

const HEADER_ALIASES = {
  occurred_on: "occurred_on",
  date: "occurred_on",
  "transaction date": "occurred_on",
  "trans date": "occurred_on",
  posted_on: "posted_on",
  "posted date": "posted_on",
  "post date": "posted_on",
  "posting date": "posted_on",
  posted: "posted_on",
  payee: "payee",
  description: "payee",
  name: "payee",
  merchant: "payee",
  memo: "memo",
  amount: "amount",
  amt: "amount",
  debit: "debit",
  withdrawal: "debit",
  credit: "credit",
  deposit: "credit",
  client_id: "client_id",
  transaction_id: "client_id",
  id: "client_id",
  fitid: "client_id",
  direction: "direction",
};

function simpleHash(text) {
  let hash = 2166136261;
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(16).padStart(8, "0");
}

export function normalizePayee(payee) {
  return String(payee || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim()
    .replace(/\s+/g, " ");
}

function parseDateValue(raw) {
  const text = String(raw || "").trim();
  if (!text) {
    return null;
  }
  const isoMatch = /^(\d{4})-(\d{2})-(\d{2})/.exec(text);
  if (isoMatch) {
    return `${isoMatch[1]}-${isoMatch[2]}-${isoMatch[3]}`;
  }
  const ofxMatch = /^(\d{4})(\d{2})(\d{2})/.exec(text);
  if (ofxMatch) {
    return `${ofxMatch[1]}-${ofxMatch[2]}-${ofxMatch[3]}`;
  }
  const slashMatch = /^(\d{1,2})\/(\d{1,2})\/(\d{2,4})$/.exec(text);
  if (slashMatch) {
    const mm = slashMatch[1].padStart(2, "0");
    const dd = slashMatch[2].padStart(2, "0");
    const yyyy = slashMatch[3].length === 2 ? `20${slashMatch[3]}` : slashMatch[3];
    return `${yyyy}-${mm}-${dd}`;
  }
  return null;
}

function parseMoneyNumber(raw) {
  let text = String(raw ?? "")
    .trim()
    .replace(/[$,\s]/g, "")
    .replace(/\u2212/g, "-");
  if (!text) {
    return null;
  }
  if (text.startsWith("(") && text.endsWith(")")) {
    text = `-${text.slice(1, -1).replace(/^-/, "")}`;
  }
  const num = Number(text);
  if (!Number.isFinite(num) || num === 0) {
    return null;
  }
  return Math.round(num * 100) / 100;
}

function splitCsvLine(line) {
  const cells = [];
  let current = "";
  let inQuotes = false;
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i];
    if (ch === '"') {
      if (inQuotes && line[i + 1] === '"') {
        current += '"';
        i += 1;
      } else {
        inQuotes = !inQuotes;
      }
    } else if (ch === "," && !inQuotes) {
      cells.push(current.trim());
      current = "";
    } else {
      current += ch;
    }
  }
  cells.push(current.trim());
  return cells;
}

function parseCsvContent(content) {
  const lines = String(content || "")
    .replace(/^\ufeff/, "")
    .split(/\r?\n/)
    .filter((line) => line.trim().length > 0);
  if (lines.length < 2) {
    throw new Error("CSV file needs a header row and at least one transaction.");
  }
  const headers = splitCsvLine(lines[0]);
  const colIndex = {};
  headers.forEach((rawHeader, idx) => {
    const canonical = HEADER_ALIASES[rawHeader.trim().toLowerCase()];
    if (canonical && colIndex[canonical] == null) {
      colIndex[canonical] = idx;
    }
  });
  if (colIndex.occurred_on == null && colIndex.posted_on == null) {
    throw new Error("CSV needs a Date column.");
  }
  if (colIndex.amount == null && colIndex.debit == null && colIndex.credit == null) {
    throw new Error("CSV needs an Amount column or Debit/Credit columns.");
  }

  const rows = [];
  const seen = new Map();
  for (let i = 1; i < lines.length; i += 1) {
    const cells = splitCsvLine(lines[i]);
    const cell = (name) => (colIndex[name] != null ? (cells[colIndex[name]] || "").trim() : "");
    const occurredRaw = cell("occurred_on") || cell("posted_on");
    const postedRaw = cell("posted_on") || occurredRaw;
    const occurredOn = parseDateValue(occurredRaw);
    const postedOn = parseDateValue(postedRaw) || occurredOn;
    if (!occurredOn) {
      continue;
    }

    let amount = null;
    if (colIndex.debit != null || colIndex.credit != null) {
      const debitVal = parseMoneyNumber(cell("debit"));
      const creditVal = parseMoneyNumber(cell("credit"));
      if (debitVal != null) {
        amount = -Math.abs(debitVal);
      } else if (creditVal != null) {
        amount = Math.abs(creditVal);
      }
    } else {
      amount = parseMoneyNumber(cell("amount"));
      const dir = cell("direction").toLowerCase();
      if (amount != null && ["debit", "out", "withdrawal"].includes(dir) && amount > 0) {
        amount = -amount;
      } else if (amount != null && ["credit", "in", "deposit"].includes(dir) && amount < 0) {
        amount = -amount;
      }
    }
    if (amount == null || amount === 0) {
      continue;
    }

    const payee = cell("payee") || cell("memo") || "Imported transaction";
    const memo = cell("memo") || null;
    const amountStr = amount.toFixed(2);
    let clientId = cell("client_id");
    if (!clientId) {
      const identity = `${occurredOn}|${postedOn}|${payee}|${amountStr}`;
      const count = (seen.get(identity) || 0) + 1;
      seen.set(identity, count);
      clientId = `csv-${simpleHash(`${identity}|${count}`)}`;
    }
    rows.push({
      client_id: clientId.slice(0, 255),
      payee: payee.slice(0, 255),
      amount: amountStr,
      occurred_on: occurredOn,
      posted_on: postedOn,
      memo: memo ? memo.slice(0, 255) : null,
    });
  }
  return rows;
}

function extractOfxTag(block, tag) {
  const xmlRegex = new RegExp(`<${tag}>([^<]+)</${tag}>`, "i");
  const xmlMatch = xmlRegex.exec(block);
  if (xmlMatch) {
    return xmlMatch[1].trim();
  }
  const sgmlRegex = new RegExp(`<${tag}>([^<\\r\\n]+)`, "i");
  const sgmlMatch = sgmlRegex.exec(block);
  return sgmlMatch ? sgmlMatch[1].trim() : "";
}

function parseOfxContent(content) {
  const text = String(content || "").replace(/^\ufeff/, "");
  const matches = [...text.matchAll(/<STMTTRN>([\s\S]*?)(?:<\/STMTTRN>|(?=<STMTTRN>|<\/BANKTRANLIST>|$))/gi)];
  const rows = [];
  const seen = new Map();

  for (const match of matches) {
    const block = match[1];
    const dtPosted = parseDateValue(extractOfxTag(block, "DTPOSTED"));
    const dtUser = parseDateValue(extractOfxTag(block, "DTUSER"));
    const occurredOn = dtUser || dtPosted;
    const postedOn = dtPosted || dtUser;
    if (!occurredOn) {
      continue;
    }
    const amount = parseMoneyNumber(extractOfxTag(block, "TRNAMT"));
    if (amount == null || amount === 0) {
      continue;
    }
    const name = extractOfxTag(block, "NAME");
    const memo = extractOfxTag(block, "MEMO");
    const payee = name || memo || "Imported transaction";
    const amountStr = amount.toFixed(2);
    let clientId = extractOfxTag(block, "FITID");
    if (!clientId) {
      const identity = `${occurredOn}|${postedOn}|${payee}|${amountStr}`;
      const count = (seen.get(identity) || 0) + 1;
      seen.set(identity, count);
      clientId = `ofx-${simpleHash(`${identity}|${count}`)}`;
    }
    rows.push({
      client_id: clientId.slice(0, 255),
      payee: payee.slice(0, 255),
      amount: amountStr,
      occurred_on: occurredOn,
      posted_on: postedOn,
      memo: memo && memo !== payee ? memo.slice(0, 255) : null,
    });
  }
  if (rows.length === 0) {
    throw new Error("No transactions found in this OFX/QFX file.");
  }
  return rows;
}

export function parseStatementFile(filename, content) {
  const ext = String(filename || "").split(".").pop()?.toUpperCase() || "";
  if (!["CSV", "OFX", "QFX"].includes(ext)) {
    throw new Error("Only CSV, OFX or QFX files can be imported.");
  }
  const rows = ext === "CSV" ? parseCsvContent(content) : parseOfxContent(content);
  const importKey = `local-${ext.toLowerCase()}-${simpleHash(`${filename}:${content.slice(0, 4096)}`)}`;
  return {
    filename,
    format: ext,
    importKey,
    rows,
  };
}

export function markDuplicates(rows = [], existingEntries = []) {
  const candidates = (existingEntries || []).filter(
    (entry) => entry && (entry.status === "cleared" || entry.processing || entry.source === "import"),
  );
  const claimed = new Set();

  return rows.map((row) => {
    const incomingCents = Math.round(Number(row.amount) * 100);
    const incomingPayee = normalizePayee(row.payee);
    const incomingDates = new Set([row.occurred_on, row.posted_on].filter(Boolean));
    let duplicate = false;
    for (let i = 0; i < candidates.length; i += 1) {
      if (claimed.has(i)) {
        continue;
      }
      const existing = candidates[i];
      if (Math.round(Number(existing.amount) * 100) !== incomingCents) {
        continue;
      }
      if (normalizePayee(existing.payee) !== incomingPayee) {
        continue;
      }
      const existingDates = [existing.occurred_on, existing.posted_on].filter(Boolean);
      if (existingDates.some((d) => incomingDates.has(d))) {
        claimed.add(i);
        duplicate = true;
        break;
      }
    }
    return { ...row, duplicate };
  });
}
