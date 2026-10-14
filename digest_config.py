"""
digest_config.py — Configuration for the weekly nostr digest.

User-relevance profile (from profile.txt, gitignored) and digest tuning used to
score jobs. All values are env-overridable.
"""

import logging
import os
from pathlib import Path


# ─── Profile ─────────────────────────────────────────────────────────────────
# The real profile is personal, so it lives outside git: USER_PROFILE env var,
# else profile.txt next to this file (gitignored). The placeholder only shows
# the expected shape.
PROFILE_PATH = Path(__file__).parent / "profile.txt"
PLACEHOLDER_PROFILE = """\
<Name> — <role>, <years> years.
Strong: <skills, tools, platforms>.
Open to: <role types, sectors, organisations>.
Locations preferred: <countries / remote>.
NOT interested in: <role types to score low>.
"""


def _load_profile() -> str:
    if os.environ.get("USER_PROFILE"):
        return os.environ["USER_PROFILE"]
    if PROFILE_PATH.exists():
        return PROFILE_PATH.read_text()
    logging.getLogger(__name__).warning(
        f"No USER_PROFILE and no {PROFILE_PATH}: scoring against the placeholder profile"
    )
    return PLACEHOLDER_PROFILE


USER_PROFILE = _load_profile()

# ─── Digest tuning ───────────────────────────────────────────────────────────
DIGEST_WINDOW_DAYS = int(os.environ.get("DIGEST_WINDOW_DAYS", "7"))
DIGEST_TOP_N = int(os.environ.get("DIGEST_TOP_N", "8"))
DIGEST_MIN_SCORE = int(os.environ.get("DIGEST_MIN_SCORE", "5"))  # 0-10
