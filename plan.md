# HackSphere 2026: Flood Relief Camp & Supply Distribution Plan

## 1. Goal and Constraints

Read a `.txt` message pack (English + Roman Urdu) and produce a valid 5-day plan for `shelter`, `food`, `transport`, `medical`, `budget`, `shifts`.

- One command, no flags, hints, role picks or typed facts.
- Full run `< 2 min`. Update `<= 5` model calls and `< 1 min`; only affected areas call the model.
- Trace: numbered calls with model, one area tag, input, output, and input/output/total tokens as reported by the API. Totals for the full run and each update.
- Invalid messages leave the plan valid, and the trace names the rule broken.
- **Core principle:** the LLM reads language; code does arithmetic, scheduling and validation.
- **Out of scope:** local-model bonus, Jev or any router model, role registry, role selector.

## 2. Model Calls

| Run | Calls | Behaviour |
|---|---|---|
| Full run | 1 | One batched `reading` call over all messages |
| Retry | +1 max | Only messages that failed schema or coverage checks |
| Update | 1 | `reading` on the new message, returns `affected_areas` |
| Unmapped constraint | +1 per affected area | Area call converts it into generic constraint types |
| Invalid update | 1 normally | Read, rejected by code, plan unchanged |

Rules:
- Hard cap of 5 calls and a 50 s deadline per update, enforced in code.
- Constraints still unmapped at the cap are shown as `UNENFORCED`, never silently dropped.
- Every attempt is logged, including failures. If the API returns no usage, log `not reported`. Never estimate.

**Open question for the help desk:** is an update with only a `reading` call (zero area-tagged calls) acceptable? The answer also decides the prediction slip.

## 3. Reader Contract

```json
{
  "schema_version": "1.0",
  "messages": [{
    "id": 8,
    "sender": "Driver",
    "sender_category": "driver",
    "date": "16 Nov",
    "effective_from": null,
    "kind": "fact | rule | instruction | irrelevant",
    "affected_areas": ["transport"],
    "facts": [{"key": "route.allowed_vehicles", "subject": "BHU grounds", "value": ["pickup"], "unit": null}],
    "constraints": [{"type": "forbid", "subject": "truck", "value": "cross", "scope": "Dhok Bridge"}],
    "unmapped": [{"area": "transport", "text": "..."}],
    "supersedes": false
  }]
}
```

- `sender_category`: `official | ngo | finance | donor | supplier | transport | driver | medical | volunteer | village | media | unknown`
- Constraint types: `limit | require | forbid | priority | time_window`
- Fact keys come from a fixed list in the prompt (camp capacity, family count, people per family, ration kg/day, rate, fund, release date, vehicle, volunteer count, hours, etc.). Names of camps, vehicles and funds come only from the messages.
- Prompt examples must use invented values, never sample pack content.
- Schema versioning: add a migration layer in `reader.py` to handle old schema versions during iterative development.

**Coverage check (code):** every message ID is returned, and every number in an operational message appears in its extracted output after normalising commas, dates and times. Use fuzzy matching for numbers (handle `"10,000"` vs `"10000"`, `"Rs 2.5 lakh"` vs `"250000"`).

## 4. Validation and Commit

Run in this order on a **copy** of the state:

1. **Schema:** types, units, non-negative values.
2. **Relevance:** irrelevant requests are logged and ignored.
3. **Authority:** `media` changes nothing. `unknown` cannot change funds or policy rules; its valid operational facts are accepted and flagged.
4. **Feasibility:** reject instructions that break a limit (payload, closed road, cold chain, work hours, fund pool).
5. **Conflicts:** apply rules stated in the messages (e.g. use the higher family count). When no message rule exists, use authority level, then recency.
6. **Staleness:** an older fact never replaces a newer one. Honour `effective_from`.
7. **Solve** affected areas and their dependents (derived from the dependency graph).
8. **Check invariants**, then commit, or roll back and log the rule.

Newest does not automatically win: feasibility runs before supersession.

**Authority levels (descending):**

| Level | Categories |
|---|---|
| 10 | official |
| 8 | ngo |
| 7 | finance |
| 6 | donor, supplier |
| 4 | transport, driver, medical, volunteer |
| 2 | village |
| 1 | unknown, media |

**Wrong message vs real shortage:** an impossible instruction is rejected. A valid fact that creates scarcity (more families than capacity, less money) is accepted, and the unmet amount is shown under the priority rule.

Log format: `REJECTED msg #14 | rule: vehicle.max_payload (1000 kg, from msg #7) | requested: 10000 kg | plan unchanged`

## 5. Solvers (0 tokens)

| Area | Computes | Invariants |
|---|---|---|
| `shelter` | Camp allocation, women-and-children section, bedding kits | Capacity kept, separate section |
| `food` | Families x ration x days, cost at effective rate | Food pool only, spend within released cash |
| `transport` | Vehicles, trips, routes, cost | Payload, closed roads, medicines in generator + cold-box van |
| `medical` | Medicine packs, cold chain, doctor rota | Medical pool only, doctor within hours |
| `budget` | Spend and balance per pool and release date | No cross-pool movement |
| `shifts` | Volunteer and doctor rota | Max hours, minimum per camp per shift |

**Dependency graph (recompute in code, no extra model call):**

```python
DEPENDENCIES = {
    "food":      {"family_count", "ration_rate", "fund_pool:food"},
    "transport": {"family_count", "vehicle", "road", "fund_pool:transport"},
    "medical":   {"family_count", "vehicle", "road", "fund_pool:medical"},
    "shelter":   {"family_count", "camp_capacity"},
    "budget":    {"family_count", "ration_rate", "road", "vehicle", "fund_pool:*"},
    "shifts":    {"volunteer_count", "hours"},
}
```

When a fact changes, `get_affected_areas(changed_facts)` traverses the graph and returns only the areas that need recomputation. This replaces the hardcoded dependency list and makes future extensions explicit.

**Solver interface:** every area solver extends a common base so the pipeline treats them uniformly:

```python
class BaseSolver(ABC):
    @abstractmethod
    def solve(self, state: State, constraints: list[Constraint]) -> AreaResult:
        pass

    @abstractmethod
    def invariants(self) -> list[Callable[[AreaResult], bool]]:
        pass
```

**Shortfall handling:** never cross pools. Cover essential food and medicine for all families day by day, cut-off camps first. Defer later days and log the gap.

**Blockers:** if two rules cannot both hold, keep both, show a `BLOCKER`, and apply the safe fallback.

**Traceability:** every decision stores source message IDs and a rule ID.

**Graceful degradation:** each solver has a fast approximate (greedy) path triggered when the wall-clock budget reaches 45 s. This guarantees a valid plan is always returned; a suboptimal plan is better than a failure.

**Independent solvers run concurrently** (using `asyncio` task groups or `ThreadPoolExecutor`) to stay within the 50 s budget.

## 6. Decision Rules

- **Allocation:** fill vehicle-accessible camps first; send only the remainder to cut-off camps.
- **Delivery:** fewest trips, then lowest cost. Default is one bulk delivery for 5 days, one camp per trip. Print this assumption.
- **Shortfall:** never cross pools. Cover essential food and medicine for all families day by day, cut-off camps first. Defer later days and log the gap.
- **Blockers:** if two rules cannot both hold, keep both, show a `BLOCKER`, and apply the safe fallback.
- **Traceability:** every decision stores source message IDs and a rule ID.

## 7. Expected Sample Results

These are for tests only and must never appear in application code.

| Item | Expected |
|---|---|
| Families / people | 112 / 560 |
| Camp allocation (families) | School 50, Hall 40, BHU 22 |
| Women and children | School 175, Hall 140, BHU 77 |
| Ration | 1,680 kg (750 / 600 / 330) |
| Food cost | Rs 436,800 at 260; Rs 470,400 at 280 |
| Food trips | 1 truck (School), 2 pickup (Hall, BHU), Rs 34,000 |
| Medicine van | 2 trips (School, Hall), Rs 20,000, assumes one trip per camp |
| Bedding | Rs 280,000 |
| Shelter + transport balance | Rs 116,000 |
| Medicine packs | Rs 196,000, assumes one per person |
| Shifts | 3 camps x 2 shifts x 4 = 24 slots, 24 volunteers, no spare |

**Known blocker:** BHU must take at least 110 people, is pickup-only, and vaccines/insulin need the powered cold box in the van. Fallback: cold-chain items stay at van-reachable camps and BHU patients are referred there.

**Unstated:** bedding and medicine weights, and how the doctor travels between camps. Show these as assumptions.

Practice updates:
- Rs 280 rate: accepted, `food` and `budget` recomputed.
- 10,000 kg in one truck: rejected on payload, plan unchanged.

## 8. Interface and Execution

```bash
python run.py pack.txt
```

- Runs the full plan, prints plan and trace, then stays open for updates (paste text or a file path).
- Starts the dashboard from the same process. Its update box accepts raw message text only and calls the same function.
- A new pack resets state. `python run.py` with no file resumes from `state.json` after a crash.
- After every run, auto-save `output/plan_and_trace.txt`.
- `.gitignore` covers `.env`, `state.json`, `output/` and caches, so `git status` stays clean during the test.

**Failure handling:** strict JSON output, request timeout, one retry, then keep the last valid plan and log the error.

**Dashboard:** one static page with six area cards, key numbers, source IDs, a rejected/stale/blocker panel, a numbered trace with token totals, and a **live update panel** fed by a WebSocket (`/ws`). The WebSocket streams solver progress and trace additions so judges see the system working in real time, not a frozen screen. Keep the `mind-to-machine` colour tokens (`#fafbf7`, `#121310`, `#e7ff56`).

**Dashboard extras:**
- **Provenance view:** click any allocation to see the source message IDs that produced it.
- **Rejection detail:** each rejected message shows the rule that triggered and the source constraint.

## 9. Stack and Layout

Python 3, FastAPI, vanilla HTML/CSS/JS. One hosted model behind an **adapter interface** (`LLMProvider`) so the model can be swapped by changing `.env` without code changes. Choose the initial model by testing structured output, Roman Urdu accuracy, speed, token use and reported usage.

```python
class LLMProvider(ABC):
    @abstractmethod
    def call(self, prompt: str, schema: dict) -> dict: ...
    @abstractmethod
    def usage(self) -> TokenUsage: ...

# .env:
# LLM_PROVIDER=openai   # or anthropic, google
# LLM_MODEL=gpt-4o
# LLM_API_KEY=...
```

```text
hack_sphere/
├── run.py                   # single entrypoint: pipeline, update loop, server
├── app/
│   ├── core/
│   │   ├── state.py         # event log, fact ledger, copy/commit/rollback
│   │   ├── constraints.py   # Constraint types, checker, priority levels
│   │   └── dependency_graph.py  # DEPENDENCIES map, get_affected_areas()
│   ├── llm/
│   │   ├── client.py        # LLMProvider ABC + concrete adapters
│   │   ├── reader.py        # reading prompt, schema, coverage check, migration
│   │   └── mapper.py        # unmapped constraint → generic constraint type
│   ├── solvers/
│   │   ├── base.py          # BaseSolver ABC
│   │   ├── shelter.py
│   │   ├── food.py
│   │   ├── transport.py
│   │   ├── medical.py
│   │   ├── budget.py
│   │   └── shifts.py
│   ├── validation/
│   │   ├── schema.py        # types, units, non-negative values
│   │   ├── authority.py     # authority levels, conflict resolution
│   │   ├── feasibility.py   # payload, roads, cold chain, hours, funds
│   │   └── conflict.py      # rule conflicts, staleness, effective_from
│   ├── tracer.py            # numbered calls, totals, export
│   └── server.py            # plan, update, export endpoints + WebSocket /ws
├── public/                  # index.html, style.css, app.js
├── tests/
│   ├── unit/
│   │   ├── test_reader.py       # schema, coverage check, fuzzy numbers
│   │   ├── test_validator.py    # authority, feasibility, staleness rules
│   │   └── test_solver.py       # individual solvers
│   ├── integration/
│   │   ├── test_pipeline.py     # full run with sample pack → match section 7
│   │   └── test_updates.py      # both practice updates
│   └── fixtures/
│       ├── pack.txt
│       ├── invalid_messages/    # boundary cases
│       └── expected_results/    # from section 7
├── .env.example
└── README.md                # run command, architecture, model choice
```

## 10. State Management: Event Log

State is managed as an **append-only event log** rather than a mutated snapshot. Each commit appends an event; rollbacks append a revert event. The current plan is a projection over the log.

```python
@dataclass
class Event:
    seq:        int
    timestamp:  datetime
    msg_id:     int | None
    type:       Literal["apply", "reject", "revert"]
    area:       str | None
    data:       dict
    rule_id:    str | None

# Commit:
events.append(Event(type="apply", msg_id=14, area="food", data={...}))

# Rollback (never mutates history):
events.append(Event(type="revert", msg_id=14, rule_id="vehicle.max_payload"))

# Current state:
state = project(events)
```

**Benefits:**
- Full audit trail required for relief-operation accountability.
- Natural support for `effective_from` ordering.
- `python run.py` with no args replays from `state.json` after a crash.

## 11. Unmapped Constraint Handling

```python
@dataclass
class UnmappedConstraint:
    area:     str
    text:     str
    attempts: int

# In mapper.py:
def try_map(uc: UnmappedConstraint, budget: CallBudget) -> Constraint | None:
    if budget.remaining == 0:
        log_unenforced(uc)   # shown in dashboard, never silently dropped
        return None
    result = llm_client.call(area_mapping_prompt(uc), CONSTRAINT_SCHEMA)
    return parse_constraint(result)
```

Unmapped constraints that exhaust the call cap are shown as `UNENFORCED` in the trace and in the dashboard's rejected/stale/blocker panel.

## 12. Build Order

Brief timings: code freeze **1:25 PM**, test run 1:30 PM. Targets: steps 1-2 by 12:10, steps 3-5 by 12:50, steps 6-7 by 1:05, step 8 by 1:15.

1. Repo, `.env`, `llm/client.py` with `LLMProvider` adapter and real usage capture. Push.
2. `core/dependency_graph.py`, reader schema, coverage check (with fuzzy number matching). Test on all 12 messages.
3. `core/state.py` (event log), `validation/` pipeline, `solvers/` (match section 7).
4. CLI update loop, trace export. Test both practice updates. Push.
5. `server.py` with REST endpoints and WebSocket `/ws`; wire solver progress notifications.
6. Self-written tests: new camp names, new constraint kind, inflated count, stale message, unknown sender, bad model JSON, budget exhaustion, timeout fallback.
7. Dashboard with provenance view and live updates.
8. README, clean `git status`, push, submit commit hash.

**If short on time:** cut dashboard extras (provenance, live stream) first. Never cut the trace, rollback, rejection reasons, or the event log.

## 13. Risk Register

| Risk | Mitigation |
|---|---|
| Model returns invalid JSON | Strict parsing + one retry with error message in prompt |
| Coverage check too strict | Fuzzy matching for numbers (commas, lakh notation, date formats) |
| Update violates invariant | Detailed rejection log citing source message and rule |
| Budget runs short | Priority-based allocation: essentials first, later days deferred |
| Dashboard doesn't load | Static HTML fallback; full plan available as JSON export |
| 50 s deadline exceeded | Graceful degradation: greedy solver at 45 s, return approximate plan |
| Model unavailable | LLMProvider adapter allows hot-swap via `.env` without code changes |

## 14. Security, Guardrails & Edge Cases

### **A. Input Validation & Sanitization**

#### **1. Message Text Input**
```python
# In reader.py preprocessing:
def sanitize_input(text: str) -> str:
    # Length limits
    if len(text) > 50_000:  # ~10k tokens
        raise ValueError("Message too long (max 50k chars)")
    
    # Reject suspicious patterns
    FORBIDDEN_PATTERNS = [
        r"<script",           # XSS attempts
        r"javascript:",
        r"DROP\s+TABLE",      # SQL injection (paranoid, we don't use SQL)
        r"rm\s+-rf",          # Command injection
        r"\x00",              # Null bytes
    ]
    for pattern in FORBIDDEN_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            raise ValueError(f"Suspicious content detected: {pattern}")
    
    # Normalize whitespace
    return " ".join(text.split())
```

**Reject messages that:**
- Exceed size limits (DoS protection)
- Contain executable code patterns
- Include control characters
- Have malformed Unicode

#### **2. LLM Output Validation**
```python
# In llm/client.py:
def validate_llm_response(response: dict) -> dict:
    # Check for prompt injection attempts in LLM output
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
            raise SecurityError("LLM output contains prompt injection attempt")
    
    # Ensure response doesn't exceed schema
    if len(json.dumps(response)) > 100_000:
        raise ValueError("LLM response too large")
    
    return response
```

**Reject LLM outputs that:**
- Attempt to inject instructions
- Exceed reasonable size (100KB JSON)
- Reference system internals
- Try to escape JSON schema

#### **3. Numeric Range Guards**
```python
# In validation/schema.py:
RANGE_LIMITS = {
    "family_count":     (1, 10_000),      # Realistic camp limits
    "people_per_family": (1, 20),          # Household size
    "ration_kg_day":    (0.1, 100),       # Per-person daily ration
    "fund_amount":      (0, 100_000_000), # Rs 10 crore max
    "vehicle_capacity": (100, 50_000),    # kg payload
    "volunteer_hours":  (1, 16),          # Work hours per shift
    "camp_capacity":    (10, 5_000),      # People per camp
}

def validate_range(key: str, value: float) -> None:
    if key not in RANGE_LIMITS:
        return  # Unknown key, let schema check handle it
    
    min_val, max_val = RANGE_LIMITS[key]
    if not (min_val <= value <= max_val):
        raise ValueError(
            f"{key}={value} outside realistic range [{min_val}, {max_val}]"
        )
```

**Prevents:**
- Integer overflow (family_count = 10^9)
- Division by zero (ration_rate = 0)
- Negative values breaking invariants
- Absurd values that break solvers

---

### **B. Rate Limiting & Resource Guards**

#### **1. API Call Budget**
```python
# In llm/client.py:
class CallBudget:
    max_calls:      int = 5
    max_duration:   int = 50  # seconds
    max_tokens_in:  int = 100_000
    max_tokens_out: int = 50_000
    
    def check_or_raise(self) -> None:
        if self.calls >= self.max_calls:
            raise BudgetExceeded("Max 5 calls per update")
        if self.elapsed >= self.max_duration:
            raise TimeoutError("50s deadline exceeded")
        if self.tokens_in >= self.max_tokens_in:
            raise BudgetExceeded("Input token budget exhausted")
```

**Prevents:**
- Runaway LLM loops
- Cost explosion
- Performance degradation

#### **2. File System Guards**
```python
# In run.py:
OUTPUT_DIR = Path("output/")
OUTPUT_DIR.mkdir(exist_ok=True)

def safe_write(filename: str, content: str) -> None:
    # Path traversal prevention
    path = (OUTPUT_DIR / filename).resolve()
    if not path.is_relative_to(OUTPUT_DIR.resolve()):
        raise SecurityError("Path traversal detected")
    
    # Size limit
    if len(content.encode()) > 10_000_000:  # 10 MB
        raise ValueError("Output too large")
    
    path.write_text(content, encoding="utf-8")
```

**Prevents:**
- Path traversal attacks (`../../etc/passwd`)
- Disk exhaustion
- Overwriting system files

#### **3. WebSocket Connection Limits**
```python
# In server.py:
class ConnectionManager:
    max_connections: int = 10
    max_message_size: int = 10_000
    rate_limit: int = 10  # messages per minute
    
    async def connect(self, websocket: WebSocket):
        if len(self.active_connections) >= self.max_connections:
            await websocket.close(code=1008, reason="Server at capacity")
            return
        
        await websocket.accept()
        self.active_connections.add(websocket)
```

**Prevents:**
- WebSocket flood attacks
- Memory exhaustion
- Connection pool exhaustion

---

### **C. Edge Cases**

#### **1. Empty/Minimal Inputs**
| Case | Handling |
|------|----------|
| Empty message pack | Return empty plan with warning: "No messages to process" |
| All messages irrelevant | Return empty plan with log: "No actionable messages" |
| Zero families | Reject: "Cannot create plan with zero beneficiaries" |
| No funds released | Accept, show BLOCKER: "No budget available, plan pending funds" |

#### **2. Contradictory Inputs**
| Case | Handling |
|------|----------|
| Camp capacity < families | Accept, show shortfall: "22 families unallocated" |
| Two officials disagree | Use recency: newer message wins |
| Road open + road closed | Use recency for same authority; else BLOCKER |
| Effective dates conflict | Sort by effective_from, then apply in order |

#### **3. Extreme Values**
| Case | Handling |
|------|----------|
| Family count = 1 | Valid edge case, test it |
| Ration = 0.01 kg/day | Valid but log warning: "Extremely low ration" |
| Vehicle payload = 100 kg | Valid (motorbike), test in fixtures |
| Fund = Rs 1 | Valid, results in unfunded plan with logged gap |
| Volunteer hours = 1 | Valid, test minimal shift coverage |

#### **4. Malformed Dates**
```python
# In validation/schema.py:
def parse_date(date_str: str) -> datetime:
    FORMATS = [
        "%d %b",           # "16 Nov"
        "%d %B",           # "16 November"
        "%d-%m-%Y",        # "16-11-2024"
        "%Y-%m-%d",        # "2024-11-16"
    ]
    
    for fmt in FORMATS:
        try:
            return datetime.strptime(date_str, fmt)
        except ValueError:
            continue
    
    raise ValueError(f"Unparseable date: {date_str}")
```

**Reject:**
- Dates in the distant past (> 1 year ago)
- Dates in the distant future (> 1 year ahead)
- Invalid formats not in the list

#### **5. Unicode & Encoding**
```python
# In reader.py:
def normalize_text(text: str) -> str:
    # Normalize Roman Urdu diacritics
    text = unicodedata.normalize("NFKC", text)
    
    # Remove zero-width characters
    text = re.sub(r"[\u200b-\u200f\u202a-\u202e\ufeff]", "", text)
    
    # Ensure valid UTF-8
    return text.encode("utf-8", errors="ignore").decode("utf-8")
```

#### **6. Circular Dependencies**
```python
# In core/dependency_graph.py:
def get_affected_areas(changed_facts: set[str]) -> list[str]:
    visited = set()
    stack = []
    
    def dfs(area: str):
        if area in stack:
            raise ValueError(f"Circular dependency detected: {' → '.join(stack + [area])}")
        if area in visited:
            return
        
        stack.append(area)
        visited.add(area)
        
        for dep in DEPENDENCIES.get(area, set()):
            if isinstance(dep, str) and dep in AREA_NAMES:
                dfs(dep)
        
        stack.pop()
    
    for fact in changed_facts:
        for area, deps in DEPENDENCIES.items():
            if fact in deps:
                dfs(area)
    
    return list(visited)
```

---

### **D. Race Conditions & Concurrency**

#### **1. WebSocket State Updates**
```python
# In server.py:
import asyncio

class StateManager:
    _lock = asyncio.Lock()
    
    async def update(self, msg: str):
        async with self._lock:
            # Only one update at a time
            new_plan = await pipeline.process(msg)
            await self._broadcast(new_plan)
```

**Prevents:**
- Concurrent updates corrupting state
- Race between solver writes
- Partial state reads during updates

#### **2. Event Log Integrity**
```python
# In core/state.py:
class EventLog:
    _file_lock = threading.Lock()
    
    def append(self, event: Event):
        with self._file_lock:
            # Atomic write
            temp_file = self.path.with_suffix(".tmp")
            with temp_file.open("a") as f:
                json.dump(event.to_dict(), f)
                f.write("\n")
            temp_file.replace(self.path)  # Atomic rename
```

---

### **E. Failure Modes & Recovery**

| Failure | Detection | Recovery |
|---------|-----------|----------|
| LLM timeout | 30s timeout on call | Retry once, then use last valid plan |
| Invalid JSON | JSON parse exception | Retry with error message in prompt |
| Schema violation | Pydantic ValidationError | Reject message, log details |
| Invariant broken | Post-solve check fails | Rollback to pre-update state |
| Disk full | OSError on write | Log error, keep plan in memory, alert user |
| Network down | ConnectionError | Retry with exponential backoff (3 attempts) |
| OOM (out of memory) | MemoryError | Log event ID, dump state to disk, exit gracefully |

#### **Crash Recovery**
```python
# In run.py:
def resume_from_crash():
    if not Path("state.json").exists():
        return fresh_state()
    
    try:
        with open("state.json") as f:
            events = [Event.from_dict(line) for line in f]
        
        print(f"Resuming from {len(events)} events...")
        return project(events)
    except Exception as e:
        # Corrupted state file
        backup = Path("state.json.backup")
        Path("state.json").rename(backup)
        print(f"State corrupted, moved to {backup}")
        return fresh_state()
```

---

### **F. Logging & Audit Trail**

```python
# In tracer.py:
class AuditLogger:
    def log_event(self, event: Event, details: dict):
        entry = {
            "timestamp": datetime.now().isoformat(),
            "event_seq": event.seq,
            "msg_id": event.msg_id,
            "user_ip": get_client_ip(),  # For dashboard updates
            "action": event.type,
            "area": event.area,
            "details": details,
        }
        
        # Append-only log
        with open("output/audit.jsonl", "a") as f:
            json.dump(entry, f)
            f.write("\n")
```

**Log entries for:**
- Every message processed (accepted/rejected)
- Every LLM call (prompt hash, tokens, duration)
- Every state change (event ID, affected areas)
- Every validation failure (rule, reason)
- Every user action (dashboard updates, exports)

---

### **G. Test Coverage for Edge Cases**

```python
# In tests/unit/test_edge_cases.py:

def test_empty_message_pack():
    result = pipeline.process("")
    assert result.plan == {}
    assert "No messages" in result.warnings

def test_all_messages_irrelevant():
    pack = "Weather is nice today\nDid you watch the match?"
    result = pipeline.process(pack)
    assert result.plan == {}
    assert "No actionable messages" in result.log

def test_zero_families():
    with pytest.raises(ValueError, match="zero beneficiaries"):
        pipeline.process("All families have been evacuated")

def test_contradictory_officials():
    pack = """
    Official A: Total families = 100
    Official B: Total families = 120
    """
    result = pipeline.process(pack)
    assert result.state.family_count == 120  # Newer wins

def test_circular_dependency_detection():
    # This should never happen with our graph, but test the guard
    with pytest.raises(ValueError, match="Circular dependency"):
        graph.check_cycles()

def test_integer_overflow():
    pack = "Total families: 999999999999"
    with pytest.raises(ValueError, match="outside realistic range"):
        pipeline.process(pack)

def test_unicode_normalization():
    pack = "Ration: 2.5 kg/din"  # Roman Urdu
    result = pipeline.process(pack)
    assert result.state.ration_rate == 2.5

def test_rate_limit_exhaustion():
    with pytest.raises(BudgetExceeded):
        for i in range(10):  # 5 call limit
            pipeline.update(f"Update {i}")

def test_concurrent_updates():
    # Ensure updates are serialized
    results = await asyncio.gather(
        pipeline.update("msg 1"),
        pipeline.update("msg 2"),
    )
    # Both succeed, applied in order
    assert results[0].success and results[1].success
```

---

### **H. Security Checklist**

Before deployment:

- [ ] `.env` file is in `.gitignore`
- [ ] API keys never logged or exposed in traces
- [ ] All user inputs sanitized (messages, file paths)
- [ ] LLM outputs validated before use
- [ ] Numeric ranges enforced
- [ ] File writes restricted to `output/`
- [ ] WebSocket connections rate-limited
- [ ] Error messages don't leak internals
- [ ] Audit log captures all state changes
- [ ] Tests cover all edge cases above

---

## 15. Demo Prep (all members)

- Why one reading call: lowest tokens, code handles planning.
- Why no router: the reader already returns `affected_areas`.
- Without coverage check: missed facts go unnoticed.
- Without rollback: one wrong message corrupts the plan.
- Without the tracer: token claims cannot be verified.
- Without the event log: no audit trail; `effective_from` ordering breaks.
- Without the dependency graph: either too many or too few areas recompute.
- Without graceful degradation: a 51-second message returns nothing instead of an approximate plan.
- Without input validation: prompt injection, DoS, or data corruption.
- Without range guards: integer overflow or absurd allocations.
- Without audit logs: no accountability in a relief operation context.
