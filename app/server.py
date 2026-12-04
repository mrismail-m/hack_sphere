"""FastAPI server, REST endpoints, dynamic Role Registry API, and WebSocket manager."""

from __future__ import annotations

import asyncio
import json
import tempfile
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.core.state import EventLog, State, load_latest_state, resume_from_crash
from app.llm.client import LLMProvider, create_provider
from app.tracer import AuditLogger, Tracer, export_plan_and_trace
from app.validation.authority import RoleRegistry
from app.validation.schema import AreaResult, PlanOutput, SecurityError
from run import run_full, run_update


class RunPackRequest(BaseModel):
    """Payload for uploading a .txt message pack from the dashboard."""

    pack_text: str = Field(..., min_length=1, max_length=50_000)
    filename: str | None = None


class UpdateRequest(BaseModel):
    """Payload for live plan updates from the dashboard."""

    message: str = Field(..., min_length=1, max_length=50_000)
    role: str | None = None


class CreateRoleRequest(BaseModel):
    """Payload for adding a custom role from the dashboard Role Selector."""

    name: str = Field(..., min_length=1, max_length=64)
    allowed_areas: list[str] = Field(default_factory=lambda: ["all"])
    authority_level: int = Field(default=6, ge=1, le=10)
    can_modify_funds: bool = False


class ConnectionManager:
    """Rate-limited, capacity-bounded WebSocket connection manager."""

    def __init__(
        self,
        max_connections: int = 10,
        rate_limit_per_min: int = 10,
        max_message_size: int = 10_000,
    ) -> None:
        self.max_connections = max_connections
        self.rate_limit_per_min = rate_limit_per_min
        self.max_message_size = max_message_size
        self.active: dict[WebSocket, deque[float]] = {}

    async def connect(self, websocket: WebSocket) -> bool:
        if len(self.active) >= self.max_connections:
            await websocket.close(code=1008, reason="Server at capacity")
            return False
        await websocket.accept()
        self.active[websocket] = deque()
        return True

    def disconnect(self, websocket: WebSocket) -> None:
        self.active.pop(websocket, None)

    def check_rate_and_size(self, websocket: WebSocket, raw_message: str) -> tuple[bool, str | None]:
        if len(raw_message) > self.max_message_size:
            return False, f"Message exceeds {self.max_message_size} characters"
        timestamps = self.active.get(websocket)
        if timestamps is None:
            return False, "Connection not registered"
        now = time.monotonic()
        while timestamps and now - timestamps[0] > 60.0:
            timestamps.popleft()
        if len(timestamps) >= self.rate_limit_per_min:
            return False, "Rate limit exceeded (max 10 messages/minute)"
        timestamps.append(now)
        return True, None

    async def broadcast(self, payload: dict[str, Any]) -> None:
        stale: list[WebSocket] = []
        for ws in list(self.active):
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.disconnect(ws)


app = FastAPI(title="Flood Relief Planning System")
manager = ConnectionManager()
state_lock = asyncio.Lock()

_public_dir = Path(__file__).resolve().parents[1] / "public"
if _public_dir.exists():
    app.mount("/static", StaticFiles(directory=str(_public_dir)), name="static")


class ServerContext:
    """In-memory server state backed by EventLog and RoleRegistry."""

    def __init__(self) -> None:
        self.state: State = load_latest_state(Path("output")) or resume_from_crash(Path("state.json"))
        self.event_log: EventLog = EventLog(Path("state.json"))
        self.role_registry: RoleRegistry = RoleRegistry(Path("roles.json"))
        self.tracer: Tracer = Tracer()
        self.provider: LLMProvider | None = None
        self.audit_logger: AuditLogger = AuditLogger(Path("output"))
        self.update_counter: int = 0
        self.latest_plan: PlanOutput = self._load_latest_plan()

    def _load_latest_plan(self) -> PlanOutput:
        snapshot = Path("output") / "latest_plan.json"
        if snapshot.exists():
            try:
                raw = json.loads(snapshot.read_text(encoding="utf-8"))
                areas = {
                    name: AreaResult(
                        area=name,
                        allocations=data.get("allocations", {}),
                        cost=int(data.get("cost", 0)),
                        provenance=data.get("provenance", {}),
                        shortfalls=data.get("shortfalls", []),
                        assumptions=data.get("assumptions", []),
                        is_approximate=bool(data.get("is_approximate", False)),
                    )
                    for name, data in raw.get("areas", {}).items()
                }
                ts_raw = raw.get("timestamp")
                ts = datetime.fromisoformat(ts_raw) if ts_raw else datetime.now(timezone.utc)
                return PlanOutput(
                    areas=areas,
                    trace=raw.get("trace", []),
                    rejections=raw.get("rejections", []),
                    blockers=raw.get("blockers", []),
                    timestamp=ts,
                    warnings=raw.get("warnings", []),
                )
            except Exception:
                pass
        return PlanOutput(
            areas={},
            trace=[],
            rejections=self.state.rejections,
            blockers=self.state.blockers,
            timestamp=datetime.now(timezone.utc),
        )

    def get_provider(self) -> LLMProvider:
        if self.provider is None:
            self.provider = create_provider()
        return self.provider


ctx = ServerContext()


@app.get("/")
async def index() -> Any:
    """Serve the dashboard HTML or status JSON."""
    index_file = _public_dir / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    return JSONResponse({"status": "ok", "plan": ctx.latest_plan.to_dict()})


@app.get("/roles")
async def list_roles() -> dict[str, Any]:
    """List all built-in and custom roles for the UI Role Selector."""
    return {"roles": ctx.role_registry.list_roles()}


@app.post("/roles")
async def create_role(payload: CreateRoleRequest) -> dict[str, Any]:
    """Create a new custom role with specified area permissions."""
    try:
        role = ctx.role_registry.add_role(
            name=payload.name,
            allowed_areas=payload.allowed_areas,
            authority_level=payload.authority_level,
            can_modify_funds=payload.can_modify_funds,
        )
        return {"role": role.to_dict(), "roles": ctx.role_registry.list_roles()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/run")
async def post_run(payload: RunPackRequest, request: Request) -> dict[str, Any]:
    """Run the full 6-area pipeline from an uploaded .txt message pack."""
    async with state_lock:
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8", delete=False) as tmp:
                tmp.write(payload.pack_text)
                tmp_path = Path(tmp.name)
            try:
                state_file = Path("state.json")
                if state_file.exists():
                    state_file.unlink()
                ctx.tracer = Tracer()
                ctx.event_log = EventLog(state_file)
                plan, new_state = await asyncio.to_thread(
                    run_full,
                    tmp_path,
                    ctx.get_provider(),
                    state_file,
                    Path("output"),
                    ctx.tracer,
                )
            finally:
                tmp_path.unlink(missing_ok=True)
            ctx.state = new_state
            ctx.latest_plan = plan
            client_ip = request.client.host if request.client else None
            ctx.audit_logger.log_event(
                "dashboard_upload_run",
                {"filename": payload.filename or "upload.txt"},
                user_ip=client_ip,
            )
            await manager.broadcast({"type": "plan_update", "plan": plan.to_dict()})
            return {"status": "ok", "plan": plan.to_dict()}
        except (SecurityError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/update")
async def post_update(payload: UpdateRequest, request: Request) -> dict[str, Any]:
    """Serialize update requests via asyncio.Lock and broadcast result via WebSocket."""
    async with state_lock:
        if not ctx.state.camps and not ctx.state.family_count:
            persisted = load_latest_state(Path("output"))
            if persisted is not None:
                ctx.state = persisted
        if not ctx.latest_plan.areas:
            ctx.latest_plan = ctx._load_latest_plan()
        ctx.update_counter += 1
        update_id = f"update-{ctx.update_counter}"
        try:
            plan, new_state = await asyncio.to_thread(
                run_update,
                payload.message,
                ctx.state,
                ctx.get_provider(),
                ctx.tracer,
                ctx.event_log,
                ctx.role_registry,
                payload.role,
                Path("output"),
                update_id,
                ctx.latest_plan.areas,
            )
            ctx.state = new_state
            ctx.latest_plan = plan
            client_ip = request.client.host if request.client else None
            ctx.audit_logger.log_event(
                "dashboard_update",
                {"role": payload.role, "update_id": update_id},
                user_ip=client_ip,
            )
            await manager.broadcast({"type": "plan_update", "plan": plan.to_dict()})
            return {"status": "ok", "plan": plan.to_dict()}
        except SecurityError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/export")
async def export_plan(fmt: str = "text") -> Any:
    """Export current plan and trace as plain text or JSON."""
    if not ctx.latest_plan.areas:
        ctx.latest_plan = ctx._load_latest_plan()
    else:
        export_plan_and_trace(ctx.latest_plan, Path("output"))
    if fmt == "json":
        return JSONResponse(ctx.latest_plan.to_dict())
    return PlainTextResponse(ctx.latest_plan.to_text())


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    """Stream live updates and accept rate-limited update messages over WebSocket."""
    accepted = await manager.connect(websocket)
    if not accepted:
        return

    try:
        await websocket.send_json({"type": "snapshot", "plan": ctx.latest_plan.to_dict()})
        while True:
            raw_msg = await websocket.receive_text()
            ok, err = manager.check_rate_and_size(websocket, raw_msg)
            if not ok:
                await websocket.send_json({"type": "error", "detail": err})
                await websocket.close(code=1008, reason=err or "Policy violation")
                break
            async with state_lock:
                ctx.update_counter += 1
                plan, new_state = await asyncio.to_thread(
                    run_update,
                    raw_msg,
                    ctx.state,
                    ctx.get_provider(),
                    ctx.tracer,
                    ctx.event_log,
                    ctx.role_registry,
                    None,
                    Path("output"),
                    f"ws-{ctx.update_counter}",
                    ctx.latest_plan.areas,
                )
                ctx.state = new_state
                ctx.latest_plan = plan
                await manager.broadcast({"type": "plan_update", "plan": plan.to_dict()})
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:
        manager.disconnect(websocket)
