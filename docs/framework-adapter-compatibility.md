# Framework adapter compatibility

E2 framework integrations are not yet verified for production use.

| Framework | Current status | Enforcement and lifecycle limitations |
| --- | --- | --- |
| LangGraph | Existing adapter is a stub; no supported version established. | It does not execute a LangGraph graph. |
| Claude Agent SDK | Existing adapter uses a synchronous fake-client protocol; no supported SDK version established. | Observed tool-use messages do not prove pre-execution interception. Provider-managed tools may already have run; the adapter's local invocation can duplicate execution. Cancellation and finalization are not verified against the SDK. |
| CrewAI | No adapter or supported version established. | Enforcement, native bypasses and lifecycle behavior are unverified. |
| AutoGen | No adapter or supported version established. | Enforcement, native bypasses and lifecycle behavior are unverified. |
| OpenAI Agents SDK | No adapter or supported version established. | Enforcement, native bypasses and lifecycle behavior are unverified. |

Do not rely on these adapters to enforce policy on provider-managed tools until the corresponding pre-execution interception and parity tests pass against a documented SDK version. Existing `claude` and `langgraph` packaging extras do not establish compatibility; the other frameworks need optional dependencies when implemented.
