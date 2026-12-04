# HackShpere 2026 — Flood Relief Camp & Supply Distribution Plan

## 1. Problem & Judging Constraints

Build an agent system that ingests messy relief-operation messages (English + Roman Urdu emails, WhatsApp texts, and notices) from a `.txt` file and produces a valid **5-day relief operation plan** across **6 areas**: `shelter`, `food`, `transport`, `medical`, `budget`, `shifts`.

### Mandatory Rules & Rubric Targets
- **Single command ingestion:** Read messages from a text file as-is (`no hardcoded facts`, `no flags or hints`).
- **Execution limits:**
  - Full run: `< 2 minutes`.
  - Live update after a new message: `<= 5 model calls` and `< 1 minute`; **only affected areas** may make model calls.
- **Token efficiency:** Fewer tokens score higher. **LLM reads language only; plain deterministic code handles all arithmetic, scheduling, and validation.**
- **Trace integrity (disqualification if misreported):**
  - Every model call numbered with `model_name`, one `area_tag` (`reading | shelter | food | transport | medical | budget | shifts`), `input`, `output`, and exact `input_tokens`, `output_tokens`, `total_tokens` from the model API response.
  - End trace with total tokens for the full run and separate totals for each update.
  - Export final plan + full trace to a file.
- **Rejection & conflict handling:** Keep the plan valid when a message is stale, irrelevant, or breaks a constraint, and log the **specific rule broken** in the trace.
- **Small-model bonus (+10 pts):** Support local models (e.g., Ollama) or organizer-approved small models behind one provider adapter.

---

## 2. System Architecture: LLM Reader + Deterministic Solver

Split the pipeline into two strict layers so the model never performs arithmetic and token usage stays minimal:

### 2.1 Language Reader (`area_tag: "reading"`)
- Parses raw message text (English and Roman Urdu) into strict structured JSON:
  - `message_id`, `sender_name`, `inferred_role`, `date_or_timestamp`
  - `affected_areas` (subset of `shelter | food | transport | medical | budget | shifts`)
  - `facts` (counts, rates, capacities, hours, road closures, donor pool rules, priority rules)
  - `supersedes_hint` (e.g., *"purana rate khatam"*, *"rate ab Rs 280"*)
  - `relevance` (`operational | irrelevant`)
- Initial pack (~12 messages): batch-read in 1–2 calls to minimize token overhead while logging exact inputs, outputs, and token usage.

### 2.2 Deterministic State Store, Conflict Engine & Solvers (0 Tokens)
- **Fact Ledger:** Stores every accepted fact with `source_message_id`, `date`, `role`, and `rule_applied`.
- **Conflict & Staleness Resolver:**
  - **Stale check:** Newer date overrides older date for the same metric (e.g., `16 Nov` ration rate overrides `10 Nov` rate).
  - **Conflict meta-rules:** Applies extracted rules dynamically (e.g., *"Where two family counts disagree, plan on the higher one"*).
  - **Physical & constraint validation:** Rejects impossible updates before mutating state (e.g., `10,000 kg` in one `1,000 kg` truck -> rejected, citing `truck_max_capacity = 1000 kg`).
  - **Budget pool isolation:** Enforces segregated pools (`food`, `medical`, `shelter_transport`) and cashflow release dates (e.g., `20 Nov` vs `24 Nov`).
- **6 Pure-Code Area Solvers:**
  - `shelter`: Camp assignments, capacity limits, 70% women-and-children separate section, bedding kits.
  - `food`: Resolved family count × ration/day × 5 days, cost at current rate, food-pool cashflow check.
  - `transport`: Route-constrained vehicle assignment (e.g., pickup-only past closed bridge, generator+cold-box van for medicines), trip counts, weight limits, transport cost.
  - `medical`: Cold-chain vehicle pairing, doctor shift window (e.g., until 6 pm), medicine pack count, medical-pool budget.
  - `budget`: Per-pool balance, committed vs. released funds by date, shortfall priority rule if supplies/funds fall short.
  - `shifts`: Volunteer count × max hours/day across camp operating windows and minimum volunteers per camp per shift.

---

## 3. Role-Based Permissions & Dynamic Role Selector

### Problem Addressed
In the previous hackathon build, when a judge tested a live update by adding a new message, the plan failed to update because role-based permissions rejected or ignored an unrecognized/unselected sender role.

### Solution
1. **Role Registry (`roles` store):**
   - Seeded with standard relief roles (`District Relief Office`, `NGO Director`, `Finance`, `Donor`, `Ration Supplier`, `Transport Coordinator`, `Driver`, `Medical Volunteer`, `Volunteer Coordinator`, `Village Contact`, `Observer / Media`).
   - Each role stores `name`, `allowed_areas` (subset of the 6 areas or `all`), and `can_override_constraints`.
2. **UI Update Composer — Role Selector + "Add New Role":**
   - **Message input:** Raw text box for the new message.
   - **Role Selector (`<select>`):** Lists all existing roles from the registry alongside their permitted areas.
   - **"+ Add New Role" inline creator:** Allows the user/judge to enter a new role name, pick permitted areas (multi-select checkboxes or `All`), save it to the active Role Registry, and immediately select it for the update.
   - On submit, the selected role is passed explicitly to the permission check and recorded in the trace.
3. **CLI Single-Command Parity (No Flags/Hints Allowed):**
   - During the blind CLI test run, no flags or role hints can be passed. If `reading` extracts an unseen sender role not in the registry, **auto-register it with scope matching `affected_areas` instead of silently dropping the message**, and log `auto_registered_role` in the trace.

---

## 4. Incremental Live-Update Flow (`<= 5` Calls, `< 1` Minute)

1. **Call #1 (`area_tag: "reading"`):** Extract structured delta, `affected_areas`, and sender/role.
2. **Deterministic Gate (0 tokens):**
   - Verify role permission (from UI Role Selector or CLI auto-resolved role). If unauthorized for the target area, reject and log `role_permission_denied` with the specific rule.
   - Check relevance, staleness, and physical/rule feasibility.
   - If invalid: **keep the existing plan unchanged**, mark message as `Rejected`, and log the **exact rule broken** in the trace.
3. **Selective Recompute:**
   - Re-run **only** the plain-code solvers for `affected_areas` (plus `budget` if costs changed).
   - **Area model call (0 or 1 call per affected area):** Invoke a model call for an affected area only if the message introduces an unseen qualitative constraint that deterministic rules cannot map directly; otherwise 0 extra model calls. Total calls per update remain `1–3` (within the 5-call limit).

---

## 5. UI/UX Design (Inspired by `mind-to-machine`)

Built from scratch using the visual design tokens and layout patterns from `mrismail-m/mind-to-machine`:

- **Color & Surface Tokens:**
  - `--paper: #fafbf7`, `--ink: #121310`, `--lime: #e7ff56`, `--muted: #62645b`, `--line: #d5d7cf`.
  - Pastel area surfaces: `#d5f4fc` (sky), `#eeffbc` (soft lime), `#e9e0f8` (lavender), `#f7e4d6` (peach), `#f0f4e9` (sage).
  - Dark trace section: `#121310` background with `#e7ff56` step numbers.
- **Typography & Components:**
  - Serif display headings (`Feature` / Georgia fallback), sans body (`Artex` / system sans), mono/pixel (`Mondwest` / monospace) for key metrics, token counts, step indices, and status pills.
  - Pill buttons (`.btn`, `.btn.dark`, `.btn.lime`), `1px solid` borders, `18px–28px` rounded cards.

### Dashboard Sections
1. **Top Floating Pill Nav:** Brand mark, active model pill, total run tokens pill, and **Export Plan + Trace** button.
2. **Hero / Command Strip (lime-to-paper gradient):**
   - Pack loader (`.txt` file upload/select) + **Run Full Plan** button.
   - **Live Update Composer** with **Role Selector** + **"+ Add New Role"** inline toggle + **Apply Update** button.
   - Summary KPI strip (Families Resolved, Ration kg, Trips, Budget Used, Plan Validity).
3. **6-Area Plan Grid (pastel cards):**
   - One card per area (`Shelter`, `Food`, `Transport`, `Medical`, `Budget`, `Shifts`) displaying key numbers in mono, active constraints, and source message IDs.
4. **Rejected & Stale Messages Panel:**
   - Flagged cards showing message `#`, sender/role, status (`REJECTED | STALE | IRRELEVANT`), and the **specific rule broken**.
5. **Dark Trace Panel (`#121310`):**
   - Numbered model calls (`01`, `02`, ...) with `model_name`, `area_tag` pill, expandable `input` / `output`, and exact `in / out / total` token counts.
   - Footer totals for the **initial full run** and **each individual update**.

---

## 6. Tech Stack & Directory Layout

- **Backend + CLI:** Python 3 (FastAPI for web API + `run.py` single CLI entrypoint executing the exact same pipeline).
- **Frontend:** Vanilla HTML/CSS/JS served statically by FastAPI (zero bundler, matching `mind-to-machine`).

```text
hack_sphere/
├── run.py                    # Single CLI command + --serve flag for UI
├── app/
│   ├── llm_client.py         # Provider adapter (returns exact API usage tokens)
│   ├── reader.py             # LLM message parser -> strict JSON
│   ├── roles.py              # Role registry, permission checks, dynamic role creation
│   ├── validator.py          # Staleness, conflict, & rule-violation checks
│   ├── solver.py             # Deterministic solvers for all 6 areas
│   ├── tracer.py             # Numbered call logger & plan+trace exporter
│   └── server.py             # FastAPI endpoints (/api/run, /api/update, /api/roles, /api/export)
├── public/
│   ├── index.html            # Single-page operational dashboard
│   ├── style.css             # Mind-to-Machine tokens & component styles
│   └── app.js                # Plan rendering, trace viewer, role selector + add role
├── tests/
│   └── test_sample_pack.py   # Tests against the Brief's 12-message pack + 2 practice updates
└── README.md
```

---

## 7. Build & Verification Order

1. **LLM Adapter (`llm_client.py`):** Implement model call wrapper capturing exact `input_tokens`, `output_tokens`, `total_tokens` from provider responses; benchmark full run `< 2 min` on target small/local model.
2. **Reader & Role Registry (`reader.py`, `roles.py`):** Implement structured extraction (English + Roman Urdu) and dynamic role registry with CLI auto-registration.
3. **Validator & 6-Area Solvers (`validator.py`, `solver.py`):** Implement deterministic math, pool isolation, route/cold-chain/shift constraints, and verify against the Brief's 12-message sample pack + 2 practice updates via `pytest`.
4. **Tracer & CLI (`tracer.py`, `run.py`):** Wire single-command execution, numbered trace output, per-run/per-update token totals, and file export.
5. **UI (`public/`):** Build the `mind-to-machine`-styled dashboard with 6 area cards, rejected/stale flags, dark trace panel, and the **Update + Role Selector / Add New Role** workflow.
