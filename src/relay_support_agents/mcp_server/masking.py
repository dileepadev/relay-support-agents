"""Data minimization and spotlighting for tool output (design §8.3, §8.5).

Tools return only what an agent needs: masked contact details, the last 4 digits of a card,
and text written by other people wrapped in `<tool_data>` so the agent treats it as data.
"""

import re

_TAG = re.compile(r"</?\s*tool_data\b[^>]*>", re.IGNORECASE)


def mask_email(email: str) -> str:
    """`dana.lee@example.com` -> `d***@example.com`."""
    local, _, domain = email.partition("@")
    if not domain:
        return "***"
    return f"{local[:1]}***@{domain}"


def mask_phone(phone: str | None) -> str | None:
    """Keep the last 2 digits only: `+1 555 010 4412` -> `***12`."""
    if phone is None:
        return None
    digits = [char for char in phone if char.isdigit()]
    if len(digits) < 2:
        return "***"
    return "***" + "".join(digits[-2:])


def spotlight(source: str, text: str) -> str:
    """Wrap untrusted text in `<tool_data>`, removing any tag that could close it early."""
    return f'<tool_data source="{source}">{_TAG.sub("", text)}</tool_data>'
