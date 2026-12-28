import { Link } from "react-router-dom";

export default function Wordmark({ height = 28, width, variant = "shell" }) {
  const src = variant === "signin" ? "/nmr-logo-light.svg" : "/nmr-logo.svg";
  return (
    <Link
      to="/"
      aria-label="No More Regret"
      className="nmr-wordmark"
      style={{
        display: "inline-flex",
        alignItems: "center",
        cursor: "pointer",
        lineHeight: 0,
        borderRadius: 6,
        textDecoration: "none",
        fontStyle: "normal",
      }}
    >
      <img
        src={src}
        alt="No More Regret"
        style={{
          height: width ? "auto" : height,
          width: width || "auto",
          maxWidth: "100%",
          display: "block",
        }}
      />
    </Link>
  );
}
