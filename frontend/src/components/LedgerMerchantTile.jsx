import { flowDotForAmount } from "../flowDot.js";
import { matchMerchantTile } from "../merchantTiles.js";

function displaySrc(tile) {
  const match = String(tile.srcSet ?? "").match(/(\S+)\s+64w/);
  return match ? match[1] : tile.src;
}

export default function LedgerMerchantTile({ payee, category, entry }) {
  const tile = matchMerchantTile(payee, category);
  const dot = flowDotForAmount(entry?.amount);
  return (
    <span className="nmr-ledger-row__tile-wrap">
      <img
        className="nmr-ledger-row__merchant"
        data-testid="ledger-merchant-tile"
        src={displaySrc(tile)}
        srcSet={tile.srcSet}
        sizes="40px"
        width={40}
        height={40}
        alt={tile.alt}
      />
      {dot ? (
        <span
          className={`nmr-ledger-row__dot nmr-flow-swatch--${dot.kind}`}
          data-testid="ledger-flow-dot"
          data-flow={dot.kind}
          role="img"
          title={dot.name}
          aria-label={dot.name}
        />
      ) : null}
    </span>
  );
}
