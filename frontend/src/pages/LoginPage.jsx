import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../auth/AuthContext.jsx";
import Wordmark from "../components/Wordmark.jsx";
import { pickSigninQuote } from "../signinQuotes.js";

export default function LoginPage({ quote: quoteProp }) {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [quote] = useState(() => quoteProp ?? pickSigninQuote());

  async function submit(event) {
    event.preventDefault();
    try {
      await login(username, password);
      navigate("/");
    } catch (err) {
      const detail = err.response?.data?.detail;
      if (typeof detail === "string" && detail) {
        setError(detail);
      } else if (!err.response) {
        setError("Cannot reach the API. Is the V2 backend running?");
      } else {
        setError("Invalid credentials");
      }
    }
  }

  return (
    <div
      className="nmr-signin"
      style={{
        minHeight: "100vh",
        background:
          "radial-gradient(1100px 620px at 88% -8%, rgba(255,214,120,.30), transparent 62%), radial-gradient(900px 520px at -6% 108%, rgba(14,154,167,.10), transparent 60%), linear-gradient(180deg, #FFFDF8 0%, #FFFDF8 55%, #F5FBF9 100%)",
        display: "grid",
        placeItems: "center",
        padding: 24,
        fontFamily: "var(--zc-font)",
      }}
    >
      <div
        data-testid="signin-card"
        style={{
          width: "100%",
          maxWidth: 960,
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))",
          borderRadius: 28,
          overflow: "hidden",
          background: "rgba(255,255,255,.86)",
          backdropFilter: "blur(24px)",
          boxShadow: "0 20px 60px -20px rgba(11,60,80,.22), 0 0 0 1px rgba(255,255,255,.85)",
        }}
      >
        <div
          data-testid="signin-quote-pane"
          style={{
            background: "#F8F1E1",
            color: "#00092B",
            padding: "44px 40px",
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
          }}
        >
          <div>
            <div style={{ color: "#DC1A6A", fontSize: 48, lineHeight: 1, fontWeight: 700, marginBottom: 12 }}>
              “
            </div>
            <blockquote
              style={{
                margin: 0,
                fontSize: 24,
                lineHeight: 1.3,
                fontWeight: 650,
                letterSpacing: "-0.02em",
                color: "#00092B",
              }}
            >
              {quote.text}
            </blockquote>
            <div style={{ width: 44, height: 3, background: "#DC1A6A", borderRadius: 2, margin: "24px 0 14px" }} />
            <div style={{ fontWeight: 650, color: "#00092B" }}>{quote.attribution}</div>
            <div style={{ fontSize: 13, color: "#425466", marginTop: 4 }}>{quote.source}</div>
          </div>
          <div style={{ fontSize: 11.5, color: "#5A6B7C", marginTop: 32 }}>
            Attributed · not an endorsement
          </div>
        </div>

        <form
          onSubmit={submit}
          style={{
            padding: "44px 40px",
            display: "flex",
            flexDirection: "column",
            justifyContent: "center",
            gap: 16,
          }}
        >
          <Wordmark height={24} variant="signin" />
          <h1 style={{ margin: "8px 0 0", fontSize: 32, fontWeight: 650, letterSpacing: "-0.03em", color: "#00092B" }}>
            Sign in
          </h1>
          <div className="zc-field" style={{ marginTop: 4 }}>
            <label htmlFor="login-username">Username</label>
            <input
              id="login-username"
              className="zc-input"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              required
              autoComplete="username"
            />
          </div>
          <div className="zc-field" style={{ marginTop: 4 }}>
            <label htmlFor="login-password">Password</label>
            <input
              id="login-password"
              type="password"
              className="zc-input"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
              autoComplete="current-password"
            />
          </div>
          {error ? (
            <p role="alert" className="zc-note zc-hib" style={{ margin: 0 }}>
              {error}
            </p>
          ) : null}
          <button
            type="submit"
            className="zc-tact primary"
            style={{ width: "100%", padding: "12px 18px", fontSize: 15, marginTop: 8 }}
          >
            Sign in
          </button>
        </form>
      </div>
    </div>
  );
}
