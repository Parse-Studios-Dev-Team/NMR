const ACCOUNT_NAME = /^(?=.*[A-Za-z])[A-Za-z0-9][A-Za-z0-9 &'.,-]{1,78}$/;

export function accountNameError(name) {
  const cleaned = String(name || "").trim().replace(/\s+/g, " ");
  if (!ACCOUNT_NAME.test(cleaned)) {
    return "Use a real account name, at least two characters, with a letter.";
  }
  return "";
}
