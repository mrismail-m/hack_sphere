# Requirements Document

## Introduction

The Flood Relief Planning System is a constraint-based planning tool for emergency relief operations. It processes multilingual operational messages (English and Roman Urdu) from various stakeholders and generates validated 5-day distribution plans across six operational areas: shelter, food, transport, medical, budget, and volunteer shifts. The system enforces authority hierarchies, validates feasibility constraints, maintains an append-only audit log, and provides real-time updates through both CLI and web dashboard interfaces.

## Glossary

- **System**: The Flood Relief Planning System
- **Message_Pack**: A .txt file containing operational messages from stakeholders
- **Operational_Message**: A single text message from a stakeholder containing facts, constraints, or instructions
- **Stakeholder**: Any sender of operational messages (official, NGO, finance, donor, supplier, transport, driver, medical, volunteer, village, media, unknown)
- **Plan**: A complete 5-day allocation across all six operational areas
- **Area**: One of six operational domains: shelter, food, transport, medical, budget, shifts
- **Reader**: The LLM-based component that extracts structured data from natural language messages
- **Solver**: A code-based component that computes allocations for one operational area
- **Event_Log**: An append-only record of all state changes with provenance
- **Constraint**: A rule that limits or requires specific behaviors (types: limit, require, forbid, priority, time_window)
- **Authority_Level**: A numeric score (1-10) determining message precedence in conflict resolution
- **Affected_Area**: An operational area that must recompute due to changed facts or constraints
- **Trace**: A numbered log of all LLM calls with token counts and timing
- **Invariant**: A condition that must remain true after any area computation
- **Provenance**: Source message IDs that produced a specific allocation or decision
- **Rollback**: Reverting to previous valid state when validation fails
- **Dashboard**: A web interface showing live plan status and solver progress
- **Coverage_Check**: Validation ensuring all numbers from operational messages appear in extracted output
- **Unmapped_Constraint**: A constraint the Reader could not convert to generic types within call budget

## Requirements

### Requirement 1: Message Processing

**User Story:** As a relief coordinator, I want to process a message pack file, so that the system can extract operational facts and constraints.

#### Acceptance Criteria

1. WHEN a .txt message pack file path is provided, THE System SHALL read and parse all messages
2. THE Reader SHALL extract structured data from messages in both English and Roman Urdu
3. THE Reader SHALL normalize Unicode text and remove zero-width characters
4. WHEN a message contains numbers, THE Coverage_Check SHALL verify those numbers appear in extracted output using fuzzy matching
5. THE Reader SHALL classify each message as fact, rule, instruction, or irrelevant
6. THE Reader SHALL identify sender category for each message (official, NGO, finance, donor, supplier, transport, driver, medical, volunteer, village, media, unknown)
7. THE Reader SHALL identify affected areas for each operational message
8. THE Reader SHALL extract facts using predefined keys (camp_capacity, family_count, people_per_family, ration_kg_day, rate, fund, release_date, vehicle, volunteer_count, hours)
9. THE Reader SHALL extract constraints with types: limit, require, forbid, priority, time_window
10. WHEN a constraint cannot be mapped to generic types, THE Reader SHALL mark it as unmapped with area and text
11. THE Reader SHALL detect supersession flags in messages
12. THE Reader SHALL parse dates in multiple formats (16 Nov, 16 November, 16-11-2024, 2024-11-16)
13. WHEN input exceeds 50,000 characters, THE System SHALL reject the message pack with error message
14. WHEN input contains suspicious patterns (script tags, SQL injection, command injection, null bytes), THE System SHALL reject the input with security error

### Requirement 2: Initial Plan Generation

**User Story:** As a relief coordinator, I want to generate a complete 5-day plan from a message pack, so that I can allocate resources across all operational areas.

#### Acceptance Criteria

1. WHEN a message pack is processed, THE System SHALL generate allocations for all six areas: shelter, food, transport, medical, budget, shifts
2. THE System SHALL complete initial plan generation within 2 minutes
3. THE System SHALL use exactly one batched LLM call for reading all messages in initial generation
4. WHEN all messages are irrelevant, THE System SHALL return an empty plan with warning "No actionable messages"
5. WHEN message pack is empty, THE System SHALL return empty plan with warning "No messages to process"
6. THE System SHALL enforce all area-specific invariants before returning the plan
7. THE System SHALL record provenance for every allocation decision
8. THE System SHALL export the plan and trace to output/plan_and_trace.txt after completion

### Requirement 3: Validation Pipeline

**User Story:** As a system administrator, I want all operational messages to pass through validation rules, so that invalid messages cannot corrupt the plan.

#### Acceptance Criteria

1. THE System SHALL validate messages in this order: Schema → Relevance → Authority → Feasibility → Conflicts → Staleness → Solve → Invariants
2. WHEN a message violates schema rules (types, units, negative values), THE System SHALL reject it with specific error
3. WHEN a message is classified as irrelevant, THE System SHALL log it and exclude it from plan computation
4. WHEN a message sender is "media", THE System SHALL reject all changes from that message
5. WHEN a message sender is "unknown" and attempts to change funds or policy rules, THE System SHALL reject those changes
6. WHEN a message sender is "unknown" and provides valid operational facts, THE System SHALL accept them with a warning flag
7. WHEN a message violates feasibility constraints (payload, closed road, cold chain, work hours, fund pool), THE System SHALL reject it with specific constraint violation
8. WHEN two messages conflict and no message-stated rule exists, THE System SHALL apply the message with higher authority level
9. WHEN two messages from same authority level conflict, THE System SHALL apply the more recent message
10. WHEN a message is older than current state for the same fact, THE System SHALL reject it as stale
11. WHEN a message has an effective_from date, THE System SHALL apply it only from that date forward
12. WHEN validation fails at any step, THE System SHALL log the rejection with rule ID, source message ID, and reason
13. WHEN validation fails after solving, THE System SHALL rollback all changes via event revert

### Requirement 4: Authority Hierarchy

**User Story:** As a system administrator, I want message conflicts resolved by authority level, so that official decisions override informal reports.

#### Acceptance Criteria

1. THE System SHALL assign authority level 10 to official messages
2. THE System SHALL assign authority level 8 to NGO messages
3. THE System SHALL assign authority level 7 to finance messages
4. THE System SHALL assign authority level 6 to donor and supplier messages
5. THE System SHALL assign authority level 4 to transport, driver, medical, and volunteer messages
6. THE System SHALL assign authority level 2 to village messages
7. THE System SHALL assign authority level 1 to unknown and media messages
8. WHEN two messages conflict, THE System SHALL apply the message with higher authority level first
9. WHEN authority levels are equal, THE System SHALL apply the more recent message
10. THE System SHALL record both authority level and timestamp in conflict resolution logs

### Requirement 5: Plan Updates

**User Story:** As a relief coordinator, I want to send new operational messages and update the plan, so that I can respond to changing conditions.

#### Acceptance Criteria

1. WHEN a new operational message is provided, THE System SHALL process it and update affected areas only
2. THE System SHALL complete update processing within 1 minute
3. THE System SHALL use at most 5 LLM calls per update
4. THE System SHALL use exactly 1 reading call to extract data from the new message
5. WHEN the reading call identifies affected areas, THE System SHALL recompute only those areas and their dependents
6. WHEN unmapped constraints remain after 5 calls, THE System SHALL mark them as UNENFORCED and log them
7. WHEN an update violates invariants, THE System SHALL reject it and keep the previous valid plan
8. WHEN an update violates feasibility, THE System SHALL reject it with specific constraint violation
9. THE System SHALL append the update result to the event log
10. THE System SHALL broadcast the updated plan to all connected WebSocket clients
11. WHEN call budget is exhausted at 5 calls, THE System SHALL enforce deadline within 50 seconds
12. WHEN wall clock reaches 45 seconds, THE Solver SHALL switch to greedy approximate algorithm

### Requirement 6: Dependency Graph

**User Story:** As a system administrator, I want area dependencies tracked explicitly, so that only affected areas recompute on updates.

#### Acceptance Criteria

1. THE System SHALL maintain a dependency graph mapping facts to areas
2. WHEN family_count changes, THE System SHALL mark food, transport, medical, shelter, and budget as affected
3. WHEN ration_rate changes, THE System SHALL mark food and budget as affected
4. WHEN fund_pool for food changes, THE System SHALL mark food and budget as affected
5. WHEN vehicle facts change, THE System SHALL mark transport, medical, and budget as affected
6. WHEN road facts change, THE System SHALL mark transport, medical, and budget as affected
7. WHEN camp_capacity changes, THE System SHALL mark shelter as affected
8. WHEN volunteer_count or hours change, THE System SHALL mark shifts as affected
9. THE System SHALL detect circular dependencies and raise error with cycle path
10. THE System SHALL compute affected areas by traversing the dependency graph from changed facts

### Requirement 7: Event Sourcing

**User Story:** As an auditor, I want an append-only event log, so that I can review the complete history of plan changes.

#### Acceptance Criteria

1. THE System SHALL store state as an append-only event log
2. WHEN a message is accepted, THE Event_Log SHALL append an "apply" event with sequence number, timestamp, message ID, area, and data
3. WHEN a message is rejected, THE Event_Log SHALL append a "reject" event with rule ID and reason
4. WHEN validation fails after solving, THE Event_Log SHALL append a "revert" event
5. THE Event_Log SHALL never mutate or delete existing events
6. THE System SHALL project current state by replaying all events in sequence order
7. WHEN System restarts without arguments, THE System SHALL replay events from state.json
8. WHEN state.json is corrupted, THE System SHALL rename it to state.json.backup and start with fresh state
9. THE Event_Log SHALL write atomically using temp file and rename
10. THE Event_Log SHALL use file lock to prevent concurrent writes

### Requirement 8: Shelter Solver

**User Story:** As a relief coordinator, I want families allocated to camps with capacity enforcement, so that no camp is overcrowded.

#### Acceptance Criteria

1. WHEN family_count and camp_capacity facts are available, THE Shelter_Solver SHALL allocate families to camps
2. THE Shelter_Solver SHALL prioritize vehicle-accessible camps over cut-off camps
3. THE Shelter_Solver SHALL enforce constraint: allocated families <= camp capacity for each camp
4. THE Shelter_Solver SHALL create a separate women-and-children section for each camp
5. THE Shelter_Solver SHALL compute bedding kit requirements based on allocated people
6. WHEN total camp capacity is less than total families, THE Shelter_Solver SHALL log the unallocated count
7. THE Shelter_Solver SHALL record source message IDs for each allocation decision
8. THE Shelter_Solver SHALL return allocation with provenance before committing

### Requirement 9: Food Solver

**User Story:** As a relief coordinator, I want food rations allocated based on family count and cost rates, so that all families receive daily rations.

#### Acceptance Criteria

1. WHEN family_count, ration_rate, and fund_pool for food are available, THE Food_Solver SHALL compute total food requirements for 5 days
2. THE Food_Solver SHALL compute cost using the effective rate based on effective_from dates
3. THE Food_Solver SHALL enforce constraint: total food cost <= released funds in food pool
4. WHEN funds are insufficient, THE Food_Solver SHALL prioritize essential food for all families day by day
5. WHEN funds are insufficient, THE Food_Solver SHALL defer later days and log the gap
6. THE Food_Solver SHALL never use funds from non-food pools
7. THE Food_Solver SHALL record source message IDs for ration amounts and rates
8. THE Food_Solver SHALL return allocation with provenance before committing

### Requirement 10: Transport Solver

**User Story:** As a relief coordinator, I want vehicles allocated for delivery with route and payload constraints, so that supplies reach all camps safely.

#### Acceptance Criteria

1. WHEN family_count, vehicle facts, and road facts are available, THE Transport_Solver SHALL allocate vehicles for delivery
2. THE Transport_Solver SHALL enforce constraint: load per trip <= vehicle payload capacity
3. THE Transport_Solver SHALL enforce constraint: vehicles cannot use closed roads
4. THE Transport_Solver SHALL enforce constraint: medicines requiring cold chain travel only in generator-equipped cold-box van
5. THE Transport_Solver SHALL minimize number of trips first, then minimize cost
6. THE Transport_Solver SHALL enforce constraint: transport cost <= released funds in transport pool
7. WHEN roads to a camp are closed, THE Transport_Solver SHALL only assign vehicles permitted on alternate routes
8. THE Transport_Solver SHALL default to one bulk delivery for 5 days with one camp per trip
9. THE Transport_Solver SHALL record this assumption in plan output
10. THE Transport_Solver SHALL record source message IDs for vehicle assignments and routes

### Requirement 11: Medical Solver

**User Story:** As a relief coordinator, I want medicine packs and doctor rotas scheduled with cold chain enforcement, so that all families receive medical care.

#### Acceptance Criteria

1. WHEN family_count and fund_pool for medical are available, THE Medical_Solver SHALL compute medicine pack requirements
2. THE Medical_Solver SHALL enforce constraint: cold-chain items (vaccines, insulin) travel only in cold-box van
3. THE Medical_Solver SHALL schedule doctor rota across camps and shifts
4. THE Medical_Solver SHALL enforce constraint: doctor hours <= maximum daily hours
5. THE Medical_Solver SHALL enforce constraint: medical cost <= released funds in medical pool
6. WHEN funds are insufficient, THE Medical_Solver SHALL prioritize essential medicines for all families
7. WHEN cold-box van cannot reach a camp, THE Medical_Solver SHALL keep cold-chain items at van-reachable camps and log referral instructions
8. THE Medical_Solver SHALL record source message IDs for medicine allocations and doctor schedules

### Requirement 12: Budget Solver

**User Story:** As a finance officer, I want budget tracked separately per pool with no cross-pool transfers, so that donor restrictions are honored.

#### Acceptance Criteria

1. WHEN fund facts with pool designations are available, THE Budget_Solver SHALL track balance per pool
2. THE Budget_Solver SHALL enforce constraint: no funds move between pools
3. THE Budget_Solver SHALL apply release dates: funds unavailable before release_date
4. THE Budget_Solver SHALL compute spend across all areas for each pool
5. THE Budget_Solver SHALL compute remaining balance per pool
6. WHEN a pool is exhausted, THE Budget_Solver SHALL show the unmet amount and affected area
7. THE Budget_Solver SHALL record source message IDs for all fund releases and expenditures

### Requirement 13: Shifts Solver

**User Story:** As a volunteer coordinator, I want volunteer and doctor shifts scheduled across camps, so that every camp has coverage every shift.

#### Acceptance Criteria

1. WHEN volunteer_count, hours, and camp count are available, THE Shifts_Solver SHALL create rota for 2 shifts per day per camp
2. THE Shifts_Solver SHALL enforce constraint: volunteer hours per shift <= maximum daily hours
3. THE Shifts_Solver SHALL enforce constraint: minimum volunteers per camp per shift
4. WHEN volunteers are insufficient, THE Shifts_Solver SHALL log the shortage
5. THE Shifts_Solver SHALL record source message IDs for volunteer assignments

### Requirement 14: Traceability

**User Story:** As an auditor, I want every decision linked to source messages, so that I can verify the rationale for allocations.

#### Acceptance Criteria

1. THE System SHALL assign a unique sequence number to each LLM call
2. THE Trace SHALL record for each call: sequence number, model name, area tag, input length, output length, input token count, output token count, total token count
3. THE Trace SHALL record token counts as reported by the LLM API
4. WHEN API does not report usage, THE Trace SHALL log "not reported" instead of estimating
5. THE Trace SHALL compute total tokens for full run
6. THE Trace SHALL compute total tokens for each update run
7. THE System SHALL export the trace to output/plan_and_trace.txt after every run
8. THE Dashboard SHALL display the trace with numbered entries
9. WHEN a user clicks an allocation in Dashboard, THE System SHALL show source message IDs

### Requirement 15: Input Validation and Security

**User Story:** As a system administrator, I want all inputs validated and sanitized, so that malicious inputs cannot compromise the system.

#### Acceptance Criteria

1. WHEN input exceeds 50,000 characters, THE System SHALL reject it with error
2. WHEN input contains script tags, THE System SHALL reject it with security error
3. WHEN input contains SQL injection patterns, THE System SHALL reject it with security error
4. WHEN input contains command injection patterns, THE System SHALL reject it with security error
5. WHEN input contains null bytes, THE System SHALL reject it with security error
6. THE System SHALL normalize whitespace in message text
7. THE System SHALL enforce numeric ranges: family_count (1-10,000), people_per_family (1-20), ration_kg_day (0.1-100), fund_amount (0-100,000,000), vehicle_capacity (100-50,000), volunteer_hours (1-16), camp_capacity (10-5,000)
8. WHEN a numeric value is outside realistic range, THE System SHALL reject it with range error
9. THE System SHALL validate LLM output for prompt injection attempts
10. WHEN LLM output contains "ignore previous instructions" or similar phrases, THE System SHALL reject it with security error
11. WHEN LLM output exceeds 100KB, THE System SHALL reject it with size error

### Requirement 16: CLI Interface

**User Story:** As a relief coordinator, I want to run the system from command line with live updates, so that I can process message packs and respond to new messages interactively.

#### Acceptance Criteria

1. WHEN command "python run.py pack.txt" is executed, THE System SHALL process the message pack and display the plan
2. WHEN command "python run.py" is executed without arguments, THE System SHALL resume from state.json
3. WHEN no state.json exists and no file is provided, THE System SHALL start with fresh state
4. AFTER displaying the plan, THE CLI SHALL remain open for update messages
5. WHEN a user provides update text or file path, THE System SHALL process it and display the updated plan
6. WHEN a user provides a new pack file path, THE System SHALL reset state and process the new pack
7. THE CLI SHALL display rejection logs with rule violations
8. THE CLI SHALL display trace with token counts
9. THE CLI SHALL auto-save output/plan_and_trace.txt after every run

### Requirement 17: Web Dashboard

**User Story:** As a relief coordinator, I want a web dashboard with live updates, so that I can monitor plan status in real time.

#### Acceptance Criteria

1. WHEN System starts, THE Dashboard SHALL be available as a web interface
2. THE Dashboard SHALL display six area cards for shelter, food, transport, medical, budget, shifts
3. THE Dashboard SHALL display key numbers for each area with source message IDs
4. THE Dashboard SHALL display a trace panel with numbered LLM calls and token counts
5. THE Dashboard SHALL display a rejection/stale/blocker panel showing invalid messages
6. THE Dashboard SHALL provide a live update panel accepting raw message text
7. WHEN a user submits a message via Dashboard, THE System SHALL process it and broadcast results via WebSocket
8. THE Dashboard SHALL stream solver progress via WebSocket so users see real-time updates
9. WHEN a user clicks an allocation, THE Dashboard SHALL display provenance view with source message IDs
10. THE Dashboard SHALL use mind-to-machine color scheme (background: #fafbf7, text: #121310, accent: #e7ff56)

### Requirement 18: WebSocket Management

**User Story:** As a system administrator, I want WebSocket connections rate-limited, so that the system remains responsive under load.

#### Acceptance Criteria

1. THE System SHALL accept at most 10 concurrent WebSocket connections
2. WHEN connection limit is reached, THE System SHALL reject new connections with code 1008 and reason "Server at capacity"
3. THE System SHALL enforce rate limit of 10 messages per minute per connection
4. THE System SHALL enforce maximum message size of 10,000 characters per WebSocket message
5. WHEN a user exceeds rate limit, THE System SHALL send error message and close connection

### Requirement 19: Concurrency and State Safety

**User Story:** As a system administrator, I want concurrent operations protected by locks, so that race conditions cannot corrupt state.

#### Acceptance Criteria

1. WHEN multiple WebSocket clients send updates simultaneously, THE System SHALL serialize them using async lock
2. THE Event_Log SHALL use file lock for atomic appends
3. THE Event_Log SHALL write to temp file first, then atomically rename to target file
4. WHEN two updates arrive concurrently, THE System SHALL process them in arrival order
5. THE System SHALL ensure state reads during updates see consistent snapshots

### Requirement 20: Error Recovery and Resilience

**User Story:** As a system administrator, I want the system to recover gracefully from failures, so that temporary errors do not require manual intervention.

#### Acceptance Criteria

1. WHEN LLM call times out after 30 seconds, THE System SHALL retry once
2. WHEN retry fails, THE System SHALL keep the last valid plan and log the error
3. WHEN LLM returns invalid JSON, THE System SHALL retry once with error message in prompt
4. WHEN schema validation fails, THE System SHALL reject the message and log details
5. WHEN invariant check fails after solving, THE System SHALL rollback to pre-update state via event revert
6. WHEN disk write fails, THE System SHALL log error and keep plan in memory
7. WHEN network is down, THE System SHALL retry with exponential backoff (3 attempts max)
8. WHEN memory error occurs, THE System SHALL dump event log to disk and exit gracefully
9. WHEN state.json is corrupted on restart, THE System SHALL rename it to state.json.backup and start fresh

### Requirement 21: LLM Provider Abstraction

**User Story:** As a system administrator, I want to swap LLM providers via configuration, so that I can choose the best model without code changes.

#### Acceptance Criteria

1. THE System SHALL support multiple LLM providers via adapter interface (openai, anthropic, google)
2. WHEN .env specifies LLM_PROVIDER, THE System SHALL load the corresponding adapter
3. WHEN .env specifies LLM_MODEL, THE System SHALL use that model for all calls
4. WHEN .env specifies LLM_API_KEY, THE System SHALL authenticate with that key
5. THE LLM_Provider SHALL return structured data conforming to Reader schema
6. THE LLM_Provider SHALL return actual token usage as reported by API
7. WHEN provider swap is requested, THE System SHALL require only .env changes with no code modification

### Requirement 22: File System Safety

**User Story:** As a system administrator, I want file writes restricted to output directory, so that the system cannot modify arbitrary files.

#### Acceptance Criteria

1. THE System SHALL write all output files to output/ directory only
2. WHEN a file path contains path traversal (../../), THE System SHALL reject it with security error
3. WHEN output exceeds 10 MB, THE System SHALL reject the write with size error
4. THE System SHALL create output/ directory if it does not exist
5. THE System SHALL use UTF-8 encoding for all text file writes

### Requirement 23: Audit Logging

**User Story:** As an auditor, I want comprehensive audit logs, so that I can review all system actions.

#### Acceptance Criteria

1. THE System SHALL maintain audit.jsonl in output/ directory
2. THE Audit_Log SHALL record for each event: timestamp, event sequence, message ID, user IP (for dashboard updates), action type, area, and details
3. THE Audit_Log SHALL record every message processed (accepted/rejected)
4. THE Audit_Log SHALL record every LLM call (prompt hash, tokens, duration)
5. THE Audit_Log SHALL record every state change (event ID, affected areas)
6. THE Audit_Log SHALL record every validation failure (rule, reason)
7. THE Audit_Log SHALL record every user action (dashboard updates, exports)
8. THE Audit_Log SHALL use append-only writes
9. THE Audit_Log SHALL never log API keys or sensitive credentials

### Requirement 24: Graceful Degradation

**User Story:** As a relief coordinator, I want approximate solutions under time pressure, so that I always receive a valid plan even when optimal computation exceeds deadline.

#### Acceptance Criteria

1. WHEN wall clock reaches 45 seconds during solving, THE Solver SHALL switch to greedy approximate algorithm
2. WHEN update processing reaches 50 seconds, THE System SHALL return current approximate plan
3. THE System SHALL log when graceful degradation is triggered
4. THE approximate plan SHALL satisfy all invariants even if suboptimal
5. THE System SHALL mark approximate solutions in plan output

### Requirement 25: Parser Requirements

**User Story:** As a developer, I want the Reader to parse message text into structured data, so that solvers can work with validated facts and constraints.

#### Acceptance Criteria

1. WHEN a message contains operational facts, THE Reader SHALL parse them into structured fact objects with key, subject, value, and unit
2. WHEN a message contains constraints, THE Reader SHALL parse them into structured constraint objects with type, subject, value, and scope
3. THE System SHALL provide Pretty_Printer to format Reader output back into human-readable text
4. FOR ALL valid Reader output objects, parsing then printing then parsing SHALL produce an equivalent object (round-trip property)
5. WHEN Reader output fails round-trip test, THE System SHALL log the discrepancy and reject the parse

### Requirement 26: Configuration Management

**User Story:** As a developer, I want environment configuration separated from code, so that deployment settings can change without code modification.

#### Acceptance Criteria

1. THE System SHALL read LLM_PROVIDER, LLM_MODEL, and LLM_API_KEY from .env file
2. THE .env file SHALL be excluded from version control via .gitignore
3. THE System SHALL provide .env.example with placeholder values
4. WHEN required environment variables are missing, THE System SHALL raise configuration error with specific missing variable
5. THE System SHALL never log or expose API keys in traces or error messages

### Requirement 27: Test Data Isolation

**User Story:** As a developer, I want expected test results kept separate from application code, so that test values never leak into production.

#### Acceptance Criteria

1. THE System SHALL store expected test results in tests/fixtures/expected_results/ directory only
2. THE application code SHALL never reference or import test fixture values
3. WHEN application code attempts to access test fixture data, THE System SHALL raise import error
4. THE System SHALL enforce this separation via code review and linting rules
