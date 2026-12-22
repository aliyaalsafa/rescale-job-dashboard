"""Make names easier to display. They remain untrusted after cleanup."""

import unicodedata


# Direction marks, embeddings, overrides and isolates can reorder nearby text.
BIDI_CONTROLS = "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"


def sanitize_name(name: str) -> dict:
    """Cap the cleaned name at 80 Unicode code points and label it as data."""
    cleaned = "".join(
        " " if unicodedata.category(char) in {"Cc", "Zl", "Zp"} else char
        for char in name if char not in BIDI_CONTROLS
    )
    return {"untrusted_job_name": cleaned[:80], "name_truncated": len(cleaned) > 80}
