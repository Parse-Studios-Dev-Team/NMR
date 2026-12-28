"""Load the Accountant instruction pack. Source of truth is the in-repo markdown.

``read_month_summary`` Ready to assign in that pack is the Budget-page figure
(NMR-462): a money string, including ``0.00``, the same number as
``GET /api/envelopes``. The pack must not describe that field as null.
"""

from pathlib import Path

INSTRUCTIONS_RELATIVE_PATH = "mcp-server/accountant/INSTRUCTIONS.md"


def instructions_path() -> Path:
    return Path(__file__).resolve().parents[1] / "accountant" / "INSTRUCTIONS.md"


def load_accountant_instructions() -> str:
    return instructions_path().read_text(encoding="utf-8")
