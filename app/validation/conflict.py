"""Temporal parsing, staleness detection, and supersession handling."""

from __future__ import annotations

from datetime import datetime

from app.validation.schema import Fact, Message


def parse_date(date_str: str) -> datetime:
    """Parse dates in '16 Nov', '16 November', '16-11-2024', or '2024-11-16' formats."""
    cleaned = date_str.strip()
    formats = ("%d %b", "%d %B", "%d-%m-%Y", "%Y-%m-%d", "%d %b %Y", "%d %B %Y")
    for fmt in formats:
        try:
            dt = datetime.strptime(cleaned, fmt)
            if "%Y" not in fmt:
                dt = dt.replace(year=datetime.now().year)
            return dt
        except ValueError:
            continue
    raise ValueError(f"Unparseable date: {date_str}")


def _effective_date(msg: Message) -> datetime:
    if msg.effective_from:
        return parse_date(msg.effective_from)
    if msg.date:
        return parse_date(msg.date)
    return datetime.min


def check_staleness(
    new_fact: Fact,
    new_msg: Message,
    existing_fact: Fact,
    existing_msg: Message,
) -> tuple[bool, str | None]:
    """Return (True, reason) if new_fact's effective date is strictly older than existing_fact."""
    if not (new_msg.date or new_msg.effective_from) or not (
        existing_msg.date or existing_msg.effective_from
    ):
        return False, None

    new_effective = _effective_date(new_msg)
    existing_effective = _effective_date(existing_msg)

    if new_effective < existing_effective:
        return True, (
            f"Stale fact ({new_fact.key}): effective date {new_effective.date()} "
            f"older than existing {existing_effective.date()}"
        )
    return False, None


def handle_supersession(messages: list[Message]) -> list[Message]:
    """Remove earlier messages in the same affected areas when a later message sets supersedes=True."""
    superseded_ids: set[int] = set()
    for msg in messages:
        if msg.supersedes:
            for area in msg.affected_areas:
                for other in messages:
                    if other.id < msg.id and area in other.affected_areas:
                        superseded_ids.add(other.id)
    return [msg for msg in messages if msg.id not in superseded_ids]
