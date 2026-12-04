# HackSphere flood-relief planner

The planner turns English and Roman Urdu messages into a five-day plan for shelter, food, transport, medical care, budget, and volunteer shifts. The model extracts language into structured facts. Python computes allocations and checks their limits.

## Run

Requires Python 3.11 or newer. Install `requirements.txt`, copy `.env.example` to `.env`, and set `LLM_PROVIDER`, `LLM_MODEL`, and `LLM_API_KEY`. For a model, test structured output, Roman Urdu extraction, response time, and provider-reported token usage with your account before judging.

```pwsh
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python run.py pack.txt
```

Replace `pack.txt` with the UTF-8 message pack path. The CLI accepts an update after the first run. The dashboard presents the same plan, message decisions, and model trace. The planned export is `output/plan_and_trace.txt`.

## Architecture

The reader produces facts and constraints. The validation pipeline resolves conflicts before committing events. Solvers run against a read-only state snapshot and reuse unchanged area results when recomputing updates. The runner checks outputs and can fall back to a fast allocation near its deadline. Budget accounting uses the costs from the four spending areas and keeps funding pools separate.

The dashboard expects the FastAPI routes in the implementation spec. Serve `public/` as static files at `/static` and serve `public/index.html` at `/`. Initial state comes from a JSON plan returned by `/export` or from `/ws`. Updates use `POST /update`. The role controls are available when `GET /roles` returns a role list.

## Verify

```pwsh
python -m unittest discover -s tests
node --check public/app.js
```

The solver tests use a result double if the shared backend schema is absent. Running the full message pipeline and testing against a live model require the backend entry point, parser, API routes, and configured model access.

### Backend handoff

`run_solvers_concurrently(affected_areas, state, constraints, deadline)` takes a timeout in seconds and returns only the requested area results. Preserve prior area results on `state.area_results` so an incremental budget update can combine new costs with unchanged areas. Solvers read projected fields from the state, including dated fund entries, camp route restrictions, effective ration rates, bedding and medicine unit costs, and daily scheduling bounds. `tests/fixtures/sample_solver_state.json` illustrates the expected field names and units. The validation pipeline should enforce constraints not represented by those projected fields before accepting an update.
