import { useNavigate } from "react-router-dom";
import PrivacyGatePanel from "../zeroChrome/PrivacyGatePanel.jsx";

export default function PrivacyGateOnboardingPage() {
  const navigate = useNavigate();
  return (
    <section className="zc-screen" data-testid="privacy-gate-onboarding">
      <p className="zc-eyebrow">Privacy Gate · AI access</p>
      <h1 className="zc-title">Choose what your AI agent can see</h1>
      <p className="zc-lead">
        Pick your privacy level before connecting an MCP agent. NMR and Privacy Gate are free and
        local under AGPL-3.0. You can switch anytime in Settings.
      </p>
      <PrivacyGatePanel onSaved={() => navigate("/")} />
    </section>
  );
}
