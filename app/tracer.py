"""LLM call tracing, audit logging, and safe output/ file export."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.llm.client import TokenUsage
from app.validation.schema import PlanOutput, SecurityError

MAX_EXPORT_BYTES = 10 * 1024 * 1024  # 10 MB


def _safe_output_path(output_dir: Path, filename: str) -> Path:
    """Resolve filename strictly inside output_dir, rejecting path traversal."""
    if ".." in Path(filename).parts or Path(filename).is_absolute():
        raise SecurityError(f"Path traversal rejected: {filename}")
    output_dir.mkdir(parents=True, exist_ok=True)
    resolved_dir = output_dir.resolve()
    target = (resolved_dir / filename).resolve()
    if resolved_dir not in target.parents and target != resolved_dir:
        raise SecurityError(f"Path escapes output directory: {filename}")
    return target


class Tracer:
    """Records numbered LLM calls with exact model-reported token counts."""

    def __init__(self) -> None:
        self._entries: list[dict[str, Any]] = []
        self._seq: int = 0

    def next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def record_call(
        self,
        seq: int | None,
        model: str,
        area: str,
        usage: TokenUsage | None,
        input_text: str = "",
        output_text: str = "",
        run_id: str = "initial",
        duration_ms: float | None = None,
    ) -> dict[str, Any]:
        """Record a single LLM call. Uses 'not reported' if usage is None."""
        call_seq = seq if seq is not None else self.next_seq()
        if call_seq > self._seq:
            self._seq = call_seq

        tokens_in: int | str = usage.input if usage is not None else "not reported"
        tokens_out: int | str = usage.output if usage is not None else "not reported"
        tokens_total: int | str = usage.total if usage is not None else "not reported"

        entry: dict[str, Any] = {
            "seq": call_seq,
            "run_id": run_id,
            "model": model,
            "area": area,
            "input": input_text,
            "output": output_text,
            "input_length": len(input_text),
            "output_length": len(output_text),
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "tokens_total": tokens_total,
            "duration_ms": round(duration_ms, 2) if duration_ms is not None else None,
        }
        self._entries.append(entry)
        return entry

    def recorder(self, model: str, area: str, run_id: str):
        """Return the callback for one area and one run."""
        def record(prompt, output, usage, elapsed):
            self.record_call(None, model, area, usage, prompt, output, run_id, elapsed * 1000)
        return record

    def export(self) -> list[dict[str, Any]]:
        """Return a copy of all trace entries."""
        return list(self._entries)

    def totals(self, run_id: str | None = None) -> dict[str, int]:
        """Sum numeric token fields, skipping 'not reported' entries."""
        entries = (
            [e for e in self._entries if e.get("run_id") == run_id]
            if run_id is not None
            else self._entries
        )
        return {
            "tokens_in": sum(e["tokens_in"] for e in entries if isinstance(e["tokens_in"], int)),
            "tokens_out": sum(e["tokens_out"] for e in entries if isinstance(e["tokens_out"], int)),
            "tokens_total": sum(
                e["tokens_total"] for e in entries if isinstance(e["tokens_total"], int)
            ),
        }


class AuditLogger:
    """Append-only JSONL audit logger writing to output/audit.jsonl."""

    def __init__(self, output_dir: Path = Path("output"), filename: str = "audit.jsonl") -> None:
        self.path = _safe_output_path(output_dir, filename)

    @staticmethod
    def hash_prompt(prompt: str) -> str:
        return hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]

    def log_event(
        self,
        action: str,
        details: dict[str, Any],
        event_seq: int | None = None,
        msg_id: int | None = None,
        area: str | None = None,
        user_ip: str | None = None,
    ) -> None:
        """Append an audit record without logging sensitive credentials."""
        sanitized_details = {
            k: v
            for k, v in details.items()
            if "key" not in k.lower() and "secret" not in k.lower() and "token" not in k.lower()
        }
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event_seq": event_seq,
            "msg_id": msg_id,
            "user_ip": user_ip,
            "action": action,
            "area": area,
            "details": sanitized_details,
        }
        line = json.dumps(record) + "\n"
        with self.path.open("a", encoding="utf-8") as f:
            f.write(line)


def export_plan_and_trace(
    plan: PlanOutput,
    output_dir: Path = Path("output"),
    filename: str = "plan_and_trace.txt",
) -> Path:
    """Safely export PlanOutput text and latest_plan.json to output/."""
    target = _safe_output_path(output_dir, filename)
    text = plan.to_text()
    encoded = text.encode("utf-8")
    if len(encoded) > MAX_EXPORT_BYTES:
        raise ValueError(f"Export exceeds max 10 MB limit ({len(encoded)} bytes)")
    target.write_text(text, encoding="utf-8")

    # Persist structured snapshot so UI displays the last CLI or UI run.
    snapshot_path = _safe_output_path(output_dir, "latest_plan.json")
    snapshot_path.write_text(plan.to_json(), encoding="utf-8")
    return target
