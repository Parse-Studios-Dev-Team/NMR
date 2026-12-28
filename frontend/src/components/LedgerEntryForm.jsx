import { Box, Button, Stack, Typography } from "@mui/material";
import { DrawerField } from "./Drawer.jsx";

function PendingAtBankField({ form, setForm }) {
  const cleared = form.status === "cleared";
  return (
    <Box component="label" sx={{ display: "flex", alignItems: "center", gap: 1 }}>
      <input
        type="checkbox"
        checked={!cleared && Boolean(form.processing)}
        disabled={cleared}
        onChange={(event) => setForm({ ...form, processing: event.target.checked })}
      />
      Pending at the bank
    </Box>
  );
}

export default function LedgerEntryForm({
  form,
  setForm,
  accounts,
  currentAccountId,
  categoryOptions,
  debtOptions,
  amountDirection,
  onAmountChange,
  onDateChange,
  onChooseDirection,
  onStatusChange,
  error,
}) {
  const directionHint =
    amountDirection === "out"
      ? "Money out. A minus leaves this account."
      : "Money in. A plus comes into this account.";
  const otherAccounts = accounts.filter(
    (item) => String(item.id) !== String(form.account_id || currentAccountId),
  );

  return (
    <Box data-testid="ledger-entry-form" sx={{ display: "grid", gap: 2 }}>
      <DrawerField
        label="Account"
        select
        value={form.account_id}
        onChange={(event) => {
          const accountId = event.target.value;
          setForm({
            ...form,
            account_id: accountId,
            transfer_account_id: form.transfer_account_id === accountId ? "" : form.transfer_account_id,
          });
        }}
        required
      >
        {accounts.map((item) => (
          <option key={item.id} value={item.id}>
            {item.name}
          </option>
        ))}
      </DrawerField>
      <DrawerField
        label="Name"
        value={form.payee}
        onChange={(event) => setForm({ ...form, payee: event.target.value })}
        required
      />
      <DrawerField
        label="Memo"
        value={form.memo}
        onChange={(event) => setForm({ ...form, memo: event.target.value })}
      />
      <Box sx={{ display: "grid", alignContent: "start", gap: 1 }}>
        <DrawerField
          label="Amount"
          value={form.amount}
          onChange={onAmountChange}
          required
        />
        <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13, lineHeight: "18px" }}>
          {directionHint}
        </Typography>
        {error ? (
          <Typography role="alert" sx={{ color: "var(--nmr-expense-text)", fontSize: 13, lineHeight: "18px" }}>
            {error}
          </Typography>
        ) : null}
        <Stack direction="row" spacing={1}>
          <Button
            type="button"
            size="small"
            variant={amountDirection === "out" ? "contained" : "outlined"}
            aria-pressed={amountDirection === "out"}
            onClick={() => onChooseDirection("out")}
          >
            Money out
          </Button>
          <Button
            type="button"
            size="small"
            variant={amountDirection === "in" ? "contained" : "outlined"}
            aria-pressed={amountDirection === "in"}
            onClick={() => onChooseDirection("in")}
          >
            Money in
          </Button>
        </Stack>
      </Box>
      <DrawerField
        label="Occurred on"
        type="date"
        value={form.occurred_on}
        onChange={onDateChange}
        required
      />
      <DrawerField
        label="Category"
        select
        value={form.category}
        onChange={(event) => setForm({ ...form, category: event.target.value })}
      >
        <option value="">Select…</option>
        {categoryOptions.map((name) => (
          <option key={name} value={name}>
            {name}
          </option>
        ))}
      </DrawerField>
      <DrawerField
        label="Transfer to"
        select
        value={form.transfer_account_id}
        onChange={(event) => {
          const transferAccountId = event.target.value;
          setForm({
            ...form,
            transfer_account_id: transferAccountId,
            category: transferAccountId && !form.category ? "Transfer" : form.category,
          });
        }}
      >
        <option value="">None</option>
        {otherAccounts.map((item) => (
          <option key={item.id} value={item.id}>
            {item.name}
          </option>
        ))}
      </DrawerField>
      <DrawerField
        label="Applies to debt"
        select
        value={form.debt_id}
        onChange={(event) => setForm({ ...form, debt_id: event.target.value })}
        helperText="Links this payment to the debt balance"
      >
        <option value="">None</option>
        {debtOptions.map((debt) => (
          <option key={debt.id} value={debt.id}>
            {debt.name}
          </option>
        ))}
      </DrawerField>
      <DrawerField label="Status" select value={form.status} onChange={onStatusChange}>
        <option value="planned">planned</option>
        <option value="cleared">cleared</option>
      </DrawerField>
      <PendingAtBankField form={form} setForm={setForm} />
    </Box>
  );
}
