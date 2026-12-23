# Framework adapter compatibility

These integrations gate only the paths described below. The native APIs and
versions listed were exercised locally with tool invocations, not authenticated
end-to-end model runs. The application is responsible for configuring every
framework tool and invoking finalization in a `finally` block.

| Framework | Version exercised | Coverage and limitations |
| --- | --- | --- |
| LangGraph | 1.3.6 | `LangGraphAdapter` compiles a graph with policy, tool and final nodes. The echo model and first registered tool are used; this is not a general model-driven graph adapter. Requires the optional `langgraph` dependency. |
| Claude Agent SDK | 0.2.204 | `ClaudeSdkHookBridge.matchers()` installs pre-call and post-call hooks; it never executes provider tools. Hook callbacks were exercised with real SDK matchers and a simulated provider. Provider execution, cancellation, and hook behavior have not been verified in a live SDK run. Applications must install the matchers in options and call `finish` in `finally`. The legacy `ClaudeSdkAdapter` is a fake-client protocol and is not an enforcement boundary for provider-managed tools. |
| CrewAI | 1.15.54 | `FrameworkToolBridge.crewai()` registers a guarded native tool. Only wrapped tools are gated; built-in and separately registered tools bypass the bridge. The application must finalize explicitly. |
| AutoGen | autogen-core 0.7.5 | `FrameworkToolBridge.autogen()` registers a guarded native `FunctionTool`; other tools bypass it. The application must finalize explicitly. |
| OpenAI Agents SDK | 0.29.0 | `FrameworkToolBridge.openai()` registers a guarded native function tool; hosted tools and other registrations bypass it. The application must finalize explicitly. |

Framework tool calls are tested directly rather than through a live agent.
Rewrites require the hook's `validate_rewrite` method. A cancellation can leave
an approved tool without a post-result event. The bridge does not itself manage
agent lifetime, tools created outside the bridge, or framework-native budgets.
Budget decisions must be supplied by the runtime hooks. Tool signatures must
use named, non-variadic parameters.

CrewAI 1.15.54 installed `openai` 2.54.0 in the test environment, whereas
OpenAI Agents SDK 0.29.0 required an API available in `openai` 3.76.1 to import.
These versions were tested in separate environments.

Install one extra per virtual environment with `pip install "sentry-labs[langgraph]"`,
substituting `claude`, `crewai`, `autogen`, or `openai-agents` as needed. CrewAI
and OpenAI Agents require newer MCP versions than the gateway pin. CrewAI
also conflicts with the benchmark extra. Run these in separate processes.
Core imports do not load any framework. To roll back, stop registering
the tools or hooks, then redeploy without that extra. All five integrations
are experimental. No authenticated provider runs were performed.
