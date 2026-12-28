export function linkedDeleteMessage(entry) {
  const linked = entry?.linked;
  if (!linked?.payee || !linked?.account_name) {
    return "Delete this transaction?";
  }
  return (
    `This is linked to ${linked.payee} on ${linked.account_name}. ` +
    "Deleting it will also remove that entry."
  );
}

export function linkedRegisterHint(entry) {
  const name = entry?.linked?.account_name;
  if (!name) {
    return null;
  }
  return `Linked · ${name}`;
}
