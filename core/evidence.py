"""Render only approved statements and their exceptions for policy citations."""

from core.guardrails import sanitize_output_markdown


def approved_text(entries, ids):
    by_id = {int(k["id"]): k for k in entries}
    parts = []
    for key in dict.fromkeys(ids):
        item = by_id[key]
        text = item["statement"].strip()
        for exception in item.get("exceptions") or []:
            if exception.strip() and exception.casefold() not in text.casefold():
                text += " Exception: " + exception.strip()
        parts.append(f"{sanitize_output_markdown(text)} [K:{key}]")
    return "\n\n".join(parts)
