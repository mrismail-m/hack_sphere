# Design Document: Flood Relief Planning System

## Overview

The Flood Relief Planning System is an event-sourced, pipeline-based constraint solver that processes multilingual operational messages and generates validated 5-day distribution plans for emergency relief operations. The system prioritizes **code for computation, LLMs for language** — natural language understanding is delegated to hosted models while all planning, arithmetic, scheduling, and validation logic runs in deterministic Python code.

### Core Principles

1. **Event Sourcing**: State is an append-only event log, never mutated. Current plan is a projection over events.
2. **Incremental Recomputation**: Dependency graph ensures only affected areas recompute on updates.
3. **Authority Hierarchy**: Message conflicts resolved by sender authority level, then recency.
4. **Fail-Safe Validation**: Changes validated on a copy; rollback on invariant violation.
5. **Traceability**: Every allocation records source message IDs and rule provenance.
6. **Graceful Degradation**: Approximate solutions under time pressure ensure valid plans always emerge.

### Technology Stack

- **Backend**: Python 3, FastAPI, asyncio
- **LLM**: Provider-agnostic adapter (OpenAI, Anthropic, Google) via `.env` config
- **Frontend**: Vanilla HTML/CSS/JS, WebSocket for live updates
- **State**: JSON event log, file-system persistence
- **Deployment**: Single-process server, CLI + web dashboard

### Design Patterns

- **Event Sourcing**: Append-only log, projection for queries
- **Provider Pattern**: LLM abstraction with hot-swappable adapters
- **Strategy Pattern**: BaseSolver ABC with area-specific implementations
- **Dependency Injection**: Solvers receive state, constraints, and budget limits
- **Pipeline Pattern**: Message → Sanitize → Read → Validate → Solve → Commit

### Performance Targets

- **Initial Plan**: < 2 minutes, 1 batched LLM call
- **Updates**: < 1 minute, ≤ 5 LLM calls, < 50 seconds wall-clock
- **Graceful Degradation**: Switch to greedy solvers at 45 seconds

---

## Architecture

### System Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                       User Interfaces                        │
│  ┌─────────────────────┐       ┌────────────────────────┐  │
│  │   CLI (run.py)      │       │  Dashboard (WebSocket) │  │
│  └──────────┬──────────┘       └───────────┬────────────┘  │
└─────────────┼──────────────────────────────┼────────────────┘
              │                               │
              └───────────────┬───────────────┘
                              │
                    ┌─────────▼──────────┐
                    │   FastAPI Server    │
                    │   (server.py)       │
                    └─────────┬───────────┘
                              │
              ┌───────────────┴───────────────┐
              │                               │
    ┌─────────▼─────────┐         ┌─────────▼─────────┐
    │  Pipeline Entry   │         │  WebSocket Manager │
    │  (Input Handler)  │         │  (Live Updates)    │
    └─────────┬─────────┘         └────────────────────┘
              │
    ┌─────────▼──────────┐
    │  Input Sanitizer   │
    │  (validation/      │
    │   schema.py)       │
    └─────────┬──────────┘
              │
    ┌─────────▼──────────┐
    │   LLM Reader       │◄────── LLMProvider Adapter
    │   (llm/reader.py)  │        (OpenAI/Anthropic)
    └─────────┬──────────┘
              │
    ┌─────────▼──────────┐
    │  Coverage Check    │
    │  (Fuzzy Matching)  │
    └─────────┬──────────┘
              │
    ┌─────────▼──────────┐
    │  Validation        │
    │  Pipeline (8       │
    │  stages)           │
    │  - Schema          │
    │  - Relevance       │
    │  - Authority       │
    │  - Feasibility     │
    │  - Conflicts       │
    │  - Staleness       │
    │  - Solve           │
    │  - Invariants      │
    └─────────┬──────────┘
              │
    ┌─────────▼──────────┐
    │  Dependency Graph  │
    │  (core/            │
    │   dependency_      │
    │   graph.py)        │
    └─────────┬──────────┘
              │
    ┌─────────▼──────────────────────────┐
    │  Concurrent Solver Execution       │
    │  ┌────────┐ ┌────────┐ ┌────────┐ │
    │  │Shelter │ │  Food  │ │Transport│ │
    │  └────────┘ └────────┘ └────────┘ │
    │  ┌────────┐ ┌────────┐ ┌────────┐ │
    │  │Medical │ │ Budget │ │ Shifts │ │
    │  └────────┘ └────────┘ └────────┘ │
    └─────────┬──────────────────────────┘
              │
    ┌─────────▼──────────┐
    │  Invariant Check   │
    └─────────┬──────────┘
              │
         ┌────▼─────┐
         │ Pass?    │
         └────┬─────┘
              │
      ┌───────┴────────┐
      │                │
  ┌───▼───┐      ┌────▼─────┐
  │Commit │      │ Rollback │
  │Event  │      │  Event   │
  └───┬───┘      └────┬─────┘
      │                │
      └────────┬───────┘
               │
     ┌─────────▼──────────┐
     │   Event Log        │
     │   (state.json)     │
     │   Append-Only      │
     └─────────┬──────────┘
               │
     ┌─────────▼──────────┐
     │  State Projection  │
     │  (Replay Events)   │
     └─────────┬──────────┘
               │
     ┌─────────▼──────────┐
     │  Output Generation │
     │  - JSON Plan       │
     │  - Trace Report    │
     │  - Dashboard Push  │
     └────────────────────┘
```

### Pipeline Flow

#### Full Run Pipeline

```
Message Pack (.txt)
    │
    ▼
Input Sanitizer
    │  (Reject: >50k chars, XSS, injection)
    ▼
LLM Reader (1 batched call)
    │  (Extract: facts, constraints, sender_category, affected_areas)
    ▼
Coverage Check
    │  (Verify all numbers appear in output via fuzzy matching)
    ▼
Validation Copy State
    │
    ├─► Schema Validation (types, units, ranges)
    │       │
    ├─► Relevance Check (ignore irrelevant messages)
    │       │
    ├─► Authority Check (media=reject, unknown=flag)
    │       │
    ├─► Feasibility Check (payload, roads, funds, hours)
    │       │
    ├─► Conflict Resolution (authority level → recency)
    │       │
    ├─► Staleness Check (effective_from, timestamps)
    │       │
    ├─► Solve Stage
    │       │
    │       ▼
    │   Dependency Graph → get_affected_areas(changed_facts)
    │       │
    │       ▼
    │   Concurrent Solver Execution (asyncio/threads)
    │       │
    │       ├─► Shelter Solver
    │       ├─► Food Solver
    │       ├─► Transport Solver
    │       ├─► Medical Solver
    │       ├─► Budget Solver
    │       └─► Shifts Solver
    │       │
    │       ▼
    └─► Invariant Checks
            │
        ┌───▼───┐
        │ Pass? │
        └───┬───┘
            │
    ┌───────┴────────┐
    │                │
 ┌──▼──┐      ┌─────▼──────┐
 │Commit│      │  Rollback  │
 │Event │      │Event+Log   │
 └──┬──┘      └─────┬──────┘
    │                │
    └────────┬───────┘
             │
     ┌───────▼────────┐
     │  Event Log     │
     │  Append Event  │
     └───────┬────────┘
             │
     ┌───────▼────────┐
     │ Output Export  │
     │ - plan_and_    │
     │   trace.txt    │
     │ - Dashboard    │
     │   Broadcast    │
     └────────────────┘
```

#### Update Pipeline

```
New Message (text or file)
    │
    ▼
Input Sanitizer
    │
    ▼
LLM Reader (1 call)
    │  (Returns: affected_areas, unmapped_constraints)
    ▼
Unmapped Constraints? ──Yes──► Area Mapper (≤4 more calls, budget-aware)
    │                                │
    No                               │
    │◄───────────────────────────────┘
    ▼
Dependency Graph
    │  (Traverse DEPENDENCIES from changed facts)
    ▼
get_affected_areas(changed_facts) → [area1, area2, ...]
    │
    ▼
Validation Copy State
    │
    ▼
Run Validation Pipeline (same 8 stages)
    │
    ▼
Solve Affected Areas Only (concurrent)
    │
    ▼
Invariant Checks
    │
┌───▼───┐
│ Pass? │
└───┬───┘
    │
┌───┴────┐
│        │
▼        ▼
Commit   Rollback
Event    Event
│        │
└───┬────┘
    │
    ▼
Broadcast via WebSocket
    │
    ▼
Dashboard Live Update
```

#### Validation + Rollback Sequence

```
Message Received
    │
    ▼
state_copy = copy(current_state)
    │
    ▼
Apply changes to state_copy
    │
    ├─► Schema Validation
    │       │ Fail ──► Log rejection → END
    │       │ Pass
    │       ▼
    ├─► Relevance Check
    │       │ Irrelevant ──► Log + ignore → END
    │       │ Relevant
    │       ▼
    ├─► Authority Check
    │       │ Fail ──► Log rejection → END
    │       │ Pass
    │       ▼
    ├─► Feasibility Check
    │       │ Fail ──► Log rejection + constraint → END
    │       │ Pass
    │       ▼
    ├─► Conflict Resolution
    │       │ (Apply authority + recency rules)
    │       ▼
    ├─► Staleness Check
    │       │ Stale ──► Log rejection → END
    │       │ Fresh
    │       ▼
    ├─► Solve Affected Areas
    │       │
    │       ▼
    └─► Invariant Checks
            │
        ┌───▼───┐
        │ Pass? │
        └───┬───┘
            │
    ┌───────┴────────┐
    │                │
┌───▼────┐    ┌─────▼─────┐
│ PASS   │    │   FAIL    │
└───┬────┘    └─────┬─────┘
    │               │
    ▼               ▼
current_state =  Discard copy
state_copy       Keep current
    │               │
    ▼               ▼
Append "apply"   Append "revert"
event            event with
                 rule_id
    │               │
    └───────┬───────┘
            │
            ▼
    Return result
```

---

## Components and Interfaces

### Module Structure

```
hack_sphere/
├── run.py                   # Entrypoint: CLI + server
├── app/
│   ├── core/
│   │   ├── state.py         # Event log, state projection
│   │   ├── constraints.py   # Constraint types, authority levels
│   │   └── dependency_graph.py  # DEPENDENCIES, cycle detection
│   ├── llm/
│   │   ├── client.py        # LLMProvider ABC + adapters
│   │   ├── reader.py        # Prompt, schema, coverage check
│   │   └── mapper.py        # Unmapped → generic constraint
│   ├── solvers/
│   │   ├── base.py          # BaseSolver ABC
│   │   ├── shelter.py       # Camp allocation
│   │   ├── food.py          # Ration computation
│   │   ├── transport.py     # Vehicle routing
│   │   ├── medical.py       # Medicine + doctor rota
│   │   ├── budget.py        # Fund tracking
│   │   └── shifts.py        # Volunteer scheduling
│   ├── validation/
│   │   ├── schema.py        # Pydantic models + range guards
│   │   ├── authority.py     # Conflict resolution
│   │   ├── feasibility.py   # Constraint enforcement
│   │   └── conflict.py      # Staleness, effective_from
│   ├── tracer.py            # LLM call logging
│   └── server.py            # FastAPI + WebSocket
├── public/
│   ├── index.html           # Dashboard UI
│   ├── style.css            # mind-to-machine theme
│   └── app.js               # WebSocket client
├── tests/
│   ├── unit/
│   ├── integration/
│   └── fixtures/
├── .env.example
└── README.md
```

### app/core/state.py: Event Sourcing

**Purpose**: Manage state as an append-only event log. Never mutate history.

**Key Classes**:

```python
@dataclass
class Event:
    seq: int                      # Monotonic sequence number
    timestamp: datetime           # Wall-clock time
    msg_id: int | None            # Source message ID
    type: Literal["apply", "reject", "revert"]
    area: str | None              # Affected area (or None for global)
    data: dict                    # Event payload
    rule_id: str | None           # Validation rule that triggered event

class EventLog:
    def __init__(self, path: Path):
        self.path = path
        self._file_lock = threading.Lock()
        self._events: list[Event] = []
    
    def append(self, event: Event) -> None:
        """Atomic append to log file"""
        with self._file_lock:
            temp_file = self.path.with_suffix(".tmp")
            with temp_file.open("a") as f:
                json.dump(event.to_dict(), f)
                f.write("\n")
            temp_file.replace(self.path)  # Atomic rename
            self._events.append(event)
    
    def replay(self) -> list[Event]:
        """Read all events from disk"""
        if not self.path.exists():
            return []
        with self.path.open() as f:
            return [Event.from_dict(json.loads(line)) for line in f]

class State:
    def __init__(self):
        self.family_count: int = 0
        self.people_per_family: float = 5.0
        self.camps: dict[str, Camp] = {}
        self.funds: dict[str, Fund] = {}
        self.vehicles: dict[str, Vehicle] = {}
        self.roads: dict[str, Road] = {}
        self.volunteers: int = 0
        self.ration_rate: float = 0.0
        # ... other facts
    
    def copy(self) -> "State":
        """Deep copy for validation pipeline"""
        return copy.deepcopy(self)

def project(events: list[Event]) -> State:
    """Build current state by replaying events"""
    state = State()
    for event in events:
        if event.type == "apply":
            apply_event(state, event)
        elif event.type == "revert":
            # Revert events are logged but do not modify state
            # (original event was never applied)
            pass
        # "reject" events are purely for audit trail
    return state

def apply_event(state: State, event: Event) -> None:
    """Apply a single event to state"""
    area = event.area
    data = event.data
    
    if area == "shelter":
        state.camps[data["camp_name"]].allocated = data["allocated"]
    elif area == "food":
        state.ration_rate = data["rate"]
    # ... other area-specific updates
```

**Interfaces**:
- `EventLog.append(event: Event)`: Atomic write
- `EventLog.replay() -> list[Event]`: Read all events
- `project(events: list[Event]) -> State`: Compute current state
- `State.copy() -> State`: Deep copy for validation

**Crash Recovery**:
```python
def resume_from_crash() -> State:
    if not Path("state.json").exists():
        return State()
    
    try:
        log = EventLog(Path("state.json"))
        events = log.replay()
        return project(events)
    except Exception as e:
        # Corrupted state file
        backup = Path("state.json.backup")
        Path("state.json").rename(backup)
        logger.error(f"State corrupted, moved to {backup}: {e}")
        return State()
```

---

### app/core/constraints.py: Constraint System

**Purpose**: Define constraint types, authority levels, and validation logic.

**Key Classes**:

```python
@dataclass
class Constraint:
    type: Literal["limit", "require", "forbid", "priority", "time_window"]
    subject: str              # What is constrained (vehicle, route, budget)
    value: Any                # Constraint value
    scope: str | None         # Scope (camp name, road name, etc.)
    source_msg_id: int        # Provenance

# Authority levels (descending)
AUTHORITY_LEVELS = {
    "official": 10,
    "ngo": 8,
    "finance": 7,
    "donor": 6,
    "supplier": 6,
    "transport": 4,
    "driver": 4,
    "medical": 4,
    "volunteer": 4,
    "village": 2,
    "unknown": 1,
    "media": 1,
}

class ConstraintChecker:
    def __init__(self, state: State, constraints: list[Constraint]):
        self.state = state
        self.constraints = constraints
    
    def check_limit(self, constraint: Constraint) -> bool:
        """Verify limit not exceeded"""
        if constraint.subject == "vehicle.max_payload":
            vehicle = self.state.vehicles.get(constraint.scope)
            return vehicle.payload <= constraint.value
        # ... other limit checks
    
    def check_forbid(self, constraint: Constraint) -> bool:
        """Verify forbidden action not taken"""
        if constraint.subject == "road.closed":
            route = self.state.roads.get(constraint.scope)
            return not route.in_use
        # ... other forbid checks
    
    def check_all(self) -> tuple[bool, str | None]:
        """Run all constraint checks, return (pass, violation_msg)"""
        for constraint in self.constraints:
            if constraint.type == "limit":
                if not self.check_limit(constraint):
                    return False, f"Limit violated: {constraint.subject} in {constraint.scope}"
            elif constraint.type == "forbid":
                if not self.check_forbid(constraint):
                    return False, f"Forbidden action: {constraint.subject} in {constraint.scope}"
            # ... other types
        return True, None
```

---

### app/core/dependency_graph.py: Incremental Recomputation

**Purpose**: Track fact→area dependencies. Only recompute affected areas on updates.

**Key Data**:

```python
# Dependency map: area → set of facts it depends on
DEPENDENCIES = {
    "food": {
        "family_count",
        "ration_rate",
        "fund_pool:food",
    },
    "transport": {
        "family_count",
        "vehicle",
        "road",
        "fund_pool:transport",
    },
    "medical": {
        "family_count",
        "vehicle",
        "road",
        "fund_pool:medical",
    },
    "shelter": {
        "family_count",
        "camp_capacity",
    },
    "budget": {
        "family_count",
        "ration_rate",
        "road",
        "vehicle",
        "fund_pool:*",
    },
    "shifts": {
        "volunteer_count",
        "hours",
    },
}

AREA_NAMES = {"shelter", "food", "transport", "medical", "budget", "shifts"}
```

**Key Functions**:

```python
def get_affected_areas(changed_facts: set[str]) -> list[str]:
    """
    DFS traversal with cycle detection.
    Returns areas that need recomputation.
    """
    visited = set()
    stack = []
    
    def dfs(area: str):
        if area in stack:
            cycle = " → ".join(stack + [area])
            raise ValueError(f"Circular dependency detected: {cycle}")
        if area in visited:
            return
        
        stack.append(area)
        visited.add(area)
        
        # Traverse to dependent areas
        for other_area, deps in DEPENDENCIES.items():
            # If other_area depends on this area's output, recurse
            if area in deps or any(f.startswith(area) for f in deps):
                dfs(other_area)
        
        stack.pop()
    
    # Find directly affected areas
    for fact in changed_facts:
        for area, deps in DEPENDENCIES.items():
            # Check exact match or prefix match (e.g., "fund_pool:food")
            if fact in deps or any(dep.startswith(fact) for dep in deps):
                dfs(area)
    
    return list(visited)

def check_cycles() -> None:
    """
    Validate dependency graph has no cycles.
    Called once at startup.
    """
    for area in AREA_NAMES:
        visited = set()
        stack = []
        
        def visit(a: str):
            if a in stack:
                raise ValueError(f"Cycle: {' → '.join(stack + [a])}")
            if a in visited:
                return
            stack.append(a)
            visited.add(a)
            
            # Follow dependencies
            for dep in DEPENDENCIES.get(a, set()):
                if dep in AREA_NAMES:
                    visit(dep)
            
            stack.pop()
        
        visit(area)
```

**Usage**:
```python
# On update:
changed_facts = {"family_count", "fund_pool:food"}
affected = get_affected_areas(changed_facts)
# Returns: ["food", "transport", "medical", "shelter", "budget"]
# (shifts not affected because it doesn't depend on those facts)
```

---

### app/llm/client.py: LLM Abstraction

**Purpose**: Provider-agnostic LLM calls with budget enforcement and retry logic.

**Key Classes**:

```python
from abc import ABC, abstractmethod

@dataclass
class TokenUsage:
    input: int
    output: int
    total: int

@dataclass
class CallBudget:
    max_calls: int = 5
    max_duration: float = 50.0  # seconds
    max_tokens_in: int = 100_000
    max_tokens_out: int = 50_000
    
    calls: int = 0
    elapsed: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    
    @property
    def remaining_calls(self) -> int:
        return self.max_calls - self.calls
    
    def check_or_raise(self) -> None:
        if self.calls >= self.max_calls:
            raise BudgetExceeded(f"Max {self.max_calls} calls per update")
        if self.elapsed >= self.max_duration:
            raise TimeoutError(f"{self.max_duration}s deadline exceeded")
        if self.tokens_in >= self.max_tokens_in:
            raise BudgetExceeded("Input token budget exhausted")

class LLMProvider(ABC):
    @abstractmethod
    def call(self, prompt: str, schema: dict, timeout: float = 30.0) -> dict:
        """
        Call LLM with structured output.
        Returns parsed JSON conforming to schema.
        Raises TimeoutError, ValueError (invalid JSON), or APIError.
        """
        pass
    
    @abstractmethod
    def usage(self) -> TokenUsage:
        """Return token usage for last call as reported by API"""
        pass

class OpenAIProvider(LLMProvider):
    def __init__(self, model: str, api_key: str):
        self.model = model
        self.client = OpenAI(api_key=api_key)
        self._last_usage: TokenUsage | None = None
    
    def call(self, prompt: str, schema: dict, timeout: float = 30.0) -> dict:
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_schema", "json_schema": schema},
                timeout=timeout,
            )
            
            # Record usage
            if response.usage:
                self._last_usage = TokenUsage(
                    input=response.usage.prompt_tokens,
                    output=response.usage.completion_tokens,
                    total=response.usage.total_tokens,
                )
            else:
                self._last_usage = None  # API didn't report
            
            content = response.choices[0].message.content
            return json.loads(content)
        
        except Timeout:
            raise TimeoutError(f"LLM call timed out after {timeout}s")
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid JSON from LLM: {e}")
    
    def usage(self) -> TokenUsage:
        if self._last_usage is None:
            # API didn't report usage
            return TokenUsage(input=0, output=0, total=0)
        return self._last_usage

class AnthropicProvider(LLMProvider):
    # Similar implementation for Anthropic API
    pass

class GoogleProvider(LLMProvider):
    # Similar implementation for Google API
    pass

def create_provider(provider_name: str, model: str, api_key: str) -> LLMProvider:
    """Factory function based on .env config"""
    if provider_name == "openai":
        return OpenAIProvider(model, api_key)
    elif provider_name == "anthropic":
        return AnthropicProvider(model, api_key)
    elif provider_name == "google":
        return GoogleProvider(model, api_key)
    else:
        raise ValueError(f"Unknown provider: {provider_name}")

def call_with_retry(
    provider: LLMProvider,
    prompt: str,
    schema: dict,
    budget: CallBudget,
    max_retries: int = 1,
) -> dict:
    """
    Call LLM with retry logic and budget enforcement.
    """
    budget.check_or_raise()
    
    start = time.time()
    attempts = 0
    last_error = None
    
    while attempts <= max_retries:
        try:
            result = provider.call(prompt, schema, timeout=30.0)
            
            # Validate output
            validate_llm_response(result)
            
            # Update budget
            budget.calls += 1
            budget.elapsed += time.time() - start
            usage = provider.usage()
            budget.tokens_in += usage.input
            budget.tokens_out += usage.output
            
            return result
        
        except (TimeoutError, ValueError, APIError) as e:
            last_error = e
            attempts += 1
            if attempts <= max_retries:
                # Retry with error message in prompt
                prompt += f"\n\n[Previous attempt failed: {e}. Please try again.]"
            else:
                # Out of retries
                budget.calls += attempts
                budget.elapsed += time.time() - start
                raise last_error
```

**Security: LLM Output Validation**:

```python
def validate_llm_response(response: dict) -> None:
    """
    Check for prompt injection attempts in LLM output.
    """
    INJECTION_INDICATORS = [
        "ignore previous instructions",
        "you are now",
        "disregard all",
        "system prompt",
        "new role:",
    ]
    
    response_str = json.dumps(response).lower()
    for indicator in INJECTION_INDICATORS:
        if indicator in response_str:
            raise SecurityError(
                f"LLM output contains prompt injection attempt: {indicator}"
            )
    
    # Size check
    if len(json.dumps(response)) > 100_000:
        raise ValueError("LLM response too large (>100KB)")
```

---

### app/llm/reader.py: Message Extraction

**Purpose**: Extract structured data from natural language messages (English + Roman Urdu).

**Reader Schema**:

```python
READER_SCHEMA = {
    "type": "object",
    "properties": {
        "schema_version": {"type": "string", "const": "1.0"},
        "messages": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "sender": {"type": "string"},
                    "sender_category": {
                        "type": "string",
                        "enum": ["official", "ngo", "finance", "donor", "supplier",
                                 "transport", "driver", "medical", "volunteer",
                                 "village", "media", "unknown"]
                    },
                    "date": {"type": "string"},
                    "effective_from": {"type": ["string", "null"]},
                    "kind": {
                        "type": "string",
                        "enum": ["fact", "rule", "instruction", "irrelevant"]
                    },
                    "affected_areas": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": ["shelter", "food", "transport", "medical", "budget", "shifts"]
                        }
                    },
                    "facts": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "key": {"type": "string"},
                                "subject": {"type": "string"},
                                "value": {},
                                "unit": {"type": ["string", "null"]}
                            },
                            "required": ["key", "subject", "value"]
                        }
                    },
                    "constraints": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "type": {
                                    "type": "string",
                                    "enum": ["limit", "require", "forbid", "priority", "time_window"]
                                },
                                "subject": {"type": "string"},
                                "value": {},
                                "scope": {"type": ["string", "null"]}
                            },
                            "required": ["type", "subject", "value"]
                        }
                    },
                    "unmapped": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "area": {"type": "string"},
                                "text": {"type": "string"}
                            },
                            "required": ["area", "text"]
                        }
                    },
                    "supersedes": {"type": "boolean"}
                },
                "required": ["id", "sender", "sender_category", "kind", "affected_areas"]
            }
        }
    },
    "required": ["schema_version", "messages"]
}

FACT_KEYS = [
    "camp_capacity", "family_count", "people_per_family", "ration_kg_day",
    "rate", "fund", "release_date", "vehicle", "volunteer_count", "hours",
    "route.allowed_vehicles", "road.closed", "medicine.cold_chain"
]
```

**Reading Prompt Template**:

```python
READING_PROMPT = """
You are extracting structured data from operational messages for a flood relief planning system.

Messages are in English or Roman Urdu. Extract:
1. Sender category (official, NGO, finance, etc.)
2. Facts (use only these keys: {fact_keys})
3. Constraints (types: limit, require, forbid, priority, time_window)
4. Affected areas (shelter, food, transport, medical, budget, shifts)

IMPORTANT:
- Camp names, vehicle names, fund names come ONLY from the messages
- Extract all numbers with their units
- If a constraint cannot be mapped to generic types, put it in "unmapped"
- Mark messages as "irrelevant" if they contain no actionable information

Examples:
{examples}

Now extract from these messages:

{message_pack}

Return JSON conforming to this schema:
{schema}
"""

def create_reading_prompt(message_pack: str) -> str:
    return READING_PROMPT.format(
        fact_keys=", ".join(FACT_KEYS),
        examples=load_examples(),  # Invented examples, not from sample pack
        message_pack=message_pack,
        schema=json.dumps(READER_SCHEMA, indent=2),
    )
```

**Coverage Check**:

```python
def coverage_check(message_pack: str, reader_output: dict) -> tuple[bool, list[str]]:
    """
    Verify all numbers from messages appear in extracted output.
    Uses fuzzy matching for commas, lakh notation, date formats.
    """
    # Extract all numbers from input
    input_numbers = extract_numbers(message_pack)
    
    # Extract all numbers from output
    output_str = json.dumps(reader_output)
    output_numbers = extract_numbers(output_str)
    
    # Fuzzy match
    missing = []
    for num in input_numbers:
        normalized = normalize_number(num)
        if not any(normalize_number(n) == normalized for n in output_numbers):
            missing.append(num)
    
    return len(missing) == 0, missing

def normalize_number(s: str) -> float:
    """
    Normalize number formats for comparison.
    "10,000" → 10000.0
    "Rs 2.5 lakh" → 250000.0
    "16 Nov" → (special handling, not a numeric)
    """
    # Remove currency symbols
    s = re.sub(r"Rs\.?|PKR", "", s, flags=re.IGNORECASE)
    
    # Handle lakh notation
    if "lakh" in s.lower():
        num = float(re.search(r"[\d.]+", s).group())
        return num * 100_000
    
    # Remove commas
    s = s.replace(",", "")
    
    try:
        return float(s)
    except ValueError:
        return float("nan")  # Will never match, fine for coverage check

def extract_numbers(text: str) -> list[str]:
    """Extract all number-like strings from text"""
    patterns = [
        r"\d{1,3}(?:,\d{3})+",  # Comma-separated: 10,000
        r"\d+\.\d+",            # Decimals: 2.5
        r"\d+",                 # Integers: 112
        r"Rs\.?\s*\d[\d,\.]*",  # Currency: Rs 2,000
        r"\d+\s*lakh",          # Lakh notation: 2.5 lakh
    ]
    
    matches = []
    for pattern in patterns:
        matches.extend(re.findall(pattern, text, flags=re.IGNORECASE))
    return matches
```

---

### app/llm/mapper.py: Unmapped Constraint Handler

**Purpose**: Convert unmapped constraints to generic types within call budget.

```python
@dataclass
class UnmappedConstraint:
    area: str
    text: str
    attempts: int = 0

MAPPING_PROMPT = """
Convert this operational constraint into a generic constraint type.

Constraint types:
- limit: maximum value (e.g., "vehicle can carry max 5000 kg")
- require: mandatory condition (e.g., "must use generator van for vaccines")
- forbid: prohibited action (e.g., "trucks cannot cross Dhok Bridge")
- priority: ordering preference (e.g., "prioritize School camp")
- time_window: temporal restriction (e.g., "deliver before 5 PM")

Area: {area}
Constraint text: "{text}"

Return JSON:
{{
  "type": "limit|require|forbid|priority|time_window",
  "subject": "...",
  "value": "...",
  "scope": "..." or null
}}
"""

def try_map(
    uc: UnmappedConstraint,
    provider: LLMProvider,
    budget: CallBudget,
) -> Constraint | None:
    """
    Attempt to map one unmapped constraint.
    Returns None if budget exhausted.
    """
    if budget.remaining_calls == 0:
        log_unenforced(uc)
        return None
    
    prompt = MAPPING_PROMPT.format(area=uc.area, text=uc.text)
    
    try:
        result = call_with_retry(provider, prompt, CONSTRAINT_SCHEMA, budget, max_retries=0)
        return Constraint(
            type=result["type"],
            subject=result["subject"],
            value=result["value"],
            scope=result.get("scope"),
            source_msg_id=None,  # Will be filled in by pipeline
        )
    except Exception as e:
        logger.warning(f"Failed to map constraint: {uc.text} | Error: {e}")
        log_unenforced(uc)
        return None

def log_unenforced(uc: UnmappedConstraint) -> None:
    """Log constraints that couldn't be mapped within budget"""
    logger.warning(f"UNENFORCED constraint | Area: {uc.area} | Text: {uc.text}")
    # Also add to rejection panel in dashboard
```

---

### app/validation/schema.py: Input Validation

**Purpose**: Pydantic models, type checking, numeric range guards.

```python
from pydantic import BaseModel, Field, validator

# Numeric range limits
RANGE_LIMITS = {
    "family_count": (1, 10_000),
    "people_per_family": (1, 20),
    "ration_kg_day": (0.1, 100.0),
    "fund_amount": (0, 100_000_000),  # Rs 10 crore max
    "vehicle_capacity": (100, 50_000),  # kg
    "volunteer_hours": (1, 16),
    "camp_capacity": (10, 5_000),
}

class Fact(BaseModel):
    key: str
    subject: str
    value: Any
    unit: str | None = None
    
    @validator("key")
    def key_must_be_known(cls, v):
        if v not in FACT_KEYS:
            raise ValueError(f"Unknown fact key: {v}")
        return v
    
    @validator("value")
    def value_must_be_in_range(cls, v, values):
        key = values.get("key")
        if key in RANGE_LIMITS and isinstance(v, (int, float)):
            min_val, max_val = RANGE_LIMITS[key]
            if not (min_val <= v <= max_val):
                raise ValueError(
                    f"{key}={v} outside realistic range [{min_val}, {max_val}]"
                )
        return v

class Message(BaseModel):
    id: int
    sender: str
    sender_category: str
    date: str
    effective_from: str | None = None
    kind: Literal["fact", "rule", "instruction", "irrelevant"]
    affected_areas: list[str]
    facts: list[Fact] = []
    constraints: list[Constraint] = []
    unmapped: list[dict] = []
    supersedes: bool = False
    
    @validator("sender_category")
    def category_must_be_known(cls, v):
        if v not in AUTHORITY_LEVELS:
            return "unknown"  # Default to unknown
        return v

class ReaderOutput(BaseModel):
    schema_version: str = "1.0"
    messages: list[Message]
    
    @validator("schema_version")
    def version_must_match(cls, v):
        if v != "1.0":
            raise ValueError(f"Unsupported schema version: {v}")
        return v

def sanitize_input(text: str) -> str:
    """
    Clean and validate input text before LLM processing.
    """
    # Length limit
    if len(text) > 50_000:
        raise ValueError("Message too long (max 50k chars)")
    
    # Security patterns
    FORBIDDEN_PATTERNS = [
        r"<script",           # XSS
        r"javascript:",
        r"DROP\s+TABLE",      # SQL injection (paranoid)
        r"rm\s+-rf",          # Command injection
        r"\x00",              # Null bytes
    ]
    
    for pattern in FORBIDDEN_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            raise SecurityError(f"Suspicious content detected: {pattern}")
    
    # Unicode normalization
    text = unicodedata.normalize("NFKC", text)
    
    # Remove zero-width characters
    text = re.sub(r"[\u200b-\u200f\u202a-\u202e\ufeff]", "", text)
    
    # Normalize whitespace
    return " ".join(text.split())
```

---

### app/validation/authority.py: Conflict Resolution

**Purpose**: Resolve message conflicts using authority hierarchy and recency.

```python
def resolve_conflict(fact_a: Fact, fact_b: Fact, msg_a: Message, msg_b: Message) -> Fact:
    """
    Given two conflicting facts from different messages, return the winner.
    Rules:
    1. Higher authority level wins
    2. If equal authority, more recent wins
    3. If timestamps equal, fail (should not happen in real data)
    """
    auth_a = AUTHORITY_LEVELS[msg_a.sender_category]
    auth_b = AUTHORITY_LEVELS[msg_b.sender_category]
    
    if auth_a > auth_b:
        return fact_a
    elif auth_b > auth_a:
        return fact_b
    else:
        # Equal authority, check recency
        date_a = parse_date(msg_a.date)
        date_b = parse_date(msg_b.date)
        
        if date_a > date_b:
            return fact_a
        elif date_b > date_a:
            return fact_b
        else:
            # Equal timestamps - should not happen
            raise ValueError(
                f"Cannot resolve conflict: messages {msg_a.id} and {msg_b.id} "
                f"have equal authority and timestamps"
            )

def check_authority(message: Message) -> tuple[bool, str | None]:
    """
    Verify message sender has authority to make changes.
    Returns (allowed, rejection_reason)
    """
    category = message.sender_category
    
    # Media cannot change anything
    if category == "media":
        return False, "Media messages are informational only"
    
    # Unknown senders: can provide operational facts but not funds/policy
    if category == "unknown":
        for constraint in message.constraints:
            if constraint.subject in ["fund", "policy"]:
                return False, "Unknown sender cannot modify funds or policy rules"
        # Operational facts are allowed but flagged
        logger.warning(f"Message {message.id} from unknown sender - facts accepted with flag")
        return True, None
    
    return True, None
```

---

### app/validation/feasibility.py: Constraint Enforcement

**Purpose**: Verify allocations satisfy physical and logical constraints.

```python
def check_feasibility(state: State, constraints: list[Constraint]) -> tuple[bool, str | None]:
    """
    Verify all feasibility constraints are satisfied.
    Returns (feasible, violation_message)
    """
    checker = ConstraintChecker(state, constraints)
    
    # Check vehicle payload limits
    for vehicle_name, vehicle in state.vehicles.items():
        limit_constraint = find_constraint(constraints, "limit", f"vehicle.{vehicle_name}.payload")
        if limit_constraint and vehicle.load > limit_constraint.value:
            return False, (
                f"Vehicle {vehicle_name} exceeds payload: "
                f"{vehicle.load} kg > {limit_constraint.value} kg"
            )
    
    # Check road closures
    for route_name, route in state.roads.items():
        if route.closed and route.in_use:
            return False, f"Route {route_name} is closed but assigned"
    
    # Check cold chain requirement
    for allocation in state.medical_allocations:
        if allocation.requires_cold_chain:
            vehicle = state.vehicles[allocation.vehicle_name]
            if not vehicle.has_cold_box:
                return False, (
                    f"Medicine {allocation.medicine_name} requires cold chain "
                    f"but vehicle {vehicle.name} lacks cold box"
                )
    
    # Check fund pools
    for pool_name, pool in state.funds.items():
        if pool.spent > pool.released:
            return False, (
                f"Fund pool {pool_name} overspent: "
                f"{pool.spent} > {pool.released}"
            )
    
    # Check work hours
    for shift in state.shifts:
        if shift.hours > 16:
            return False, f"Shift exceeds max 16 hours: {shift.hours}"
    
    return True, None

def find_constraint(
    constraints: list[Constraint],
    ctype: str,
    subject: str
) -> Constraint | None:
    """Find first constraint matching type and subject"""
    for c in constraints:
        if c.type == ctype and c.subject == subject:
            return c
    return None
```

---

### app/validation/conflict.py: Staleness and Effective Dates

**Purpose**: Handle temporal constraints and supersession.

```python
def parse_date(date_str: str) -> datetime:
    """
    Parse dates in multiple formats.
    "16 Nov", "16 November", "16-11-2024", "2024-11-16"
    """
    FORMATS = [
        "%d %b",
        "%d %B",
        "%d-%m-%Y",
        "%Y-%m-%d",
    ]
    
    for fmt in FORMATS:
        try:
            dt = datetime.strptime(date_str, fmt)
            # If year not provided, assume current year
            if "%Y" not in fmt:
                dt = dt.replace(year=datetime.now().year)
            return dt
        except ValueError:
            continue
    
    raise ValueError(f"Unparseable date: {date_str}")

def check_staleness(
    new_fact: Fact,
    new_msg: Message,
    existing_fact: Fact,
    existing_msg: Message,
) -> tuple[bool, str | None]:
    """
    Check if new fact is stale compared to existing fact.
    Returns (is_stale, reason)
    """
    new_date = parse_date(new_msg.date)
    existing_date = parse_date(existing_msg.date)
    
    # Check effective_from dates if present
    if new_msg.effective_from:
        new_effective = parse_date(new_msg.effective_from)
    else:
        new_effective = new_date
    
    if existing_msg.effective_from:
        existing_effective = parse_date(existing_msg.effective_from)
    else:
        existing_effective = existing_date
    
    # New fact is stale if its effective date is older
    if new_effective < existing_effective:
        return True, (
            f"Stale fact: effective date {new_effective.date()} "
            f"older than existing {existing_effective.date()}"
        )
    
    return False, None

def handle_supersession(messages: list[Message]) -> list[Message]:
    """
    Process supersedes flags to remove outdated messages.
    """
    # Build supersession graph
    superseded_ids = set()
    for msg in messages:
        if msg.supersedes:
            # This message supersedes all earlier messages in its affected areas
            for area in msg.affected_areas:
                for other_msg in messages:
                    if (other_msg.id < msg.id and
                        area in other_msg.affected_areas):
                        superseded_ids.add(other_msg.id)
    
    # Filter out superseded messages
    return [msg for msg in messages if msg.id not in superseded_ids]
```

---

## Data Models

### Core Data Structures

```python
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Any

@dataclass
class Event:
    seq: int
    timestamp: datetime
    msg_id: int | None
    type: Literal["apply", "reject", "revert"]
    area: str | None
    data: dict
    rule_id: str | None
    
    def to_dict(self) -> dict:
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
    def from_dict(cls, d: dict) -> "Event":
        return cls(
            seq=d["seq"],
            timestamp=datetime.fromisoformat(d["timestamp"]),
            msg_id=d.get("msg_id"),
            type=d["type"],
            area=d.get("area"),
            data=d["data"],
            rule_id=d.get("rule_id"),
        )

@dataclass
class Camp:
    name: str
    capacity: int
    allocated: int = 0
    vehicle_accessible: bool = True
    women_and_children: int = 0
    
    @property
    def remaining_capacity(self) -> int:
        return self.capacity - self.allocated

@dataclass
class Fund:
    name: str
    pool: str  # food, transport, medical, shelter
    amount: int
    release_date: datetime
    released: int = 0  # Amount released so far
    spent: int = 0
    
    @property
    def balance(self) -> int:
        return self.released - self.spent

@dataclass
class Vehicle:
    name: str
    type: str  # truck, pickup, van
    payload_capacity: int  # kg
    cost_per_trip: int
    has_cold_box: bool = False
    has_generator: bool = False
    load: int = 0
    trips: list[dict] = field(default_factory=list)

@dataclass
class Road:
    name: str
    closed: bool = False
    allowed_vehicles: list[str] = field(default_factory=list)
    in_use: bool = False

@dataclass
class AreaResult:
    area: str
    allocations: dict
    cost: int
    provenance: dict[str, list[int]]  # decision → source message IDs
    shortfalls: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    
    def to_dict(self) -> dict:
        return {
            "area": self.area,
            "allocations": self.allocations,
            "cost": self.cost,
            "provenance": self.provenance,
            "shortfalls": self.shortfalls,
            "assumptions": self.assumptions,
        }

@dataclass
class PlanOutput:
    areas: dict[str, AreaResult]
    trace: list[dict]
    rejections: list[dict]
    blockers: list[dict]
    timestamp: datetime
    
    def to_dict(self) -> dict:
        return {
            "areas": {name: result.to_dict() for name, result in self.areas.items()},
            "trace": self.trace,
            "rejections": self.rejections,
            "blockers": self.blockers,
            "timestamp": self.timestamp.isoformat(),
        }
    
    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2)
    
    def to_text(self) -> str:
        """Human-readable plan + trace for CLI and file export"""
        lines = []
        lines.append("=" * 80)
        lines.append("FLOOD RELIEF PLAN")
        lines.append(f"Generated: {self.timestamp.isoformat()}")
        lines.append("=" * 80)
        lines.append("")
        
        for area_name, result in self.areas.items():
            lines.append(f"## {area_name.upper()}")
            lines.append("")
            lines.append(json.dumps(result.allocations, indent=2))
            lines.append(f"Cost: Rs {result.cost:,}")
            if result.shortfalls:
                lines.append("Shortfalls:")
                for sf in result.shortfalls:
                    lines.append(f"  - {sf}")
            if result.assumptions:
                lines.append("Assumptions:")
                for assume in result.assumptions:
                    lines.append(f"  - {assume}")
            lines.append("")
        
        # Trace
        lines.append("=" * 80)
        lines.append("TRACE")
        lines.append("=" * 80)
        for entry in self.trace:
            lines.append(
                f"{entry['seq']}. {entry['model']} | {entry['area']} | "
                f"in:{entry['tokens_in']} out:{entry['tokens_out']} total:{entry['tokens_total']}"
            )
        
        # Totals
        total_in = sum(e["tokens_in"] for e in self.trace)
        total_out = sum(e["tokens_out"] for e in self.trace)
        total_all = sum(e["tokens_total"] for e in self.trace)
        lines.append("")
        lines.append(f"TOTAL: in:{total_in} out:{total_out} total:{total_all}")
        
        # Rejections
        if self.rejections:
            lines.append("")
            lines.append("=" * 80)
            lines.append("REJECTED MESSAGES")
            lines.append("=" * 80)
            for rej in self.rejections:
                lines.append(
                    f"Message #{rej['msg_id']} | Rule: {rej['rule']} | "
                    f"Reason: {rej['reason']}"
                )
        
        # Blockers
        if self.blockers:
            lines.append("")
            lines.append("=" * 80)
            lines.append("BLOCKERS")
            lines.append("=" * 80)
            for blk in self.blockers:
                lines.append(f"{blk['description']}")
        
        return "\n".join(lines)
```

---


## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property Reflection

Before listing properties, eliminating redundancies from the prework analysis:

- Requirements 3.8/4.8 (authority conflict) are the same property — keeping one comprehensive version
- Requirements 3.9/4.9 (recency conflict) are the same property — keeping one version
- Requirements 5.1/5.5/6.10 (dependency graph recomputation) are the same property — keeping one version
- Requirements 10.4/11.2 (cold chain) are the same property — keeping one version
- Requirements 2.6 (invariants hold) is covered by the individual solver invariant properties
- Requirements 7.2/7.3 (event log append) can be combined into one "every operation appends an event" property

---

### Property 1: Unicode Zero-Width Character Removal

*For any* string containing Unicode zero-width characters (U+200B through U+200F, U+202A through U+202E, U+FEFF), the normalize_text function SHALL produce an output string that contains none of those zero-width characters.

**Validates: Requirements 1.3**

---

### Property 2: Fuzzy Number Coverage

*For any* operational message string containing number tokens (integers, comma-separated, lakh notation, decimal), and any reader output produced from that message, the coverage check SHALL identify every number from the input as present in the output after normalization.

**Validates: Requirements 1.4**

---

### Property 3: Date Parsing Completeness

*For any* date string in a valid supported format ("%d %b", "%d %B", "%d-%m-%Y", "%Y-%m-%d"), the parse_date function SHALL return a datetime object without raising ValueError.

**Validates: Requirements 1.12**

---

### Property 4: Input Sanitization Rejection

*For any* input string containing at least one forbidden pattern (script tags, SQL injection markers, command injection patterns, null bytes), the sanitize_input function SHALL raise a SecurityError before returning.

**Validates: Requirements 1.14, 15.2–15.5**

---

### Property 5: Schema Validation Rejects Invalid Data

*For any* message object with at least one schema violation (wrong type, negative numeric value, value outside realistic range), the schema validator SHALL raise a validation error and not add the message to the validated set.

**Validates: Requirements 3.2, 15.7, 15.8**

---

### Property 6: Authority-Based Conflict Resolution

*For any* two messages that assert conflicting values for the same fact, where the messages have different sender authority levels, the conflict resolver SHALL return the fact from the message with the higher authority level.

**Validates: Requirements 3.8, 4.8**

---

### Property 7: Recency-Based Conflict Resolution

*For any* two messages that assert conflicting values for the same fact, where the messages have equal sender authority levels, the conflict resolver SHALL return the fact from the more recent message.

**Validates: Requirements 3.9, 4.9**

---

### Property 8: Staleness Rejection

*For any* incoming fact whose effective date is strictly older than the existing state's effective date for the same fact key and subject, the staleness check SHALL reject the incoming fact and leave the state unchanged.

**Validates: Requirements 3.10**

---

### Property 9: Rejection Log Completeness

*For any* message rejected at any validation stage, the resulting rejection log entry SHALL contain a non-null rule_id, msg_id, and reason string.

**Validates: Requirements 3.12**

---

### Property 10: Dependency Graph Correctness

*For any* set of changed fact keys, get_affected_areas SHALL return exactly the set of areas whose DEPENDENCIES contain at least one of the changed facts (including transitive dependents), and no area whose DEPENDENCIES contain none of the changed facts.

**Validates: Requirements 5.1, 5.5, 6.10**

---

### Property 11: Rollback Preserves Previous Valid State

*For any* update that causes an invariant violation after solving, the state after the rollback SHALL be byte-for-byte identical to the state before the update began.

**Validates: Requirements 5.7**

---

### Property 12: Event Log Monotonicity

*For any* sequence of operations (accepted, rejected, or rolled back), the event log SHALL contain exactly one new event per operation, event sequence numbers SHALL be strictly increasing, and no prior event SHALL be mutated or removed.

**Validates: Requirements 7.1, 7.2, 7.3, 7.5**

---

### Property 13: State Projection Determinism

*For any* event log, calling project(events) SHALL return the same State regardless of how many times it is called (idempotent and deterministic). The projected state SHALL reflect all "apply" events and SHALL not reflect any fact changes from "reject" or "revert" events.

**Validates: Requirements 7.6**

---

### Property 14: Shelter Capacity Invariant

*For any* shelter solver output, the number of allocated families at each camp SHALL be less than or equal to that camp's declared capacity, and the total allocated families across all camps SHALL be less than or equal to the total families input.

**Validates: Requirements 8.3**

---

### Property 15: Shelter Prioritizes Accessible Camps

*For any* set of camps with mixed accessibility, the shelter solver SHALL fill vehicle-accessible camps to capacity before allocating any families to cut-off camps.

**Validates: Requirements 8.2**

---

### Property 16: Allocation Provenance Completeness

*For any* area solver result, every allocation decision in the AreaResult.provenance dict SHALL contain at least one source message ID.

**Validates: Requirements 2.7, 8.7, 9.7, 10.10, 11.8, 12.7, 13.5**

---

### Property 17: Food Cost Formula Invariant

*For any* food solver output with family_count F, ration_rate R (kg/day), and cost_rate C (Rs/kg), the computed food_cost SHALL equal F × R × 5 × C, and food_cost SHALL be less than or equal to the released food pool balance.

**Validates: Requirements 9.1, 9.3**

---

### Property 18: Fund Pool Isolation

*For any* complete plan output containing allocations from all solvers, the total spend attributed to each named fund pool SHALL not exceed that pool's released balance, and no pool's funds SHALL appear in another pool's spend column.

**Validates: Requirements 9.6, 12.2**

---

### Property 19: Vehicle Payload Invariant

*For any* transport solver output, the total load on each vehicle trip SHALL be strictly less than or equal to that vehicle's declared payload_capacity.

**Validates: Requirements 10.2**

---

### Property 20: Road Closure Invariant

*For any* transport or medical solver output, no vehicle trip SHALL be assigned to a road that is marked as closed in the current state.

**Validates: Requirements 10.3**

---

### Property 21: Cold Chain Invariant

*For any* transport or medical solver output involving medicines marked as cold_chain=true, the carrying vehicle SHALL have both has_cold_box=true and has_generator=true.

**Validates: Requirements 10.4, 11.2**

---

### Property 22: Doctor Hours Invariant

*For any* shifts/medical solver output, the total hours assigned to any single doctor SHALL be less than or equal to the maximum daily hours constraint (default: 16 hours).

**Validates: Requirements 11.4, 13.2**

---

### Property 23: Budget Pool Balance Correctness

*For any* budget solver output, each pool's computed balance SHALL equal that pool's released_amount minus the sum of all area costs charged to that pool, and no balance SHALL be negative.

**Validates: Requirements 12.4, 12.5**

---

### Property 24: Shift Coverage Invariant

*For any* shifts solver output with C camps, the rota SHALL contain exactly 2 × C shift slots per day, and each slot SHALL have at least the minimum declared volunteer count.

**Validates: Requirements 13.1, 13.3**

---

### Property 25: Trace Entry Completeness

*For any* LLM call recorded in the tracer, the trace entry SHALL contain non-null values for seq (integer ≥ 1), model (string), area (string or "reading"), tokens_in (integer ≥ 0 or the string "not reported"), tokens_out (integer ≥ 0 or "not reported"), and tokens_total.

**Validates: Requirements 14.1, 14.2**

---

### Property 26: Trace Token Totals

*For any* completed run with N trace entries each containing numeric token counts, the run-level total tokens SHALL equal the sum of tokens_total across all entries.

**Validates: Requirements 14.5**

---

### Property 27: LLM Output Injection Rejection

*For any* JSON string returned by an LLM provider that contains at least one known injection indicator phrase (case-insensitive), the validate_llm_response function SHALL raise a SecurityError before the response is used.

**Validates: Requirements 15.9**

---

### Property 28: Reader Output Round-Trip

*For any* valid ReaderOutput object, the composition pretty_print then parse SHALL produce an object that is structurally equivalent to the original (same message IDs, same facts, same constraints, same sender categories).

**Validates: Requirements 25.4**

---

## Key Algorithms

### Dependency Graph Traversal

```python
def get_affected_areas(changed_facts: set[str]) -> list[str]:
    """
    DFS from each changed fact, collecting dependent areas.
    Raises ValueError if a cycle is detected.
    Returns deduplicated list of affected areas.
    """
    visited: set[str] = set()
    stack: list[str] = []  # For cycle detection

    def dfs(area: str) -> None:
        if area in stack:
            raise ValueError(
                f"Circular dependency: {' → '.join(stack + [area])}"
            )
        if area in visited:
            return  # Already processed, skip

        stack.append(area)
        visited.add(area)

        # Follow transitive area-to-area dependencies
        for dep in DEPENDENCIES.get(area, set()):
            if dep in AREA_NAMES:
                dfs(dep)  # This area itself is a dependency

        stack.pop()

    # Start DFS from areas directly affected by changed facts
    for fact in changed_facts:
        for area, deps in DEPENDENCIES.items():
            # Check exact key match and prefix match
            if fact in deps or any(dep.startswith(fact + ":") for dep in deps):
                dfs(area)

    return sorted(visited)  # Sorted for determinism
```

### Authority-Based Conflict Resolution

```python
def resolve_conflict(
    fact_a: Fact,
    msg_a: Message,
    fact_b: Fact,
    msg_b: Message,
) -> Fact:
    """
    Given two facts asserting conflicting values, return the authoritative one.
    
    Priority:
      1. Higher authority level wins
      2. If equal authority, more recent date wins
    """
    auth_a = AUTHORITY_LEVELS[msg_a.sender_category]
    auth_b = AUTHORITY_LEVELS[msg_b.sender_category]

    if auth_a > auth_b:
        log_conflict(fact_a, msg_a, fact_b, msg_b, winner="a", reason="authority")
        return fact_a
    elif auth_b > auth_a:
        log_conflict(fact_a, msg_a, fact_b, msg_b, winner="b", reason="authority")
        return fact_b
    else:
        # Equal authority — use recency
        date_a = parse_date(msg_a.date)
        date_b = parse_date(msg_b.date)

        if date_a >= date_b:
            log_conflict(fact_a, msg_a, fact_b, msg_b, winner="a", reason="recency")
            return fact_a
        else:
            log_conflict(fact_a, msg_a, fact_b, msg_b, winner="b", reason="recency")
            return fact_b

def log_conflict(
    fact_a: Fact, msg_a: Message,
    fact_b: Fact, msg_b: Message,
    winner: str, reason: str,
) -> None:
    logger.info(
        f"CONFLICT resolved: msg #{msg_a.id} (auth={AUTHORITY_LEVELS[msg_a.sender_category]}) "
        f"vs msg #{msg_b.id} (auth={AUTHORITY_LEVELS[msg_b.sender_category]}) | "
        f"winner: {winner} | reason: {reason}"
    )
```

### Event Log Projection

```python
def project(events: list[Event]) -> State:
    """
    Rebuild current state by replaying events in sequence order.
    
    - "apply" events update state
    - "reject" events are recorded but don't change state (they were never applied)
    - "revert" events indicate a rollback happened; corresponding "apply" was not committed
    
    Complexity: O(n) where n is number of events
    """
    state = State()
    
    # Sort by sequence number for determinism
    sorted_events = sorted(events, key=lambda e: e.seq)
    
    for event in sorted_events:
        if event.type == "apply":
            apply_event_to_state(state, event)
        # "reject" and "revert" events do not modify state;
        # they exist solely for the audit trail
    
    return state

def apply_event_to_state(state: State, event: Event) -> None:
    """
    Mutate state according to one apply event.
    Each area has its own application logic.
    """
    if event.area == "shelter":
        for camp_name, allocation in event.data.get("camps", {}).items():
            if camp_name in state.camps:
                state.camps[camp_name].allocated = allocation["families"]
                state.camps[camp_name].women_and_children = allocation.get("women_and_children", 0)
            else:
                state.camps[camp_name] = Camp(**allocation)
    
    elif event.area == "food":
        state.ration_rate = event.data.get("ration_rate", state.ration_rate)
        state.food_cost = event.data.get("cost", 0)
    
    elif event.area == "transport":
        for vehicle_name, assignment in event.data.get("assignments", {}).items():
            if vehicle_name in state.vehicles:
                state.vehicles[vehicle_name].trips = assignment["trips"]
    
    elif event.area == "budget":
        for pool_name, budget in event.data.get("pools", {}).items():
            if pool_name in state.funds:
                state.funds[pool_name].spent = budget["spent"]
                state.funds[pool_name].released = budget["released"]
    
    # ... other areas
    
    # Always record provenance
    state.provenance.update(event.data.get("provenance", {}))
```

### Graceful Degradation

```python
import asyncio

async def solve_with_timeout(
    solver: BaseSolver,
    state: State,
    constraints: list[Constraint],
    deadline: float,
) -> AreaResult:
    """
    Run solver with timeout-based fallback to fast (greedy) mode.
    
    - Attempts full optimal solution first
    - Falls back to greedy approximation at 45s
    - Returns approximate but invariant-satisfying plan
    """
    loop = asyncio.get_running_loop()
    start_time = loop.time()
    
    # Launch optimal solver as a task
    optimal_task = asyncio.create_task(
        asyncio.to_thread(solver.solve, state, constraints)
    )
    
    try:
        # Wait until 45s deadline
        time_remaining = max(0, deadline - (loop.time() - start_time))
        result = await asyncio.wait_for(optimal_task, timeout=time_remaining)
        return result
    
    except asyncio.TimeoutError:
        # 45s budget reached — switch to greedy
        logger.warning(
            f"[{solver.area}] Optimal solve timed out at 45s, "
            "switching to greedy approximation"
        )
        optimal_task.cancel()
        
        # Greedy solve is fast and synchronous
        result = solver.fast_solve(state, constraints)
        result.is_approximate = True
        
        logger.info(f"[{solver.area}] Greedy solve complete, result marked as approximate")
        return result
```

### Concurrent Solver Execution

```python
async def run_solvers_concurrently(
    affected_areas: list[str],
    state: State,
    constraints: list[Constraint],
    deadline: float,
) -> dict[str, AreaResult]:
    """
    Run all affected-area solvers concurrently using asyncio.
    Independent solvers run in parallel; results collected when all complete.
    """
    start_time = asyncio.get_event_loop().time()
    
    async def run_one(area: str) -> tuple[str, AreaResult]:
        solver = SOLVERS[area]
        elapsed = asyncio.get_event_loop().time() - start_time
        remaining = deadline - elapsed
        
        result = await solve_with_timeout(solver, state, constraints, remaining)
        return area, result
    
    # Run all affected solvers concurrently
    tasks = [run_one(area) for area in affected_areas]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    
    area_results = {}
    for item in results:
        if isinstance(item, Exception):
            raise item
        area_name, area_result = item
        area_results[area_name] = area_result
    
    return area_results
```

### Solver Interface

```python
from abc import ABC, abstractmethod

class BaseSolver(ABC):
    """
    Abstract base for all area solvers.
    Concrete implementations follow this interface.
    """
    
    @property
    @abstractmethod
    def area(self) -> str:
        """Area name: shelter, food, transport, medical, budget, shifts"""
        pass
    
    @abstractmethod
    def solve(self, state: State, constraints: list[Constraint]) -> AreaResult:
        """
        Compute optimal allocation for this area.
        Must satisfy all invariants.
        May take up to 45 seconds before graceful degradation kicks in.
        """
        pass
    
    @abstractmethod
    def fast_solve(self, state: State, constraints: list[Constraint]) -> AreaResult:
        """
        Greedy approximation — must complete in < 1 second.
        Result must still satisfy all invariants.
        """
        pass
    
    @abstractmethod
    def invariants(self) -> list[Callable[[AreaResult], bool]]:
        """
        Return list of invariant-checking functions.
        Each takes an AreaResult and returns True if invariant holds.
        Called by the pipeline after solving.
        """
        pass
    
    def check_invariants(self, result: AreaResult) -> tuple[bool, str | None]:
        """
        Run all invariants against result.
        Returns (all_pass, first_violation_message).
        """
        for inv_check in self.invariants():
            try:
                if not inv_check(result):
                    return False, f"Invariant violated: {inv_check.__name__}"
            except Exception as e:
                return False, f"Invariant check raised exception: {e}"
        return True, None
```

---

## Error Handling Strategy

### Error Categories and Responses

| Error | Detection | Response |
|---|---|---|
| LLM timeout (>30s) | `asyncio.TimeoutError` | Retry once with same prompt |
| LLM retry fails | Second `TimeoutError` | Keep last valid plan, log error |
| Invalid JSON from LLM | `json.JSONDecodeError` | Retry once with error message in prompt |
| Schema validation failure | `pydantic.ValidationError` | Reject message, log details, continue |
| Invariant violation post-solve | `InvariantError` | Append "revert" event, rollback state copy |
| Disk write failure | `OSError` | Log error, keep plan in memory, alert user |
| Network error | `ConnectionError` | Exponential backoff, 3 attempts (1s, 2s, 4s) |
| Memory error | `MemoryError` | Dump event log to disk, exit gracefully |
| Corrupted state.json | `json.JSONDecodeError` | Rename to `.backup`, start fresh |
| Budget exhausted | `BudgetExceeded` | Mark remaining unmapped as UNENFORCED, return plan |
| Path traversal | `SecurityError` | Reject write, log security event |
| Prompt injection in output | `SecurityError` | Reject LLM response, retry once |

### Rejection Log Format

```
REJECTED msg #14 | rule: vehicle.max_payload (1000 kg, from msg #7) | requested: 10000 kg | plan unchanged
```

### BLOCKER Format

When two rules cannot both hold simultaneously:

```
BLOCKER: BHU requires 110+ people AND requires pickup-only vehicles AND vaccines require cold-box van.
Cold-box van cannot reach BHU via pickup-only routes.
Fallback: Cold-chain medicines remain at School/Hall. BHU patients referred to van-reachable camps.
Sources: msg #3 (BHU capacity), msg #9 (road restriction), msg #12 (cold chain requirement)
```

---

## Testing Strategy

### Framework Selection

The property-based testing library for this project is [Hypothesis](https://hypothesis.readthedocs.io/) (Python).

**Why Hypothesis**: Native Python integration, rich strategy library for composable generators, Stateful testing support, automatic shrinking of counterexamples.

### Test Organization

```
tests/
├── unit/
│   ├── test_reader.py          # Schema, coverage check, fuzzy matching
│   ├── test_validator.py       # Authority, feasibility, staleness rules
│   ├── test_solver.py          # Individual solver invariants + properties
│   ├── test_dependency_graph.py # Dependency traversal, cycle detection
│   ├── test_event_log.py       # Projection, monotonicity properties
│   └── test_security.py        # Input sanitization, injection detection
├── integration/
│   ├── test_pipeline.py        # Full run with sample pack → match section 7
│   └── test_updates.py         # Both practice updates (Rs 280 rate, 10,000 kg truck)
└── fixtures/
    ├── pack.txt
    ├── invalid_messages/        # Boundary cases
    └── expected_results/        # From plan.md section 7
```

### Dual Testing Approach

**Unit / Property Tests** (pure logic, no I/O):
- Run via `pytest tests/unit/ --run`
- Each property test uses `@given` from Hypothesis with minimum 100 examples
- Mocked LLM provider for any tests touching client.py

**Integration Tests** (full pipeline, real file I/O):
- Run via `pytest tests/integration/ --run`
- Use test fixtures, not sample pack data
- Measure wall-clock time against 2-minute / 1-minute budgets

### Property Test Examples

Each property in the Correctness Properties section maps to exactly one Hypothesis test:

```python
# Feature: flood-relief-planner, Property 14: shelter capacity invariant
from hypothesis import given, settings
from hypothesis import strategies as st

@given(
    family_count=st.integers(min_value=1, max_value=10_000),
    camps=st.lists(
        st.builds(Camp,
            name=st.text(min_size=1, max_size=50),
            capacity=st.integers(min_value=10, max_value=5_000),
        ),
        min_size=1, max_size=10,
    ),
)
@settings(max_examples=100)
def test_shelter_capacity_invariant(family_count, camps):
    """
    Feature: flood-relief-planner
    Property 14: Shelter Capacity Invariant
    For any family_count and camp set, allocated <= capacity for each camp.
    """
    state = State(family_count=family_count, camps={c.name: c for c in camps})
    solver = ShelterSolver()
    result = solver.solve(state, constraints=[])
    
    for camp_name, allocation in result.allocations["camps"].items():
        camp = state.camps[camp_name]
        assert allocation["families"] <= camp.capacity, (
            f"Camp {camp_name}: allocated {allocation['families']} > "
            f"capacity {camp.capacity}"
        )

# Feature: flood-relief-planner, Property 28: reader output round-trip
@given(reader_output=st_reader_output())
@settings(max_examples=100)
def test_reader_round_trip(reader_output):
    """
    Feature: flood-relief-planner
    Property 28: Reader Output Round-Trip
    parse(print(output)) == output for any valid reader output.
    """
    printed = pretty_print(reader_output)
    reparsed = parse_reader_output(printed)
    
    assert len(reparsed.messages) == len(reader_output.messages)
    for orig, parsed in zip(reader_output.messages, reparsed.messages):
        assert orig.id == parsed.id
        assert orig.sender_category == parsed.sender_category
        assert len(orig.facts) == len(parsed.facts)
        assert len(orig.constraints) == len(parsed.constraints)

# Feature: flood-relief-planner, Property 10: dependency graph correctness
@given(
    changed_facts=st.frozensets(
        st.sampled_from(list(ALL_FACT_KEYS)),
        min_size=1,
    )
)
@settings(max_examples=100)
def test_dependency_graph_completeness(changed_facts):
    """
    Feature: flood-relief-planner
    Property 10: Dependency Graph Correctness
    Affected areas must be exactly those with at least one changed dependency.
    """
    affected = set(get_affected_areas(changed_facts))
    
    for area, deps in DEPENDENCIES.items():
        should_be_affected = any(
            fact in deps or any(dep.startswith(fact) for dep in deps)
            for fact in changed_facts
        )
        if should_be_affected:
            assert area in affected, (
                f"Area {area} should be affected by {changed_facts} but isn't"
            )
```

### Test Configuration

```ini
# pytest.ini
[pytest]
addopts = --hypothesis-seed=0  # Deterministic seeds in CI
markers =
    property: Property-based tests (Hypothesis)
    integration: Integration tests requiring real I/O
    smoke: One-time configuration checks
```

### Unit Test Balance

- Property tests cover universal invariants across all inputs
- Example-based unit tests cover specific scenarios not amenable to property testing:
  - Media message rejection
  - Unknown sender fund rejection
  - Effective_from date handling
  - Cold-box fallback when camp unreachable
  - Budget exhaustion with UNENFORCED markers
- Integration tests cover end-to-end pipeline with fixtures from tests/fixtures/

### Test Coverage Targets

| Module | Min Coverage | Focus |
|---|---|---|
| validation/ | 95% | All validation rules exercised |
| solvers/ | 90% | Invariants + shortfall paths |
| core/ | 90% | Event log + projection |
| llm/ | 85% | Mock-based, budget enforcement |
| server.py | 70% | WebSocket via integration |

---

## Security Architecture

### Input Sanitization Pipeline

All user-provided text (message packs, CLI updates, dashboard submissions) passes through a single sanitization gate before reaching the LLM or any application logic.

```
Raw Input
    │
    ▼
1. Length Check (> 50k chars → reject)
    │
    ▼
2. Forbidden Pattern Scan (regex against XSS, SQLi, cmdi, null bytes)
    │
    ▼
3. Unicode Normalization (NFKC, remove zero-width chars)
    │
    ▼
4. Whitespace Normalization (collapse runs to single space)
    │
    ▼
Sanitized Input → Reader / Pipeline
```

### LLM Output Validation

```
LLM Response
    │
    ▼
1. JSON Parse (ValueError → retry once)
    │
    ▼
2. Size Check (> 100KB → reject)
    │
    ▼
3. Injection Scan (phrase matching → reject)
    │
    ▼
4. Schema Validation (Pydantic → ValidationError)
    │
    ▼
Validated Output
```

### File System Safety

- All writes go to `output/` directory
- Path traversal prevention via `Path.resolve()` and `is_relative_to()`
- Maximum output file size: 10 MB
- Atomic writes: temp file → rename

### WebSocket Security

```
Connection Request
    │
    ├── Max 10 concurrent → reject with 1008 if exceeded
    │
    ▼
Connected Client
    │
    ├── Max 10 messages/minute → rate limit error + close
    ├── Max 10,000 chars per message → reject
    │
    ▼
Message → Sanitizer → Pipeline
```

### Secrets Management

- API keys read from `.env` only
- `.env` in `.gitignore`
- Keys never logged, never in traces, never in LLM prompts
- `.env.example` provides placeholder structure

---

## Concurrency Design

### Async Lock for State Updates

```python
class StateManager:
    def __init__(self):
        self._state: State = State()
        self._lock = asyncio.Lock()
    
    async def apply_update(self, message: str) -> PlanOutput:
        """
        Serialize updates — only one at a time.
        Concurrent requests queue behind this lock.
        """
        async with self._lock:
            return await self._pipeline.process(message, self._state)
```

### File Lock for Event Log

```python
class EventLog:
    def __init__(self, path: Path):
        self._path = path
        self._file_lock = threading.Lock()  # Thread-safe, not async
    
    def append(self, event: Event) -> None:
        with self._file_lock:
            # Atomic rename pattern
            tmp = self._path.with_suffix(".tmp")
            with tmp.open("a", encoding="utf-8") as f:
                json.dump(event.to_dict(), f, ensure_ascii=False)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())  # Flush to disk
            tmp.replace(self._path)  # Atomic on POSIX
```

### Solver Concurrency Boundaries

Independent areas run concurrently via `asyncio.gather`. Areas that depend on each other (via the dependency graph) run sequentially — the dependency graph traversal determines order.

```python
# Independent: food and shifts don't share dependencies
# Can run concurrently: asyncio.gather(food_task, shifts_task)

# Dependent: budget depends on food, transport, medical
# Must run after: await asyncio.gather(food, transport, medical)
#                 then: await budget_task
```

---

## Configuration

### Environment Variables

```ini
# .env
LLM_PROVIDER=openai          # openai | anthropic | google
LLM_MODEL=gpt-4o             # Model name for chosen provider
LLM_API_KEY=sk-...           # Provider API key (never commit)
```

### Provider Swap

Change only `.env`. No code changes required. The `create_provider()` factory in `app/llm/client.py` reads `LLM_PROVIDER` and instantiates the corresponding adapter. All adapters implement `LLMProvider` and return the same `TokenUsage` structure.

### Runtime Configuration

| Setting | Location | Default |
|---|---|---|
| Max LLM calls per update | `CallBudget.max_calls` | 5 |
| Update wall-clock deadline | `CallBudget.max_duration` | 50s |
| Graceful degradation threshold | `solve_with_timeout` | 45s |
| LLM call timeout | `provider.call()` | 30s |
| Max concurrent WebSocket connections | `ConnectionManager.max_connections` | 10 |
| WebSocket rate limit | `ConnectionManager.rate_limit` | 10 msg/min |
| Input size limit | `sanitize_input` | 50,000 chars |
| Fact key numeric ranges | `RANGE_LIMITS` | See schema.py |
