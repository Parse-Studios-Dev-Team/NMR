"""Droplet TLS is 1.3 with the hybrid key exchange and no weaker group."""

from pathlib import Path

CADDYFILE = Path(__file__).resolve().parents[2] / "deploy" / "droplet" / "Caddyfile"


def _site_blocks() -> list[str]:
    text = CADDYFILE.read_text(encoding="utf-8")
    blocks = []
    for name in ("app.example.com", "staging.example.com"):
        start = text.index(f"{name} {{")
        blocks.append(text[start : text.index("\n}\n", start)])
    return blocks


def test_both_sites_pin_tls13_and_the_hybrid_curve_only() -> None:
    blocks = _site_blocks()
    assert len(blocks) == 2
    for block in blocks:
        assert "protocols tls1.3 tls1.3" in block
        assert "curves x25519mlkem768" in block
        assert "tls1.2" not in block
        assert "secp256r1" not in block
        assert "x25519\n" not in block
        assert "curves x25519 " not in block
