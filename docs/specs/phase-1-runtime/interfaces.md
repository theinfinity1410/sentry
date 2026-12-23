# Phase 1 interfaces

Use `sentry.runtime.contracts` across features. Each PR runs independently with
fakes for missing dependencies. Use lazy imports where integration requires them.

- R1 owns adapters and policy, including sanitizing events at adapter boundaries.
  R5 owns core trace/replay and adapter replay_exec.py. Coordinate via the event
  payload marker `[omitted]` and argument object `{"omitted": true}`.
  Only explicitly trusted deterministic fixtures may retain payloads.
- R2 supplies `runtime.config.load_config(path)` returning config with
  repositories and profiles mappings. Repository settings expose kind, root
  (Path or None for custom), exclude. Profiles expose allow, read_paths,
  max_calls (int), tool_limits (mapping, default empty), max_cost (optional).
  `runtime.registry.AgentRegistry.register(name, factory)` accepts zero-arg
  factories returning async functions taking an invoke callable and task string.
  `await registry.run(name, invoke, task)` returns the agent result.
- R3 supplies `runtime.dispatcher.Dispatcher(context, profile, tools, journal,
  *, timeout=10.0)` where tools is an iterable of Tool. Use Journal synchronously
  for decisions and terminal calls. Caller owns start_run and finish_run.
  `await dispatcher.invoke(tool_id, arguments)` returns Result. Enforce grants,
  repository path scopes and Tool.authorize before invocation. Unknown tool IDs
  must be summarized safely. Share root accounting across related dispatchers.
- R4 supplies `sentry.connectors.registry.RepositoryRegistry()` with built-in
  local, `register(kind, factory)` and `tools(config, profile)` returning Tool
  iterable. Factory accepts (settings, allowed_paths). Enforce exclusions and
  scope via Tool.authorize and inside connector. Read returns content, list
  entries, search matches. Include truncated bool. Supply MemoryRepository.
- R5 implements Journal on TraceWriter, plus TraceReader.list_runs() and
  list_calls(trace_id) returning lists of dictionaries. Run statuses running,
  completed, failed, cancelled, interrupted. Preserve legacy events schema
  and existing fixtures. No raw arguments, content or exceptions in Journal.
- Orchestrator owns lifecycle glue, cross-feature examples, exports and CI.
  Run IDs are UUIDs. Root equals trace for independent runs. Session and task
  identifiers are trusted opaque labels, never task text.
