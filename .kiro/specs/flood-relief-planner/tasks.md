# Implementation Plan: Flood Relief Planning System

## Overview

Incremental build following plan.md §12 build order, split between two coding agents (**Ismail** and **Adeel**) with zero file-ownership overlap:

| Agent | Scope | Tasks |
|---|---|---|
| **Ismail** | Core + LLM + Validation + Pipeline + Server (backend infrastructure) | Tasks 1–9, 17–19 |
| **Adeel** | Solvers + Tests + Dashboard + Polish (domain logic + output) | Tasks 10–16, 20–23 |

### Time Targets

| Group | Owner | Target | Steps |
|---|---|---|---|
| Setup + Core Infrastructure | Ismail | 12:10 PM | plan.md §12 steps 1–2 |
| LLM + Validation + Pipeline + Server | Ismail | 12:50 PM | plan.md §12 steps 3–5 |
| Solvers (Domain Logic) | Adeel | 12:50 PM | plan.md §12 steps 3–5 |
| Tests + Dashboard | Adeel | 1:05 PM | plan.md §12 steps 6–7 |
| README + Final Check | Adeel (joint verify) | 1:15 PM | plan.md §12 step 8 |
| Buffer / Code Freeze | Both | 1:25 PM | — |

### Shared Interface Contracts (Sync Points)
- **Task 1.1** (Ismail) creates the directory tree and `__init__.py` stubs first so Adeel can start Task 10–16 immediately.
- **`app/validation/schema.py`** (Ismail) defines `State`, `AreaResult`, `PlanOutput`, `Camp`, `Fund`, `Vehicle`, `Road`, `Constraint` — Adeel's solvers import these types.
- **`app/solvers/base.py`** (Adeel) exposes `BaseSolver` and `run_solvers_concurrently` — Ismail's Task 17 (`run.py`) calls this.
- **`app/server.py` ↔ `public/`**: Ismail exposes `GET /`, `POST /update` (accepting `message` + `role`), `GET /roles`, `POST /roles`, `GET /export`, and `WebSocket /ws`; Adeel's `public/app.js` consumes them with the Role Selector + Add New Role UI.

The design document uses Python throughout. All implementation, type hints, and test code must be Python 3.11+.

---

## Tasks

---

### Group A — Setup & Core Infrastructure — **[Owner: Ismail]** _(target: 12:10 PM)_

---

- [ ] 1. Scaffold repository layout and environment wiring
  - [ ] 1.1 Create the full directory tree from design.md §Module Structure
    - Create `hack_sphere/app/core/`, `hack_sphere/app/llm/`, `hack_sphere/app/solvers/`, `hack_sphere/app/validation/`, `hack_sphere/public/`, `hack_sphere/tests/unit/`, `hack_sphere/tests/integration/`, `hack_sphere/tests/fixtures/invalid_messages/`, `hack_sphere/tests/fixtures/expected_results/`, `hack_sphere/output/` (gitignored)
    - Create all `__init__.py` stubs so every package imports cleanly
    - _Requirements: 22.4, 26.1_

  - [ ] 1.2 Write `.env.example` and `.gitignore`
    - `.env.example` must contain `LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY` with placeholder values
    - `.gitignore` must cover `.env`, `state.json`, `output/`, `__pycache__/`, `*.pyc`, `.hypothesis/`
    - _Requirements: 26.2, 26.3_

  - [ ] 1.3 Write `requirements.txt` (or `pyproject.toml`)
    - Pin: `fastapi`, `uvicorn[standard]`, `pydantic>=2`, `openai`, `anthropic`, `google-generativeai`, `hypothesis`, `pytest`, `pytest-asyncio`, `python-dotenv`
    - _Requirements: 9.1 (stack choice)_

  - [ ] 1.4 Implement `app/core/constraints.py`
    - Define `Constraint` dataclass with fields `type`, `subject`, `value`, `scope`, `source_msg_id`
    - Define `AUTHORITY_LEVELS` dict exactly as in design.md
    - Define `AREA_NAMES` frozenset
    - Define `ConstraintChecker` class with `check_limit`, `check_forbid`, `check_all` methods
    - _Requirements: 4.1–4.7, 3.8_

  - [ ]* 1.5 Write unit tests for `ConstraintChecker`
    - Test each constraint type against the authority table
    - _Requirements: 4.1–4.7_

---

- [ ] 2. Implement event log and state management (`app/core/state.py`)
  - [ ] 2.1 Implement `Event` dataclass with `to_dict` / `from_dict`
    - Fields: `seq`, `timestamp`, `msg_id`, `type` (`apply | reject | revert`), `area`, `data`, `rule_id`
    - `to_dict` must serialise `datetime` as ISO-8601 string
    - _Requirements: 7.1, 7.2, 7.3, 7.4_

  - [ ] 2.2 Implement `EventLog` class
    - `append(event)`: acquire file lock → write to `.tmp` → `fsync` → atomic rename
    - `replay() -> list[Event]`: read all JSONL lines from disk
    - Use `threading.Lock` for file lock
    - _Requirements: 7.5, 7.9, 7.10, 19.2, 19.3_

  - [ ] 2.3 Implement `State` dataclass and `project(events) -> State`
    - `State` fields: `family_count`, `people_per_family`, `camps` (dict), `funds` (dict), `vehicles` (dict), `roads` (dict), `volunteers`, `ration_rate`, `provenance`, `food_cost`
    - `project` replays in `seq` order; only `apply` events mutate state
    - `State.copy()` returns `copy.deepcopy(self)`
    - _Requirements: 7.6, 7.7, 11.1_

  - [ ] 2.4 Implement `resume_from_crash()` in `state.py`
    - If `state.json` missing → return fresh `State()`
    - If corrupted → rename to `state.json.backup`, return fresh `State()`; log the error
    - _Requirements: 7.7, 7.8, 20.9_

  - [ ]* 2.5 Write property test for `EventLog` monotonicity (Property 12)
    - **Property 12: Event Log Monotonicity**
    - **Validates: Requirements 7.1, 7.2, 7.3, 7.5**
    - Use `hypothesis` to generate sequences of apply/reject/revert operations; assert seq numbers are strictly increasing and no prior entry changes

  - [ ]* 2.6 Write property test for `project` determinism (Property 13)
    - **Property 13: State Projection Determinism**
    - **Validates: Requirements 7.6**
    - For any event log, calling `project` twice returns structurally equal states; revert/reject events produce no fact changes

---

- [ ] 3. Implement dependency graph (`app/core/dependency_graph.py`)
  - [ ] 3.1 Write `DEPENDENCIES` dict and `get_affected_areas(changed_facts)` with DFS + cycle detection
    - Exact dict from design.md §dependency_graph.py
    - DFS raises `ValueError` with cycle path on cycle detection
    - Return `sorted(visited)` for determinism
    - _Requirements: 6.1–6.10, 5.1, 5.5_

  - [ ] 3.2 Write `check_cycles()` startup guard called once from `run.py`
    - _Requirements: 6.9_

  - [ ]* 3.3 Write property test for dependency graph correctness (Property 10)
    - **Property 10: Dependency Graph Correctness**
    - **Validates: Requirements 5.1, 5.5, 6.10**
    - For any subset of `ALL_FACT_KEYS`, `get_affected_areas` returns exactly the areas with at least one matching dependency and no extra areas

---

### Group B — LLM Integration — **[Owner: Ismail]** _(target: 12:10 PM, same wave as Group A)_

---

- [ ] 4. Implement LLM provider abstraction (`app/llm/client.py`)
  - [ ] 4.1 Implement `LLMProvider` ABC with `call(prompt, schema, timeout) -> dict` and `usage() -> TokenUsage`
    - `TokenUsage` dataclass: `input`, `output`, `total`
    - _Requirements: 21.1, 21.5, 21.6_

  - [ ] 4.2 Implement `CallBudget` dataclass with `check_or_raise()`
    - Hard limits: `max_calls=5`, `max_duration=50.0`, `max_tokens_in=100_000`, `max_tokens_out=50_000`
    - Raise `BudgetExceeded` or `TimeoutError` as appropriate
    - _Requirements: 5.3, 5.11_

  - [ ] 4.3 Implement `OpenAIProvider`, `AnthropicProvider`, `GoogleProvider` concrete adapters
    - Each records actual usage or `None` when API does not report
    - Wrap `Timeout` → `TimeoutError`; wrap `json.JSONDecodeError` → `ValueError`
    - _Requirements: 21.1, 21.2, 21.3, 21.4, 14.3, 14.4_

  - [ ] 4.4 Implement `create_provider(provider_name, model, api_key) -> LLMProvider` factory
    - Reads from `.env` via `python-dotenv`
    - Raise `ConfigurationError` with specific missing variable name when env vars absent
    - _Requirements: 21.2, 21.3, 21.7, 26.1, 26.4_

  - [ ] 4.5 Implement `call_with_retry(provider, prompt, schema, budget, max_retries=1) -> dict`
    - On failure append `[Previous attempt failed: {e}.]` to prompt and retry once
    - Track all call attempts in budget
    - _Requirements: 20.1, 20.2, 20.3_

  - [ ] 4.6 Implement `validate_llm_response(response: dict) -> None`
    - Injection phrase scan (case-insensitive); raise `SecurityError` on match
    - Size guard > 100 KB; raise `ValueError`
    - _Requirements: 15.9, 15.10, 15.11_

  - [ ]* 4.7 Write property test for LLM output injection rejection (Property 27)
    - **Property 27: LLM Output Injection Rejection**
    - **Validates: Requirements 15.9**
    - For any JSON string containing at least one injection indicator, `validate_llm_response` raises `SecurityError`

---

### Group C — Reader & Coverage Check — **[Owner: Ismail]** _(target: 12:10 PM)_

---

- [ ] 5. Implement message reader and coverage check (`app/llm/reader.py`)
  - [ ] 5.1 Define `READER_SCHEMA`, `FACT_KEYS`, and `READING_PROMPT` template
    - Schema must match design.md §READER_SCHEMA exactly (all enums, required fields)
    - Prompt examples must use invented values — never reference sample pack content
    - Add `migration_layer(raw: dict) -> dict` to handle `schema_version` != `"1.0"`
    - _Requirements: 1.1, 1.2, 1.5–1.11, 25.1, 25.2_

  - [ ] 5.2 Implement `extract_numbers(text) -> list[str]` and `normalize_number(s) -> float`
    - Patterns: comma-separated integers, decimals, plain integers, `Rs X`, lakh notation
    - `normalize_number` handles `"10,000"` → 10000.0 and `"Rs 2.5 lakh"` → 250000.0
    - _Requirements: 1.4_

  - [ ] 5.3 Implement `coverage_check(message_pack, reader_output) -> tuple[bool, list[str]]`
    - Fuzzy-match every number token from input against output; return missing list
    - _Requirements: 1.4, 2.3_

  - [ ] 5.4 Implement `sanitize_input(text) -> str` in `app/validation/schema.py`
    - Length guard (50 k), forbidden pattern scan (5 patterns from design.md §sanitize_input), NFKC normalisation, zero-width char removal, whitespace collapse
    - Raise `SecurityError` on pattern match, `ValueError` on length
    - _Requirements: 1.3, 1.13, 1.14, 15.1–15.6_

  - [ ]* 5.5 Write property test for fuzzy number coverage (Property 2)
    - **Property 2: Fuzzy Number Coverage**
    - **Validates: Requirements 1.4**
    - For any message string with number tokens and a reader output produced from it, `coverage_check` identifies every normalised number

  - [ ]* 5.6 Write property test for input sanitization rejection (Property 4)
    - **Property 4: Input Sanitization Rejection**
    - **Validates: Requirements 1.14, 15.2–15.5**
    - For any string containing at least one forbidden pattern, `sanitize_input` raises `SecurityError`

  - [ ]* 5.7 Write property test for Unicode zero-width removal (Property 1)
    - **Property 1: Unicode Zero-Width Character Removal**
    - **Validates: Requirements 1.3**
    - For any string with zero-width chars, output of `sanitize_input` contains none of U+200B–U+200F, U+202A–U+202E, U+FEFF

  - [ ]* 5.8 Write property test for date parsing completeness (Property 3)
    - **Property 3: Date Parsing Completeness**
    - **Validates: Requirements 1.12**
    - For any date string in a supported format, `parse_date` returns a `datetime` without raising `ValueError`

---

### Group D — Validation Pipeline — **[Owner: Ismail]** _(target: 12:50 PM)_

---

- [ ] 6. Implement schema and range validation (`app/validation/schema.py`)
  - [ ] 6.1 Define Pydantic `Fact`, `Message`, `ReaderOutput` models with validators
    - `Fact.key` must be in `FACT_KEYS`; `Fact.value` checked against `RANGE_LIMITS`
    - `Message.sender_category` defaults to `"unknown"` if unrecognised
    - `ReaderOutput.schema_version` enforces `"1.0"`
    - _Requirements: 3.1, 3.2, 15.7, 15.8_

  - [ ] 6.2 Implement `Camp`, `Fund`, `Vehicle`, `Road`, `AreaResult`, `PlanOutput` dataclasses
    - All fields from design.md §Data Models
    - `PlanOutput.to_text()` must format plan + trace in the layout from design.md
    - _Requirements: 2.1, 2.7, 14.2_

  - [ ]* 6.3 Write property test for schema validation rejects invalid data (Property 5)
    - **Property 5: Schema Validation Rejects Invalid Data**
    - **Validates: Requirements 3.2, 15.7, 15.8**
    - For any `Message` object with at least one schema violation, Pydantic raises `ValidationError`

---

- [ ] 7. Implement authority and conflict resolution (`app/validation/authority.py`)
  - [ ] 7.1 Implement `check_authority(message) -> tuple[bool, str | None]`
    - `media` → always reject; `unknown` with fund/policy constraint → reject; `unknown` operational → accept + warn
    - _Requirements: 3.4, 3.5, 3.6, 4.1–4.7_

  - [ ] 7.2 Implement `resolve_conflict(fact_a, msg_a, fact_b, msg_b) -> Fact`
    - Higher authority wins; on tie, more-recent date wins; log each resolution
    - _Requirements: 3.8, 3.9, 4.8, 4.9, 4.10_

  - [ ]* 7.3 Write property test for authority-based conflict resolution (Property 6)
    - **Property 6: Authority-Based Conflict Resolution**
    - **Validates: Requirements 3.8, 4.8**
    - For any two conflicting messages with different authority levels, resolver returns the higher-authority fact

  - [ ]* 7.4 Write property test for recency-based conflict resolution (Property 7)
    - **Property 7: Recency-Based Conflict Resolution**
    - **Validates: Requirements 3.9, 4.9**
    - For any two conflicting messages with equal authority, resolver returns the more-recent fact

---

- [ ] 8. Implement staleness and supersession (`app/validation/conflict.py`)
  - [ ] 8.1 Implement `parse_date(date_str) -> datetime` supporting all 4 formats
    - _Requirements: 1.12_

  - [ ] 8.2 Implement `check_staleness(new_fact, new_msg, existing_fact, existing_msg) -> tuple[bool, str | None]`
    - Compare `effective_from` if present, otherwise message date
    - _Requirements: 3.10, 3.11_

  - [ ] 8.3 Implement `handle_supersession(messages) -> list[Message]`
    - _Requirements: 1.11_

  - [ ]* 8.4 Write property test for staleness rejection (Property 8)
    - **Property 8: Staleness Rejection**
    - **Validates: Requirements 3.10**
    - For any incoming fact whose effective date is strictly older than state's effective date for the same key+subject, `check_staleness` returns `(True, reason)`

---

- [ ] 9. Implement feasibility checker (`app/validation/feasibility.py`)
  - [ ] 9.1 Implement `check_feasibility(state, constraints) -> tuple[bool, str | None]`
    - Checks: vehicle payload, closed roads, cold chain, fund pool balance, volunteer hours
    - Format rejection messages exactly as: `REJECTED msg #N | rule: X (value, from msg #M) | requested: Y | plan unchanged`
    - _Requirements: 3.7, 10.2, 10.3, 10.4, 11.2, 12.2, 13.2_

  - [ ] 9.2 Implement `find_constraint(constraints, ctype, subject) -> Constraint | None`
    - _Requirements: 3.7_

  - [ ]* 9.3 Write property test for rejection log completeness (Property 9)
    - **Property 9: Rejection Log Completeness**
    - **Validates: Requirements 3.12**
    - For any rejected message at any stage, the rejection log entry contains non-null `rule_id`, `msg_id`, and `reason`

---

### Group E — Solvers — **[Owner: Adeel]** _(target: 12:50 PM)_

---

- [ ] 10. Implement `BaseSolver` ABC and solver runner (`app/solvers/base.py`)
  - [ ] 10.1 Write `BaseSolver` ABC with `area`, `solve`, `fast_solve`, `invariants`, `check_invariants`
    - `check_invariants` returns `(True, None)` or `(False, message)` from first failing invariant
    - _Requirements: 5.7, 5.12, 24.1–24.5_

  - [ ] 10.2 Implement `solve_with_timeout(solver, state, constraints, deadline) -> AreaResult`
    - Launch `solver.solve` as `asyncio` task; on `TimeoutError` at 45 s cancel and call `solver.fast_solve`
    - Set `result.is_approximate = True` on greedy fallback; log warning
    - _Requirements: 5.12, 24.1, 24.2, 24.3, 24.4, 24.5_

  - [ ] 10.3 Implement `run_solvers_concurrently(affected_areas, state, constraints, deadline) -> dict`
    - Use `asyncio.gather`; propagate exceptions
    - _Requirements: 5.1, 19.1_

---

- [ ] 11. Implement Shelter Solver (`app/solvers/shelter.py`)
  - [ ] 11.1 Write `ShelterSolver.solve`: allocate families to camps, accessible-first; compute women-and-children section; compute bedding kits; log shortfall
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7_

  - [ ] 11.2 Write `ShelterSolver.fast_solve` greedy: fill camps in order of capacity descending
    - _Requirements: 24.4_

  - [ ] 11.3 Write `ShelterSolver.invariants`: capacity invariant and accessible-first invariant
    - _Requirements: 8.3_

  - [ ]* 11.4 Write property test for shelter capacity invariant (Property 14)
    - **Property 14: Shelter Capacity Invariant**
    - **Validates: Requirements 8.3**
    - For any `family_count` and camp set, `allocated <= capacity` per camp and `total_allocated <= family_count`

  - [ ]* 11.5 Write property test for shelter prioritises accessible camps (Property 15)
    - **Property 15: Shelter Prioritizes Accessible Camps**
    - **Validates: Requirements 8.2**
    - For any mixed-accessibility camp set, accessible camps reach capacity before cut-off camps receive any allocation

---

- [ ] 12. Implement Food Solver (`app/solvers/food.py`)
  - [ ] 12.1 Write `FoodSolver.solve`: compute 5-day ration total; apply effective rate; enforce food pool balance; log deferred days on shortfall
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7_

  - [ ] 12.2 Write `FoodSolver.fast_solve` greedy: compute at effective rate, cap at released balance
    - _Requirements: 24.4_

  - [ ] 12.3 Write `FoodSolver.invariants`: cost formula invariant and pool isolation invariant
    - _Requirements: 9.1, 9.3, 9.6_

  - [ ]* 12.4 Write property test for food cost formula invariant (Property 17)
    - **Property 17: Food Cost Formula Invariant**
    - **Validates: Requirements 9.1, 9.3**
    - For any `F`, `R`, `C`, food_cost = F × R × 5 × C, and food_cost ≤ released food pool balance

---

- [ ] 13. Implement Transport Solver (`app/solvers/transport.py`)
  - [ ] 13.1 Write `TransportSolver.solve`: allocate vehicles; enforce payload, closed roads, cold-chain; minimise trips then cost; default single bulk delivery; log assumption
    - _Requirements: 10.1–10.10_

  - [ ] 13.2 Write `TransportSolver.fast_solve` greedy: assign vehicles greedily, skip closed roads
    - _Requirements: 24.4_

  - [ ] 13.3 Write `TransportSolver.invariants`: payload invariant, road closure invariant, cold chain invariant
    - _Requirements: 10.2, 10.3, 10.4_

  - [ ]* 13.4 Write property test for vehicle payload invariant (Property 19)
    - **Property 19: Vehicle Payload Invariant**
    - **Validates: Requirements 10.2**
    - For any transport solver output, load per trip ≤ vehicle payload_capacity

  - [ ]* 13.5 Write property test for road closure invariant (Property 20)
    - **Property 20: Road Closure Invariant**
    - **Validates: Requirements 10.3**
    - No trip is assigned to a road marked closed in current state

  - [ ]* 13.6 Write property test for cold chain invariant (Property 21)
    - **Property 21: Cold Chain Invariant**
    - **Validates: Requirements 10.4, 11.2**
    - Any vehicle carrying cold_chain medicines has `has_cold_box=True` and `has_generator=True`

---

- [ ] 14. Implement Medical Solver (`app/solvers/medical.py`)
  - [ ] 14.1 Write `MedicalSolver.solve`: compute medicine packs (1 per person); schedule doctor rota; enforce cold chain, hours, medical pool; log BHU referral blocker when cold-box van cannot reach
    - _Requirements: 11.1–11.8_

  - [ ] 14.2 Write `MedicalSolver.fast_solve` greedy: compute medicine requirements, skip cold-chain items for inaccessible camps
    - _Requirements: 24.4_

  - [ ] 14.3 Write `MedicalSolver.invariants`: cold chain invariant and doctor hours invariant
    - _Requirements: 11.2, 11.4_

  - [ ]* 14.4 Write property test for doctor hours invariant (Property 22)
    - **Property 22: Doctor Hours Invariant**
    - **Validates: Requirements 11.4, 13.2**
    - Total hours for any single doctor ≤ maximum daily hours constraint (default 16)

---

- [ ] 15. Implement Budget Solver (`app/solvers/budget.py`)
  - [ ] 15.1 Write `BudgetSolver.solve`: track balance per pool; enforce no cross-pool movement; apply release dates; compute spend per area per pool; log exhausted pools
    - _Requirements: 12.1–12.7_

  - [ ] 15.2 Write `BudgetSolver.fast_solve` greedy: compute balances in pool order
    - _Requirements: 24.4_

  - [ ] 15.3 Write `BudgetSolver.invariants`: pool balance correctness and isolation invariants
    - _Requirements: 12.2, 12.4, 12.5_

  - [ ]* 15.4 Write property test for fund pool isolation (Property 18)
    - **Property 18: Fund Pool Isolation**
    - **Validates: Requirements 9.6, 12.2**
    - Total spend per pool ≤ released balance; no pool's funds appear in another pool's column

  - [ ]* 15.5 Write property test for budget pool balance correctness (Property 23)
    - **Property 23: Budget Pool Balance Correctness**
    - **Validates: Requirements 12.4, 12.5**
    - balance = released_amount − sum(area costs for that pool); no balance is negative

---

- [ ] 16. Implement Shifts Solver (`app/solvers/shifts.py`)
  - [ ] 16.1 Write `ShiftsSolver.solve`: create 2 shifts per day per camp; enforce max hours and min volunteers per slot; log shortage
    - _Requirements: 13.1–13.5_

  - [ ] 16.2 Write `ShiftsSolver.fast_solve` greedy: fill slots in order until volunteers exhausted
    - _Requirements: 24.4_

  - [ ] 16.3 Write `ShiftsSolver.invariants`: shift coverage invariant
    - _Requirements: 13.1, 13.3_

  - [ ]* 16.4 Write property test for shift coverage invariant (Property 24)
    - **Property 24: Shift Coverage Invariant**
    - **Validates: Requirements 13.1, 13.3**
    - For C camps, rota has exactly 2×C slots per day; each slot has ≥ minimum volunteer count

---

### Group F — Pipeline Assembly & CLI — **[Owner: Ismail]** _(target: 12:50 PM)_

---

- [ ] 17. Assemble the full pipeline and CLI (`run.py`)
  - [ ] 17.1 Implement 8-stage validation pipeline function `validate_and_commit(message, state, budget) -> PlanOutput`
    - Runs stages in exact order from requirements §3.1 on a `state.copy()`
    - On invariant failure: append "revert" event, discard copy, return current state
    - On success: append "apply" event, replace current state
    - _Requirements: 3.1–3.13, 5.7, 7.2, 7.3, 7.4_

  - [ ] 17.2 Implement full-run pipeline `run_full(pack_path) -> PlanOutput`
    - Sanitise → 1 batched reading call → coverage check (retry +1 if fails) → validate → solve all 6 areas concurrently → commit → export
    - _Requirements: 2.1, 2.2, 2.3, 2.8_

  - [ ] 17.3 Implement update pipeline `run_update(message_text, state, budget) -> PlanOutput`
    - 1 reading call → map unmapped constraints (≤4 more calls) → dependency graph → solve affected areas → commit
    - _Requirements: 5.1–5.11_

  - [ ] 17.4 Write `main()` in `run.py`
    - Parse `sys.argv`: with file → `run_full`; without → `resume_from_crash` then enter update loop
    - Update loop: prompt user, accept text or file path, call `run_update`, print plan + trace, auto-save
    - _Requirements: 16.1–16.9_

  - [ ]* 17.5 Write property test for rollback preserves previous valid state (Property 11)
    - **Property 11: Rollback Preserves Previous Valid State**
    - **Validates: Requirements 5.7**
    - For any update that causes an invariant violation, state after rollback is byte-for-byte equal to state before the update

---

- [ ] 18. Implement tracer (`app/tracer.py`) and unmapped mapper (`app/llm/mapper.py`)
  - [ ] 18.1 Implement `Tracer` class with `record_call(seq, model, area, usage)` and `export() -> list[dict]`
    - Trace entry fields: `seq`, `model`, `area`, `input`, `output`, `tokens_in`, `tokens_out`, `tokens_total`
    - When API does not report usage: log `"not reported"` for all token fields, never estimate
    - Compute run-level totals across all entries (skip "not reported" entries in sum)
    - _Requirements: 14.1–14.7_

  - [ ] 18.2 Implement `AuditLogger.log_event(event, details)` appending JSONL to `output/audit.jsonl`
    - Never log API keys; include timestamp, event_seq, msg_id, action, area, details
    - _Requirements: 23.1–23.9_

  - [ ] 18.3 Implement `try_map(uc, provider, budget) -> Constraint | None` in `mapper.py`
    - `MAPPING_PROMPT` as in design.md; call `call_with_retry` with `max_retries=0`; on budget exhaustion call `log_unenforced(uc)`
    - _Requirements: 5.6, 11.1 (unmapped handling)_

  - [ ]* 18.4 Write property test for trace entry completeness (Property 25)
    - **Property 25: Trace Entry Completeness**
    - **Validates: Requirements 14.1, 14.2**
    - For any LLM call recorded in tracer, entry has non-null seq (≥1), model (string), area (string), and each token field is an integer ≥ 0 or the string "not reported"

  - [ ]* 18.5 Write property test for trace token totals (Property 26)
    - **Property 26: Trace Token Totals**
    - **Validates: Requirements 14.5**
    - For N entries with numeric token counts, run-level total_tokens = sum of all tokens_total entries

---

### Group G — Server & WebSocket — **[Owner: Ismail]** _(target: 12:50 PM)_

---

- [ ] 19. Implement FastAPI server and WebSocket manager (`app/server.py`)
  - [ ] 19.1 Implement `ConnectionManager` with `max_connections=10`, `rate_limit=10 msg/min`, `max_message_size=10_000`
    - Reject at capacity with code 1008 "Server at capacity"
    - Close on rate-limit breach
    - _Requirements: 18.1–18.5_

  - [ ] 19.2 Implement REST endpoints: `GET /`, `POST /update`, `GET /roles`, `POST /roles`, `GET /export`
    - `POST /update` accepts `{message, role}` and acquires `asyncio.Lock` before calling `run_update`
    - `GET /roles` & `POST /roles` manage the dynamic Role Registry (existing + newly added roles)
    - Serialise concurrent requests; process in arrival order
    - _Requirements: 19.1, 19.4_

  - [ ] 19.3 Implement `WebSocket /ws` endpoint streaming solver progress
    - After each solver completes, broadcast `{area, status, partial_result}` JSON
    - _Requirements: 5.10, 17.6, 17.7, 17.8_

  - [ ] 19.4 Wire `run.py` to start `uvicorn` server in a background thread when launched
    - _Requirements: 16.1, 17.1_

---

### Group H — Tests (Steps 6–7) — **[Owner: Adeel]** _(target: 1:05 PM)_

---

- [ ] 20. Write integration tests matching plan.md §7 expected results
  - [ ] 20.1 Write `tests/integration/test_pipeline.py`
    - Full run with `tests/fixtures/pack.txt` → assert results match plan.md §7 exactly:
      - 112 families / 560 people
      - Camp allocation: School 50, Hall 40, BHU 22
      - Women and children: School 175, Hall 140, BHU 77
      - Ration: 1,680 kg (750 / 600 / 330)
      - Food cost: Rs 436,800 at 260; Rs 470,400 at 280
      - Food trips: 1 truck School, 2 pickup Hall + BHU, Rs 34,000
      - Medicine van: 2 trips (School, Hall), Rs 20,000
      - Bedding: Rs 280,000; shelter + transport balance Rs 116,000
      - Medicine packs: Rs 196,000
      - Shifts: 24 slots, 24 volunteers, no spare
    - Assert plan completes in < 2 minutes
    - Assert exactly 1 LLM reading call for initial run (use mock provider)
    - _Requirements: 2.1–2.3, 2.8_

  - [ ] 20.2 Write `tests/integration/test_updates.py`
    - Update 1: Rs 280 rate → accepted; food and budget recomputed; plan updated
    - Update 2: 10,000 kg in one truck → rejected on payload; plan unchanged; rejection logged
    - Assert ≤ 5 LLM calls per update (use mock provider)
    - Assert update completes in < 1 minute
    - _Requirements: 5.1–5.11_

---

- [ ] 21. Write unit edge-case tests
  - [ ] 21.1 Write `tests/unit/test_reader.py`
    - Schema validation round-trip; coverage check with comma numbers and lakh notation; fuzzy matching edge cases
    - _Requirements: 1.4, 25.4_

  - [ ] 21.2 Write `tests/unit/test_validator.py`
    - Media message rejection; unknown sender fund rejection; `effective_from` date handling; cold-box fallback; budget exhaustion with UNENFORCED markers
    - _Requirements: 3.4, 3.5, 3.6, 3.11, 5.6_

  - [ ] 21.3 Write `tests/unit/test_solver.py`
    - Individual solver invariants; shortfall logging; BHU cold-chain BLOCKER
    - _Requirements: 8.3, 10.2, 10.4, 11.2_

  - [ ] 21.4 Write `tests/unit/test_edge_cases.py`
    - New camp names and new constraint kinds; inflated count; stale message; unknown sender; bad model JSON; budget exhaustion; timeout fallback; integer overflow rejection; Roman Urdu number normalisation; circular dependency detection; concurrent update ordering
    - From plan.md §12 step 6 list exactly
    - _Requirements: 15.7, 15.8, 6.9, 19.1, 19.4_

  - [ ]* 21.5 Write property test for allocation provenance completeness (Property 16)
    - **Property 16: Allocation Provenance Completeness**
    - **Validates: Requirements 2.7, 8.7, 9.7, 10.10, 11.8, 12.7, 13.5**
    - For any area solver result, every allocation in `AreaResult.provenance` contains ≥ 1 source message ID

  - [ ]* 21.6 Write property test for reader output round-trip (Property 28)
    - **Property 28: Reader Output Round-Trip**
    - **Validates: Requirements 25.4**
    - `parse(print(reader_output))` produces a structurally equivalent object (same message IDs, facts, constraints, sender categories)

---

### Group I — Dashboard — **[Owner: Adeel]** _(target: 1:05 PM)_

---

- [ ] 22. Build web dashboard (`public/index.html`, `public/style.css`, `public/app.js`)
  - [ ] 22.1 Write `public/index.html`
    - Six area cards (shelter, food, transport, medical, budget, shifts) each showing key numbers and source IDs
    - Trace panel: numbered LLM calls with token totals
    - Rejection/stale/blocker panel
    - Live update panel (textarea + Role Selector `<select>` + "+ Add New Role" inline form + submit button)
    - _Requirements: 17.1–17.6, 17.9, 17.10_

  - [ ] 22.2 Write `public/style.css`
    - Apply mind-to-machine colour tokens exactly: `background: #fafbf7`, `text: #121310`, `accent: #e7ff56`
    - _Requirements: 17.10_

  - [ ] 22.3 Write `public/app.js`
    - Open `WebSocket /ws`; on message update the matching area card or trace entry in-place
    - Submit button: `POST /update` with `{message, role}` (including newly added roles via `POST /roles`); show spinner during processing
    - Provenance view: click any allocation → fetch and display source message IDs inline
    - _Requirements: 17.7, 17.8, 17.9_

---

### Group J — README & Final Polish — **[Owner: Adeel]** _(target: 1:15 PM)_

---

- [ ] 23. Write `README.md` and do final cleanup (plan.md §12 step 8)
  - [ ] 23.1 Write `README.md` covering:
    - Single run command (`python run.py pack.txt`)
    - Architecture summary (pipeline, event sourcing, provider swap)
    - Model selection rationale (structured output, Roman Urdu accuracy, speed, token use)
    - `.env` setup instructions
    - _Requirements: 16.1_

  - [ ] 23.2 Verify `git status` is clean
    - Confirm `.env`, `state.json`, `output/`, caches are all gitignored
    - Confirm no test fixture values referenced in application code
    - _Requirements: 26.2, 27.1–27.3_

  - [ ] 23.3 Final checkpoint — run full test suite
    - Ensure all tests pass, ask the user if questions arise.

---

## Notes

- Tasks marked `*` are optional and can be skipped for a faster MVP
- Property test tasks each include the property number and the requirement clause it validates for direct traceability
- Each checkpoint task (`23.3`) gates the next phase
- The design has no pseudocode — the implementation language is Python throughout
- Integration tests must use a mock `LLMProvider` to avoid real API costs during CI; a `.env` with real keys is required only for live smoke tests
- Solver `fast_solve` methods must complete in < 1 s (they block the event loop briefly before the timeout fires)
- Pool names (`food`, `transport`, `medical`, `shelter`) come from the messages; `budget` and `shifts` are meta-areas

---

## Task Dependency Graph

```json
{
  "waves": [
    {
      "id": 0,
      "tasks": ["1.1", "1.2", "1.3"]
    },
    {
      "id": 1,
      "tasks": ["1.4", "2.1", "3.1", "4.1", "5.1"]
    },
    {
      "id": 2,
      "tasks": ["1.5", "2.2", "2.3", "3.2", "4.2", "4.3", "5.2", "6.1"]
    },
    {
      "id": 3,
      "tasks": ["2.4", "2.5", "2.6", "3.3", "4.4", "4.5", "4.6", "4.7", "5.3", "5.4", "6.2"]
    },
    {
      "id": 4,
      "tasks": ["5.5", "5.6", "5.7", "5.8", "6.3", "7.1", "8.1", "9.1", "9.2", "10.1"]
    },
    {
      "id": 5,
      "tasks": ["7.2", "7.3", "7.4", "8.2", "8.3", "8.4", "9.3", "10.2", "10.3", "11.1", "12.1", "13.1", "14.1", "15.1", "16.1"]
    },
    {
      "id": 6,
      "tasks": ["11.2", "11.3", "11.4", "11.5", "12.2", "12.3", "12.4", "13.2", "13.3", "13.4", "13.5", "13.6", "14.2", "14.3", "14.4", "15.2", "15.3", "15.4", "15.5", "16.2", "16.3", "16.4", "17.1", "18.1"]
    },
    {
      "id": 7,
      "tasks": ["17.2", "17.3", "18.2", "18.3", "18.4", "18.5", "19.1"]
    },
    {
      "id": 8,
      "tasks": ["17.4", "17.5", "19.2", "19.3"]
    },
    {
      "id": 9,
      "tasks": ["19.4", "20.1", "20.2", "21.1", "21.2", "21.3", "22.1"]
    },
    {
      "id": 10,
      "tasks": ["21.4", "21.5", "21.6", "22.2", "22.3"]
    },
    {
      "id": 11,
      "tasks": ["23.1", "23.2"]
    }
  ]
}
```
