import { TextField } from "@mui/material";

export default function AccountSelect({ accounts, account, onChange }) {
  if (!accounts.length) {
    return null;
  }
  return (
    <TextField
      className="nmr-account-select"
      label="Account"
      select
      size="small"
      SelectProps={{ native: true }}
      value={account ? String(account.id) : ""}
      onChange={(event) => onChange(event.target.value)}
    >
      {accounts.map((item) => (
        <option key={item.id} value={item.id}>
          {item.name}
        </option>
      ))}
    </TextField>
  );
}
