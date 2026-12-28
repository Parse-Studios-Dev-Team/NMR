import { TextField } from "@mui/material";
import { MonthFieldIcon } from "../icons.jsx";

export default function MonthField({ label = "Month", value, onChange, sx, ...props }) {
  return (
    <TextField
      label={label}
      type="month"
      InputLabelProps={{ shrink: true }}
      value={value}
      onChange={onChange}
      className="nmr-month-field"
      InputProps={{
        endAdornment: (
          <span className="nmr-month-field__icon nmr-icon" aria-hidden>
            <MonthFieldIcon />
          </span>
        ),
      }}
      sx={sx}
      {...props}
    />
  );
}
