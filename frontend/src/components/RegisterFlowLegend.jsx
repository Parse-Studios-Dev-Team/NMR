import { FLOW_DOTS } from "../flowDot.js";

export default function RegisterFlowLegend() {
  return (
    <ul className="nmr-flow-legend" data-testid="register-flow-legend">
      {FLOW_DOTS.map((dot) => (
        <li key={dot.kind} className="nmr-flow-legend__item">
          <span
            className={`nmr-flow-legend__dot nmr-flow-swatch--${dot.kind}`}
            data-testid="register-flow-legend-dot"
            aria-hidden="true"
          />
          <span>{dot.label}</span>
        </li>
      ))}
    </ul>
  );
}
