export function formatMoney(value) {
  const amount = Number(value);
  if (!Number.isFinite(amount)) {
    return String(value ?? "");
  }
  const abs = Math.abs(amount);
  const normalized = abs < 0.005 ? 0 : amount;
  const formatted = Math.abs(normalized).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${normalized < 0 ? "-" : ""}$${formatted}`;
}

export function formatSignedMoney(value) {
  const amount = Number(value);
  if (!Number.isFinite(amount) || amount <= 0) {
    return formatMoney(value);
  }
  return `+${formatMoney(amount)}`;
}
