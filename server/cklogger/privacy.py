"""Strips credentials from captured data before anything is stored.

The pattern is deliberately specific: the board's `answerToken` field is the
move you played, so a plain "token" match would throw away real data.
Keep in sync with SECRET_KEY in extension/inject.js.
"""

import re

SECRET_KEY = re.compile(
    r"verificationtoken|csrf|xsrf|passw|secret|cookie|^authoriz|"
    r"access_?token|auth_?token|refresh_?token|id_?token|api_?key|^token$",
    re.I,
)


def scrub(obj):
    """Drop anything that looks like a credential, at any depth."""
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items() if not SECRET_KEY.search(str(k))}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return obj
