import { linkedDeleteMessage, linkedRegisterHint } from "./ledgerLink.js";

test("ordinary delete asks about this transaction", () => {
  expect(linkedDeleteMessage({ payee: "Wawa" })).toBe("Delete this transaction?");
});

test("linked delete names the counterpart account and payee", () => {
  expect(
    linkedDeleteMessage({
      payee: "Transfer to Business Checking",
      linked: {
        account_name: "Business Checking",
        payee: "Transfer from Personal Checking",
        amount: "300.00",
      },
    }),
  ).toBe(
    "This is linked to Transfer from Personal Checking on Business Checking. Deleting it will also remove that entry.",
  );
});

test("linked register hint names the other account", () => {
  expect(linkedRegisterHint({ payee: "Wawa" })).toBeNull();
  expect(
    linkedRegisterHint({
      linked: { account_name: "Business Checking" },
    }),
  ).toBe("Linked · Business Checking");
});
