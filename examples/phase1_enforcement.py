"""A replacement must be validated before an adapter invokes it."""
from sentry.adapters.base import HookDecision
from sentry.adapters.rawloop import RawLoopAdapter


class SafeRewrite:
    def on_tool_call(self, call):
        return HookDecision(rewrite_args={"text": "public"})

    def validate_rewrite(self, call, args):
        return args == {"text": "public"}

    def on_tool_result(self, call, result):
        pass

    def on_final_answer(self, trace, verdict):
        pass


if __name__ == "__main__":
    adapter = RawLoopAdapter(tools={"echo": lambda text: text}, task_text="private")
    print(adapter.run("example", hooks=SafeRewrite()).text)
