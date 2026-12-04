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
from app.core.state import Event, EventLog, State, resume_from_crash
from app.llm.client import CallBudget, LLMProvider, call_with_retry, create_provider
from app.llm.mapper import UnmappedConstraint, try_map
from app.llm.reader import coverage_check, create_reading_prompt, parse_reader_output
from app.tracer import AuditLogger, Tracer, export_plan_and_trace
from app.validation.authority import RoleRegistry, check_authority
from app.validation.conflict import check_staleness, handle_supersession, parse_date
from app.validation.feasibility import check_feasibility
from app.validation.schema import (
    AreaResult,
    Camp,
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
        new_count = int(val)
        # Apply "higher count" safety rule when two counts exist
        state.family_count = max(state.family_count, new_count)
        return "family_count"
    if key == "people_per_family":
        state.people_per_family = float(val)
        return "family_count"
    if key == "ration_kg_day":
        state.ration_kg_day = float(val)
        return "ration_rate"
    if key == "rate":
        state.ration_rate = float(val)
        return "ration_rate"
    if key == "camp_capacity":
        camp = state.camps.get(fact.subject)
        if camp is None:
            state.camps[fact.subject] = Camp(name=fact.subject, capacity=int(val))
        else:
            camp.capacity = int(val)
        return "camp_capacity"
    if key == "fund":
        pool = fact.subject.lower()
        rel_date = parse_date(msg.date) if msg.date else datetime.now(timezone.utc)
        state.funds[pool] = Fund(
            name=fact.subject,
            pool=pool,
            amount=int(val),
            release_date=rel_date,
            released=int(val),
        )
        return f"fund_pool:{pool}"
    if key == "vehicle":
        cap = int(val) if isinstance(val, (int, float)) else 1000
        state.vehicles[fact.subject] = Vehicle(
            name=fact.subject,
            type=fact.subject.lower(),
            payload_capacity=cap,
            cost_per_trip=0,
        )
        return "vehicle"
    if key == "road.closed":
        state.roads[fact.subject] = Road(name=fact.subject, closed=bool(val))
        return "road"
    if key == "volunteer_count":
        state.volunteers = int(val)
        return "volunteer_count"
    if key == "hours":
        state.volunteer_max_hours = float(val)
        return "hours"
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

    active_messages = handle_supersession(messages)

    for msg in active_messages:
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

            dep_key = _apply_fact_to_state(candidate, fact, msg)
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
    affected_areas = get_affected_areas(changed_facts) if changed_facts else sorted(AREA_NAMES)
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
    tracer = Tracer()
    audit_logger = AuditLogger(output_dir=output_dir)
    role_registry = RoleRegistry(Path("roles.json"))
    event_log = EventLog(state_path)

    prompt = create_reading_prompt(sanitized)
    t0 = time.time()
    raw_output = call_with_retry(llm, prompt, {}, budget, max_retries=1)
    tracer.record_call(
        seq=tracer.next_seq(),
        model=getattr(llm, "model", "unknown"),
        area="reading",
        usage=llm.usage(),
        input_text=sanitized[:500],
        output_text=json.dumps(raw_output)[:500],
        run_id="initial",
        duration_ms=(time.time() - t0) * 1000.0,
    )

    ok, missing = coverage_check(sanitized, raw_output)
    if not ok and budget.remaining_calls > 0:
        retry_prompt = f"{prompt}\n\nMissing numbers in previous extraction: {missing}"
        t1 = time.time()
        raw_output = call_with_retry(llm, retry_prompt, {}, budget, max_retries=0)
        tracer.record_call(
            seq=tracer.next_seq(),
            model=getattr(llm, "model", "unknown"),
            area="reading",
            usage=llm.usage(),
            input_text=f"coverage_retry:{missing}",
            output_text=json.dumps(raw_output)[:500],
            run_id="initial",
            duration_ms=(time.time() - t1) * 1000.0,
        )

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
    areas_to_solve = affected_areas or sorted(AREA_NAMES)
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
    sanitized = sanitize_input(message_text)
    llm = provider or create_provider()
    budget = CallBudget(max_calls=5, max_duration=50.0)
    active_tracer = tracer or Tracer()
    active_log = event_log or EventLog(Path("state.json"))
    active_roles = role_registry or RoleRegistry(Path("roles.json"))
    audit_logger = AuditLogger(output_dir=output_dir)

    prompt = create_reading_prompt(sanitized)
    t0 = time.time()
    raw_output = call_with_retry(llm, prompt, {}, budget, max_retries=1)
    active_tracer.record_call(
        seq=active_tracer.next_seq(),
        model=getattr(llm, "model", "unknown"),
        area="reading",
        usage=llm.usage(),
        input_text=sanitized[:500],
        output_text=json.dumps(raw_output)[:500],
        run_id=update_id,
        duration_ms=(time.time() - t0) * 1000.0,
    )

    reader_out = parse_reader_output(raw_output)
    for msg in reader_out.messages:
        for uc_raw in msg.unmapped:
            uc = UnmappedConstraint(area=uc_raw["area"], text=uc_raw["text"])
            mapped = try_map(uc, llm, budget)
            if mapped is not None:
                mapped.source_msg_id = msg.id
                msg.constraints.append(
                    type(msg.constraints[0])(**mapped.__dict__)
                    if msg.constraints
                    else mapped  # type: ignore[arg-type]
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
        recomputed = asyncio.run(_execute_solvers(affected_areas, new_state, new_state.constraints))
        area_results.update(recomputed)

    plan = PlanOutput(
        areas=area_results,
        trace=active_tracer.export(),
        rejections=new_state.rejections,
        blockers=new_state.blockers,
        timestamp=datetime.now(timezone.utc),
    )
    export_plan_and_trace(plan, output_dir=output_dir)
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

    _start_server_thread()
    tracer = Tracer()
    event_log = EventLog(Path("state.json"))
    role_registry = RoleRegistry(Path("roles.json"))

    if args:
        pack_path = Path(args[0])
        plan, state = run_full(pack_path)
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
                tracer=tracer,
                event_log=event_log,
                role_registry=role_registry,
                update_id=f"update-{update_idx}",
                previous_areas=plan.areas,
            )
        print(plan.to_text())


if __name__ == "__main__":
    main()
