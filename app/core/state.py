"""Event-sourced state management and crash recovery."""

from __future__ import annotations

import copy
import json
import logging
import os
import pickle
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from app.core.constraints import Constraint
from app.validation.schema import (
    AreaResult,
    Camp,
    Fund,
    MedicalAllocation,
    Road,
    ShiftSlot,
    Vehicle,
)

logger = logging.getLogger(__name__)


@dataclass
class Event:
    """Immutable audit/state event stored in the append-only event log."""

    seq: int
    timestamp: datetime
    msg_id: int | None
    type: Literal["apply", "reject", "revert"]
    area: str | None
    data: dict[str, Any]
    rule_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "timestamp": self.timestamp.isoformat(),
            "msg_id": self.msg_id,
            "type": self.type,
            "area": self.area,
            "data": self.data,
            "rule_id": self.rule_id,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Event:
        return cls(
            seq=int(d["seq"]),
            timestamp=datetime.fromisoformat(d["timestamp"]),
            msg_id=d.get("msg_id"),
            type=d["type"],
            area=d.get("area"),
            data=d.get("data", {}),
            rule_id=d.get("rule_id"),
        )


class EventLog:
    """Thread-safe, atomic append-only JSONL event log."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._file_lock = threading.Lock()
        self._events: list[Event] = self.replay() if path.exists() else []

    def next_seq(self) -> int:
        return (self._events[-1].seq + 1) if self._events else 1

    def append(self, event: Event) -> None:
        """Atomically append an event to disk using temp file + fsync + replace."""
        with self._file_lock:
            existing_lines = ""
            if self.path.exists():
                existing_lines = self.path.read_text(encoding="utf-8")

            new_line = json.dumps(event.to_dict()) + "\n"
            temp_file = self.path.with_suffix(".tmp")
            with temp_file.open("w", encoding="utf-8") as f:
                f.write(existing_lines)
                f.write(new_line)
                f.flush()
                os.fsync(f.fileno())
            temp_file.replace(self.path)
            self._events.append(event)

    def replay(self) -> list[Event]:
        """Read all events from disk in sequence order."""
        if not self.path.exists():
            return []
        events: list[Event] = []
        with self.path.open("r", encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if stripped:
                    events.append(Event.from_dict(json.loads(stripped)))
        return sorted(events, key=lambda e: e.seq)


@dataclass
class State:
    """Projected operational state for all six relief areas."""

    family_count: int = 0
    people_per_family: float = 0.0
    ration_kg_day: float = 0.0
    ration_rate: float = 0.0
    food_cost: int = 0
    volunteers: int = 0
    volunteer_max_hours: float | None = None
    operation_start: str | None = None
    women_children_ratio: float | None = None
    bedding_kit_cost: float | None = None
    medicine_pack_cost: float | None = None
    camp_open: float | None = None
    camp_close: float | None = None
    shift_hours: float | None = None
    volunteers_per_shift: int = 0
    doctor_cutoff: float | None = None
    doctor_max_hours: float | None = None
    latest_message_date: str | None = None
    last_message_id: int = 0
    ration_rates: list[dict[str, Any]] = field(default_factory=list)
    operation_days: int = 5
    camps: dict[str, Camp] = field(default_factory=dict)
    funds: dict[str, Fund] = field(default_factory=dict)
    vehicles: dict[str, Vehicle] = field(default_factory=dict)
    roads: dict[str, Road] = field(default_factory=dict)
    medical_allocations: list[MedicalAllocation] = field(default_factory=list)
    shifts: list[ShiftSlot] = field(default_factory=list)
    constraints: list[Constraint] = field(default_factory=list)
    provenance: dict[str, list[int]] = field(default_factory=dict)
    fact_history: dict[str, dict[str, Any]] = field(default_factory=dict)
    rejections: list[dict[str, Any]] = field(default_factory=list)
    blockers: list[dict[str, Any]] = field(default_factory=list)
    area_results: dict[str, AreaResult] = field(default_factory=dict, repr=False)

    def copy(self) -> State:
        """Deep copy for isolated validation before commit."""
        return copy.deepcopy(self)


def apply_event(state: State, event: Event) -> None:
    """Apply a single 'apply' event to state."""
    area = event.area
    data = event.data

    if area == "facts":
        for k, v in data.items():
            if hasattr(state, k):
                setattr(state, k, v)
    elif area == "shelter":
        camp_name = data.get("camp_name")
        if camp_name:
            camp = state.camps.get(camp_name)
            if camp is None:
                camp = Camp(name=camp_name, capacity=int(data.get("capacity", 0)))
                state.camps[camp_name] = camp
            if "allocated" in data:
                camp.allocated = int(data["allocated"])
            if "capacity" in data:
                camp.capacity = int(data["capacity"])
            if "vehicle_accessible" in data:
                camp.vehicle_accessible = bool(data["vehicle_accessible"])
    elif area == "food":
        if "rate" in data:
            state.ration_rate = float(data["rate"])
        if "ration_kg_day" in data:
            state.ration_kg_day = float(data["ration_kg_day"])
        if "food_cost" in data:
            state.food_cost = int(data["food_cost"])
    elif area == "transport":
        vname = data.get("vehicle_name")
        if vname and vname in state.vehicles:
            if "load" in data:
                state.vehicles[vname].load = int(data["load"])
    elif area == "budget":
        pool = data.get("pool")
        if pool and pool in state.funds and "spent" in data:
            state.funds[pool].spent = int(data["spent"])
    elif area == "shifts":
        if "volunteers" in data:
            state.volunteers = int(data["volunteers"])

    if event.msg_id is not None and area:
        state.provenance.setdefault(area, [])
        if event.msg_id not in state.provenance[area]:
            state.provenance[area].append(event.msg_id)


def project(events: list[Event]) -> State:
    """Build current state by replaying events in sequence order."""
    state = State()
    for event in sorted(events, key=lambda e: e.seq):
        if event.type == "apply":
            apply_event(state, event)
    return state


def save_latest_state(state: State, output_dir: Path = Path("output")) -> None:
    """Persist full State snapshot so --serve and CLI share identical state."""
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / "latest_state.pkl"
    tmp = output_dir / "latest_state.tmp"
    with tmp.open("wb") as f:
        pickle.dump(state, f)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(target)


def load_latest_state(output_dir: Path = Path("output")) -> State | None:
    """Load persisted State snapshot if available."""
    target = output_dir / "latest_state.pkl"
    if not target.exists():
        return None
    try:
        with target.open("rb") as f:
            loaded = pickle.load(f)
        return loaded if isinstance(loaded, State) else None
    except Exception as exc:
        logger.warning("Failed to load %s: %s", target, exc)
        return None


def resume_from_crash(state_path: Path = Path("state.json")) -> State:
    """Replay state.json on startup; back up corrupted files and return fresh State."""
    if not state_path.exists():
        return State()
    try:
        log = EventLog(state_path)
        events = log.replay()
        return project(events)
    except Exception as exc:
        backup = state_path.with_name(f"{state_path.name}.backup")
        state_path.replace(backup)
        logger.error("State corrupted, moved to %s: %s", backup, exc)
        return State()
