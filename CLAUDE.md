# CLAUDE.md

Multi-agent investment analysis system built on **Strands Agents**. Given a ticker and a date, a tree of LLM agents produces analyst reports, a bull/bear debate, a trading plan, a risk debate and a final decision, and the results are written to a Markdown report.

## Commands

```bash
uv sync --all-packages          # install root + all mcp-servers workspace packages
uv run --env-file .env main.py --dataset-id ID --dataset-hash SHA256 --output-root data/runs/<architecture>  # one chain per manifest ticker
uv run python -B -m unittest discover -s tests -v  # offline acceptance
uv run pre-commit run --all-files  # Ruff/import sorting, Black, secret/file checks
```

- Always run commands from the **repo root**. Imports are absolute. Runtime roots resolve from the repository; each run writes under `data/runs/<uuid>/` by default, with no parent CWD/environment switching.
- No code calls `load_dotenv`. Root `.env` values reach the process only through `uv run --env-file .env` or the shell. MCP servers that need keys get their own `--env-file mcp-servers/<server>/.env` from the agent that spawns them.
- Tests use unittest, temporary directories, offline models/providers and owned subprocesses. Never call live models/providers to replace acceptance tests.
- Each agent/memory `__main__` uses `runtime.execution.examples.run_example` to allocate a fresh managed run. Example: `uv run --env-file .env python -m agents.traders.trader.agent --ticker AAPL --date 2026-01-09 --memory-mode OFF --dataset-id ID --dataset-hash SHA256`.

## Development rules

- Keep changes minimal: no comments that restate the code, no speculative compatibility paths, no defensive checks on values the caller or vendor already guarantees. Keep files short.
- Write only the tests a required behavior needs: one offline test per spec'd behavior, not edge-case batteries.
- Keep PRs small: few files and lines. Check `git diff --shortstat` before opening one, and split larger work into stacked PRs by concern (spec/docs, then code).
- Keep process artifacts, such as review reports, out of git.

## Runtime requirements

- Add parameter and return type hints to Python functions and methods. Use concrete domain types and typed collections; reserve `Any` for dynamic SDK/provider payloads. Keep annotation-only imports at the top under `TYPE_CHECKING` when needed to avoid import cycles.

- Batch and standalone entry points configure logging through `runtime.core.logging.configure_logging`, defaulting to INFO. Set `INVESTMENT_LOG_LEVEL=DEBUG` for diagnostics. Both also export Strands spans over OTLP when `OTEL_EXPORTER_OTLP_ENDPOINT` is set (e.g. MLflow, with `x-mlflow-experiment-id` in `OTEL_EXPORTER_OTLP_TRACES_HEADERS` choosing the experiment). Independently of tracing, the run store commits a `usage` event per model call attempt and a `tool` event per tool call (spec 009 DL-002). Agent imports must not configure logging or change logger levels.
- Every agent defaults to an OpenAI-compatible endpoint at `http://localhost:11434/v1` (Ollama) with model `qwen3:8b`. You can override this for each group with `{ANALYSTS,RESEARCHERS,TRADERS,RISK_MANAGERS,INVESTMENT_MANAGER}_{BASE_URL,API_KEY,MODEL_ID}` (see `.env.example`). An optional `{GROUP}_SERVICE_TIER` (e.g. `flex` on Bedrock) is sent as the OpenAI `service_tier` parameter by the group's agents and its reflection call; blank sends nothing, which Ollama requires. Every such call also sends `--seed` (default 0) and `--temperature` (default 0). Model clients retry a failed request 6 times with backoff, which outlasts Ollama Cloud's short bursts of HTTP 500. `RunAgent` also retries a whole model call, up to 6 attempts, after a provider error inside a stream, any 5xx or an empty reply; a 4xx is not retried. A stream silent for 180 seconds times out and is retried.
- Memory defaults to PERSISTENT: each owned Mem0 worker has private Chroma/history/vendor stores and run/agent filters, seeded only from hash-committed successful PERSISTENT runs for the same agent/ticker in the same output root, with an earlier analysis date and completion before this run was created. Memories carry their analysis date; seeds keep only the last 365 days, and retrieval reranks 100 nearest candidates by recency (90-day half-life) and returns the best `n_matches` (default 2, at most 10) (spec 005 PM-007/PM-008). `--memory-style REFLECT` (spec 010) replaces extraction with lessons graded on excess return: each run first reflects on the run two study dates back, through the agent group's own model. RUN_ONLY keeps memory within one run; OFF performs no vendor initialization. It defaults to the local Ollama server with `qwen3-embedding:0.6b` (1024 dims) and the LLM `qwen3:8b`; `MEMORY_{BASE_URL,API_KEY,MODEL_ID}` replace the LLM endpoint (e.g. an Ollama Cloud model) and `MEMORY_EMBEDDING_{BASE_URL,API_KEY,MODEL_ID,DIMS}` the OpenAI-compatible embedder, or `MEMORY_EMBEDDING_PROVIDER=aws_bedrock` with `MEMORY_EMBEDDING_REGION` a Bedrock one such as Titan V2; agent-group overrides do not apply. Memory requests default to a 600-second deadline; configure `RunConfig.memory_request_timeout` or the example `--memory-request-timeout` for slower hosts. Deadline expiry remains fatal and aborts only the owned worker. Never import Mem0 in the parent or switch a parent MEM0_DIR.
- Every analyst tool serves the run's frozen copy and receives no vendor keys. Only `utils.extract_dataset capture` needs `REDDIT_CLIENT_ID/SECRET/USERNAME` and EDGAR's contact `SEC_USER_AGENT`, from each server's `.env`.

## Architecture

The orchestration is hierarchical, and every sub-agent is exposed as a tool of its parent:

```
InvestmentManager (agents/investment_manager)
├── AnalystCoordinator ── FundamentalsAnalyst, NewsAnalyst, MarketAnalyst, SocialMediaAnalyst
├── ResearchManager ───── BullResearcher, BearResearcher        (memory)
├── Trader                                                      (memory)
└── RiskManager ───────── Aggressive/Conservative/Neutral debators (memory)
```

That tree is configuration `A1`, the default. `main.py --configuration A0` (spec 009 DL-016/DL-017) runs the single-agent control instead: `SingleAgent` (`agents/single_agent`, memory) on the investment manager's model group holds the union of the four analysts' tools, starts all five data servers and writes the decision as free text, with no sub-agent or debate. It publishes `single_agent_report` and the alias `investment_manager_report`, which the decision readers use. `--configuration A2` (`agents/structured_harness`, spec 009 DL-009 to DL-012) runs `EvidenceOrchestrator` (`agents/evidence_orchestrator`), which has the four analysts as tools and publishes typed evidence as `evidence_orchestrator_report`, then commits `evidence`, `risk`, `decision` and `outcome` from that evidence, one typed decision call and a policy; it requires `--max-volatility` and `--max-misses`. `--configuration A3` (DL-013 to DL-015) replays a finished A2 root (`--source-root`) through TypeSafe's hosted decision model (`--decision-model jev-1.14.0`, key in `TYPESAFE_API_KEY`) and runs no analyst. `--configuration A3T` (DL-022 to DL-024, exploratory) takes the same options, but an agent decides and may ask that model through a tool. An output root is bound to one configuration; runs and roots recorded before the flag are `A1`.

### Per-agent file convention

Every agent directory follows the same layout. When you add or change an agent, keep all of these files in sync:

| File | Role |
|---|---|
| `agent.py` | `RunAgent` subclass requiring keyword-only `runtime=`; pass the same runtime to all in-process children. Public tools invoke through the shared whole-lifecycle gate. |
| `hook.py` | Thin `AgentLifecycleHooks` selector for an immutable `AGENT_SPECS` contract. |
| `prompt.txt` | Format template validated against contract bindings; double literal braces. Keep financial prompts unchanged for isolation work. |
| `memory.py` | Thin adapter to `runtime.memory_for(agent_id)`; never instantiate a global Mem0 store. |

`main.py` (root) uses the **in-process** path inside `RunRuntime.execute`. There are no A2A entry points.

### State flow: `data/runs/<run_id>/run.sqlite3`

Shared contracts/lifecycle and `runtime/` (`core`, `store`, `execution`, `memory`, `providers`) own isolation behavior; do not duplicate storage logic in agents. Update specs/001-run-isolation requirements and acceptance before changing behavior; specs 002/003 define inherited hook/debate semantics, spec 005 defines persistent memory and spec 010 outcome-graded reflection memory.

Agents coordinate through their bound transactional `RunStore`:

1. Validate immutable `RunConfig`, exclusively allocate UUID storage and persist CREATED before model/MCP/memory construction. Start RUNNING inside the managed lifecycle.
2. Shared hooks load consistent snapshots and declared defaults. Host-bound round contexts reject foreign/stale state before prompts or memory lookup.
3. Python schedules opening/rebuttal/clarification with every participant. Stage a full quorum against the same prior-round snapshot, commit reports/history together, then store memory. Reset keys atomically, fence old generations and synthesize once after all rounds. Tool turns/retries never count as rounds.
4. Successful current results publish declared outputs/aliases with expected revisions and operation receipts. Memory follows commit; duplicate receipts never retry memory. An owned-agent failure remains fatal even if the SDK turns it into a tool error.
5. Drain work, close owned resources, export UTF-8 state/report, then commit artifact hashes and SUCCEEDED. JSON/manifest are derived; SQLite owns status. Propagate failures with run identity and batch nonzero status. Hard kills do not imply success or authorize resume.

`AGENT_SPECS` owns report keys and aliases. Runtime rendering uses those declarations; `utils/report.py` accepts an explicit snapshot and never reads a global file. Sessions live under `sessions/<agent_id>/<session_id>/` within the run. Preserve legacy data; no read fallback, import, migration or deletion. `JsonReportStore` remains only for isolated legacy-adapter tests.

### MCP servers (`mcp-servers/`)

Each MCP server is a uv workspace member built on FastMCP with a `models/` (pydantic params) + `services/` layout, and is started over stdio by the agents through `uv run [--env-file ...] mcp-servers/<name>/main.py`:

- market_analyst → `yfin-market-data-server`, `stockstats-market-data-server`
- fundamentals_analyst → `edgar-fundamentals-data-server`
- news_analyst → `gdelt-news-data-server`
- social_media_analyst → `reddit-news-data-server` (only `get_reddit_sentiment`)
- `mem0-server` is unused and rejects startup.

Register cleanup before acquisition; close only owned handles in reverse order, including partial starts/cancellation. MCP children get validated INVESTMENT_RUN_ID/INVESTMENT_CACHE_ROOT through their explicit environment. Use hashed cache keys and atomic replacement with bounded Windows read/write retries. Never route run state through parent globals.

### Study dataset (spec 006, in delivery)

[Spec 006](specs/006-time-cut-dataset/spec.md) and its [design](docs/designs/time-cut-dataset.md) are delivered through stacked PRs, and the code changes as each lands. `utils.extract_dataset capture` stores raw vendor responses once, and `build` writes frozen copies under `data/datasets/<dataset-id>/`. Study runs then read only those copies through the reserved `INVESTMENT_DATASET_DIR`, `INVESTMENT_DATASET_HASH`, `INVESTMENT_COPY_KEY`, `INVESTMENT_TICKER` and `INVESTMENT_CUTOFF` variables. `main.py` and the standalone examples require `--dataset-id` and `--dataset-hash`; `create_run` binds the (ticker, date) copy before allocating storage, records the dataset and cutoff, and commits `misses.json`. `main.py` runs each manifest ticker (or only those named with repeatable `--ticker`, so chains can run as parallel processes on one output root, which the first launch binds to its settings in `batch.sqlite3`) in `<output-root>/<ticker-key>/`, retries a failing date twice, then stops that chain, and resumes after the last consecutive succeeded date.

Reddit maintenance: `utils.purge_reddit` preserves legacy data. Finished runs are eligible by default; explicitly name a confirmed-stopped run with `--abandoned-run <run_id>` after a hard kill. Cleanup does not authorize resume or change run status.
