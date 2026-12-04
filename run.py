"""Single-command CLI and core 8-stage pipeline orchestration."""

from __future__ import annotations

import asyncio
import importlib
import json
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.constraints import AREA_NAMES, Constraint
from app.core.dependency_graph import check_cycles, get_affected_areas
from app.core.state import Event, EventLog, State, resume_from_crash, save_latest_state
from app.llm.client import CallBudget, LLMProvider, call_with_retry, create_provider
from app.llm.mapper import UnmappedConstraint, try_map
from app.llm.reader import create_reading_prompt, parse_reader_output
from app.solvers.transport import vehicle_labels
from app.tracer import AuditLogger, Tracer, export_plan_and_trace
from app.validation.authority import RoleRegistry, check_authority
from app.validation.conflict import check_staleness, parse_date
from app.validation.feasibility import check_feasibility
from app.validation.schema import (
    AreaResult,
    Camp,
    ConstraintSchema,
    Fact,
    Fund,
    Message,
    PlanOutput,
    Road,
    Vehicle,
    sanitize_input,
)


def _load_solver_runner():
    """Import Adeel's concurrent solver runner if available."""
    try:
        mod = importlib.import_module("app.solvers.base")
        return getattr(mod, "run_solvers_concurrently")
    except (ImportError, AttributeError):
        return None


async def _execute_solvers(
    areas: list[str],
    state: State,
    constraints: list[Constraint],
    deadline: float = 45.0,
) -> dict[str, AreaResult]:
    runner = _load_solver_runner()
    if runner is not None:
        return await runner(areas, state, constraints, deadline)

    # Fallback placeholder until Adeel's app/solvers/ modules are wired in.
    return {
        area: AreaResult(
            area=area,
            allocations={"status": "solver_pending"},
            cost=0,
            provenance={area: state.provenance.get(area, [])},
        )
        for area in areas
    }


def _apply_fact_to_state(state: State, fact: Fact, msg: Message) -> str | None:
    """Apply a single validated fact onto candidate state; return dependency key."""
    key = fact.key
    val = fact.value

    if key == "family_count":
        policies = (*state.constraints, *msg.constraints)
        higher = any(c.type == "priority" and c.subject == "family_count" and c.value == "higher"
                     for c in policies)
        state.family_count = max(state.family_count, int(val)) if higher else int(val)
        return "family_count"
    if key == "people_per_family":
        state.people_per_family = float(val)
        return "family_count"
    if key == "ration_kg_day":
        state.ration_kg_day = float(val)
        return "ration_rate"
    if key == "rate":
        if msg.effective_from:
            effective = parse_date(msg.effective_from).date().isoformat()
            state.ration_rates.append({"effective_from": effective, "value": float(val)})
        else:
            state.ration_rate = float(val)
        return "ration_rate"
    if key == "camp_capacity":
        camp = state.camps.setdefault(fact.subject, Camp(name=fact.subject, capacity=int(val)))
        camp.capacity = int(val)
        return "camp_capacity"
    if key == "fund":
        pool = fact.subject.strip().lower()
        release = val.get("release_date") if isinstance(val, dict) else None
        when = parse_date(release) if release else None
        amount = int(val["amount"] if isinstance(val, dict) else val)
        tranche = (msg.sender.casefold(), pool, when)
        state.funds[repr(tranche)] = Fund(
            name=msg.sender, pool=pool, amount=amount, release_date=when,
            released=amount if when is None else 0,
        )
        return f"fund_pool:{pool}"
    if key == "vehicle":
        fields = val if isinstance(val, dict) else {"payload_capacity": val}
        state.vehicles[fact.subject] = Vehicle(
            name=fact.subject, type=fields.get("type", fact.subject).lower(),
            payload_capacity=int(fields["payload_capacity"]),
            cost_per_trip=int(fields.get("cost_per_trip", 0)),
            has_cold_box=bool(fields.get("has_cold_box")), has_generator=bool(fields.get("has_generator")),
        )
        return "vehicle"
    if key == "vehicle.load":
        match = [vehicle for vehicle in state.vehicles.values()
                 if vehicle_labels(fact.subject) & vehicle_labels(vehicle.name, vehicle.type)]
        if not match:
            raise ValueError(f"Payload check: unknown vehicle type {fact.subject}")
        capacity = max(vehicle.payload_capacity for vehicle in match)
        if float(val) > capacity:
            raise ValueError(f"Vehicle {fact.subject} exceeds payload capacity: {val} kg > {capacity} kg")
        return None
    if key == "road.closed":
        state.roads[fact.subject] = Road(name=fact.subject, closed=bool(val))
        return "road"
    if key == "route.allowed_vehicles":
        camp = state.camps.get(fact.subject)
        if camp is not None:
            camp.allowed_vehicles = [name.lower() for name in val]
            camp.vehicle_accessible = "truck" in camp.allowed_vehicles
        return "road"
    if key == "volunteer_count":
        state.volunteers = int(val)
        return "volunteer_count"
    if key == "hours":
        state.volunteer_max_hours = float(val)
        return "hours"

    field_dependencies = {
        "operation_start": "operation", "operation_days": "operation",
        "women_children_ratio": "shelter_details", "bedding_kit_cost": "shelter_details",
        "medicine_pack_cost": "doctor_hours", "doctor_cutoff": "doctor_hours", "doctor_max_hours": "doctor_hours",
        "camp_open": "hours", "camp_close": "hours", "shift_hours": "hours", "volunteers_per_shift": "hours",
    }
    if key in field_dependencies:
        value = parse_date(val).date().isoformat() if key == "operation_start" else val
        setattr(state, key, value)
        return field_dependencies[key]
    return None


def validate_and_commit(
    messages: list[Message],
    state: State,
    event_log: EventLog,
    role_registry: RoleRegistry,
    audit_logger: AuditLogger | None = None,
    selected_role: str | None = None,
) -> tuple[State, list[str], list[dict[str, Any]]]:
    """Run the 8-stage validation pipeline on a state copy and commit/revert atomically."""
    candidate = state.copy()
    changed_facts: set[str] = set()
    rejections: list[dict[str, Any]] = []

    for msg in messages:
        candidate.last_message_id = max(candidate.last_message_id, msg.id)
        # Stage 2: Relevance
        if msg.kind == "irrelevant":
            rej = {"msg_id": msg.id, "rule": "relevance", "reason": "Message classified as irrelevant"}
            rejections.append(rej)
            candidate.rejections.append(rej)
            event_log.append(
                Event(
                    seq=event_log.next_seq(),
                    timestamp=datetime.now(timezone.utc),
                    msg_id=msg.id,
                    type="reject",
                    area=None,
                    data=rej,
                    rule_id="relevance",
                )
            )
            continue

        # Stage 3: Authority (supports UI Role Selector + auto-registration in CLI)
        if selected_role and role_registry.get(selected_role) is None:
            role_registry.add_role(selected_role, allowed_areas=msg.affected_areas or sorted(AREA_NAMES))

        allowed, auth_reason = check_authority(msg, role_registry=role_registry, selected_role=selected_role)
        if not allowed:
            rej = {"msg_id": msg.id, "rule": "authority", "reason": auth_reason or "Unauthorized"}
            rejections.append(rej)
            candidate.rejections.append(rej)
            event_log.append(
                Event(
                    seq=event_log.next_seq(),
                    timestamp=datetime.now(timezone.utc),
                    msg_id=msg.id,
                    type="reject",
                    area=None,
                    data=rej,
                    rule_id="authority",
                )
            )
            if audit_logger:
                audit_logger.log_event("reject", rej, msg_id=msg.id)
            continue

        # Stage 5/6: Staleness + Fact application
        stale_rejected = False
        for fact in msg.facts:
            fact_id = f"{fact.key}:{fact.subject}"
            if fact.key == "fund" and isinstance(fact.value, dict):
                fact_id += str((msg.sender, fact.value.get("release_date")))
            prev = candidate.fact_history.get(fact_id)
            if prev is not None:
                is_stale, stale_reason = check_staleness(fact, msg, prev["fact"], prev["msg"])
                if is_stale:
                    rej = {"msg_id": msg.id, "rule": "staleness", "reason": stale_reason or "Stale fact"}
                    rejections.append(rej)
                    candidate.rejections.append(rej)
                    event_log.append(
                        Event(
                            seq=event_log.next_seq(),
                            timestamp=datetime.now(timezone.utc),
                            msg_id=msg.id,
                            type="reject",
                            area=None,
                            data=rej,
                            rule_id="staleness",
                        )
                    )
                    stale_rejected = True
                    break

            try:
                dep_key = _apply_fact_to_state(candidate, fact, msg)
            except (KeyError, TypeError, ValueError) as error:
                rej = {"msg_id": msg.id, "rule": "feasibility", "reason": str(error)}
                state.rejections.append(rej)
                state.last_message_id = candidate.last_message_id
                event_log.append(Event(seq=event_log.next_seq(), timestamp=datetime.now(timezone.utc),
                                       msg_id=msg.id, type="revert", area=None, data=rej, rule_id="feasibility"))
                return state, [], rejections + [rej]
            sources = candidate.provenance.setdefault(fact.key, [])
            if msg.id not in sources:
                sources.append(msg.id)
            if dep_key:
                changed_facts.add(dep_key)
            candidate.fact_history[fact_id] = {"fact": fact, "msg": msg}

        if stale_rejected:
            continue

        for c in msg.constraints:
            candidate.constraints.append(
                Constraint(
                    type=c.type,
                    subject=c.subject,
                    value=c.value,
                    scope=c.scope,
                    source_msg_id=msg.id,
                )
            )

        if msg.date:
            recorded = parse_date(msg.date).date().isoformat()
            candidate.latest_message_date = max(candidate.latest_message_date or recorded, recorded)

        for area in msg.affected_areas:
            candidate.provenance.setdefault(area, [])
            if msg.id not in candidate.provenance[area]:
                candidate.provenance[area].append(msg.id)

    # Stage 4: Feasibility
    feasible, feas_reason = check_feasibility(candidate, candidate.constraints)
    if not feasible:
        rej = {"msg_id": messages[-1].id if messages else None, "rule": "feasibility", "reason": feas_reason}
        state.rejections.append(rej)
        event_log.append(
            Event(
                seq=event_log.next_seq(),
                timestamp=datetime.now(timezone.utc),
                msg_id=rej["msg_id"],
                type="revert",
                area=None,
                data=rej,
                rule_id="feasibility",
            )
        )
        return state, [], rejections + [rej]

    # Commit applied facts
    affected_areas = get_affected_areas(changed_facts)
    event_log.append(
        Event(
            seq=event_log.next_seq(),
            timestamp=datetime.now(timezone.utc),
            msg_id=messages[-1].id if messages else None,
            type="apply",
            area="facts",
            data={"family_count": candidate.family_count, "ration_rate": candidate.ration_rate},
            rule_id=None,
        )
    )
    return candidate, affected_areas, rejections


def run_full(
    pack_path: Path,
    provider: LLMProvider | None = None,
    state_path: Path = Path("state.json"),
    output_dir: Path = Path("output"),
    tracer: Tracer | None = None,
) -> tuple[PlanOutput, State]:
    """Execute full-run pipeline from a .txt message pack."""
    check_cycles()
    raw_text = pack_path.read_text(encoding="utf-8")
    if not raw_text.strip():
        empty_plan = PlanOutput(
            areas={},
            trace=[],
            rejections=[],
            blockers=[],
            timestamp=datetime.now(timezone.utc),
            warnings=["No messages to process"],
        )
        export_plan_and_trace(empty_plan, output_dir=output_dir)
        return empty_plan, State()

    sanitized = sanitize_input(raw_text)
    llm = provider or create_provider()
    budget = CallBudget(max_calls=2, max_duration=120.0)
    tracer = tracer or Tracer()
    audit_logger = AuditLogger(output_dir=output_dir)
    role_registry = RoleRegistry(Path("roles.json"))
    event_log = EventLog(state_path)

    prompt = create_reading_prompt(sanitized)
    observe = tracer.recorder(getattr(llm, "model", "unknown"), "reading", "initial")
    raw_output = call_with_retry(llm, prompt, {}, budget, max_retries=1, observe=observe)

    reader_out = parse_reader_output(raw_output)
    if all(m.kind == "irrelevant" for m in reader_out.messages):
        plan = PlanOutput(
            areas={},
            trace=tracer.export(),
            rejections=[{"msg_id": m.id, "rule": "relevance", "reason": "Irrelevant"} for m in reader_out.messages],
            blockers=[],
            timestamp=datetime.now(timezone.utc),
            warnings=["No actionable messages"],
        )
        export_plan_and_trace(plan, output_dir=output_dir)
        return plan, State()

    state, affected_areas, _ = validate_and_commit(
        reader_out.messages,
        State(),
        event_log,
        role_registry,
        audit_logger=audit_logger,
    )
    areas_to_solve = sorted(AREA_NAMES)
    area_results = asyncio.run(_execute_solvers(areas_to_solve, state, state.constraints))
    state.area_results = area_results

    plan = PlanOutput(
        areas=area_results,
        trace=tracer.export(),
        rejections=state.rejections,
        blockers=state.blockers,
        timestamp=datetime.now(timezone.utc),
    )
    export_plan_and_trace(plan, output_dir=output_dir)
    save_latest_state(state, output_dir=output_dir)
    return plan, state


def run_update(
    message_text: str,
    state: State,
    provider: LLMProvider | None = None,
    tracer: Tracer | None = None,
    event_log: EventLog | None = None,
    role_registry: RoleRegistry | None = None,
    selected_role: str | None = None,
    output_dir: Path = Path("output"),
    update_id: str = "update-1",
    previous_areas: dict[str, AreaResult] | None = None,
) -> tuple[PlanOutput, State]:
    """Process a single live update message within <= 5 LLM calls and < 1 minute."""
    started = time.monotonic()
    sanitized = sanitize_input(message_text)
    llm = provider or create_provider()
    budget = CallBudget(max_calls=5, max_duration=50.0)
    active_tracer = tracer or Tracer()
    active_log = event_log or EventLog(Path("state.json"))
    active_roles = role_registry or RoleRegistry(Path("roles.json"))
    audit_logger = AuditLogger(output_dir=output_dir)

    context = ""
    if state.latest_message_date:
        context = (
            f"Last dated message: {state.latest_message_date}. "
            "Resolve relative dates against it. "
            f"If the message has no explicit date, use {state.latest_message_date}.\n"
        )
    prompt = create_reading_prompt(context + sanitized)
    model = getattr(llm, "model", "unknown")
    raw_output = call_with_retry(
        llm, prompt, {}, budget, max_retries=1, observe=active_tracer.recorder(model, "reading", update_id),
    )
    reader_out = parse_reader_output(raw_output)
    for index, message in enumerate(reader_out.messages, state.last_message_id + 1):
        message.id = index
    for msg in reader_out.messages:
        for uc_raw in msg.unmapped:
            uc = UnmappedConstraint(area=uc_raw["area"], text=uc_raw["text"])
            mapped = try_map(uc, llm, budget, observe=active_tracer.recorder(model, uc.area, update_id))
            if mapped is not None:
                mapped.source_msg_id = msg.id
                msg.constraints.append(
                    ConstraintSchema(**mapped.__dict__)
                )

    new_state, affected_areas, _ = validate_and_commit(
        reader_out.messages,
        state,
        active_log,
        active_roles,
        audit_logger=audit_logger,
        selected_role=selected_role,
    )

    area_results = dict(state.area_results if previous_areas is None else previous_areas)
    new_state.area_results = area_results
    if affected_areas:
        remaining = max(0.0, budget.max_duration - (time.monotonic() - started))
        recomputed = asyncio.run(_execute_solvers(affected_areas, new_state, new_state.constraints, remaining))
        area_results.update(recomputed)

    plan = PlanOutput(
        areas=area_results,
        trace=active_tracer.export(),
        rejections=new_state.rejections,
        blockers=new_state.blockers,
        timestamp=datetime.now(timezone.utc),
    )
    export_plan_and_trace(plan, output_dir=output_dir)
    save_latest_state(new_state, output_dir=output_dir)
    return plan, new_state


def _start_server_thread(host: str = "127.0.0.1", port: int = 8000) -> None:
    import uvicorn

    from app.server import app

    thread = threading.Thread(
        target=uvicorn.run,
        args=(app,),
        kwargs={"host": host, "port": port, "log_level": "warning"},
        daemon=True,
    )
    thread.start()


def main() -> None:
    check_cycles()
    args = sys.argv[1:]

    if "--serve" in args:
        import uvicorn

        from app.server import app

        uvicorn.run(app, host="127.0.0.1", port=8000)
        return

    tracer = Tracer()
    event_log = EventLog(Path("state.json"))
    role_registry = RoleRegistry(Path("roles.json"))

    provider = None
    if args:
        provider = create_provider()
        pack_path = Path(args[0])
        plan, state = run_full(pack_path, provider=provider, tracer=tracer)
        print(plan.to_text())
    else:
        state = resume_from_crash(Path("state.json"))
        plan = PlanOutput(
            areas={},
            trace=[],
            rejections=state.rejections,
            blockers=state.blockers,
            timestamp=datetime.now(timezone.utc),
        )
        print("Resumed from state.json. Enter a message, file path, or 'quit':")
    from app.server import ctx
    ctx.state, ctx.latest_plan, ctx.tracer, ctx.provider = state, plan, tracer, provider
    _start_server_thread()

    if args:
        event_log = EventLog(Path("state.json"))

    update_idx = 0
    while True:
        try:
            user_in = input("\nupdate> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not user_in or user_in.lower() in {"quit", "exit", "q"}:
            break
        candidate_path = Path(user_in)
        if candidate_path.is_file():
            plan, state = run_full(candidate_path)
        else:
            update_idx += 1
            plan, state = run_update(
                user_in,
                state,
                provider=provider,
                tracer=tracer,
                event_log=event_log,
                role_registry=role_registry,
                update_id=f"update-{update_idx}",
                previous_areas=plan.areas,
            )
        ctx.state, ctx.latest_plan = state, plan
        print(plan.to_text())


if __name__ == "__main__":
    main()
