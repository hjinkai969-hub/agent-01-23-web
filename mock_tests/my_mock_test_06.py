from dataclasses import dataclass, field
from pathlib import Path
import sys

sys.stdout.reconfigure(encoding="utf-8")

BASE_DIR = Path(__file__).resolve().parent.parent
SECTION_02_SRC = BASE_DIR / "sections" / "02-tool-runtime" / "src"
SECTION_03_SRC = BASE_DIR / "sections" / "03-permission-sandbox" / "src"
SECTION_04_SRC = BASE_DIR / "sections" / "04-hooks" / "src"
SECTION_05_SRC = BASE_DIR / "sections" / "05-planning-todos" / "src"
SECTION_06_SRC = BASE_DIR / "sections" / "06-subagents" / "src"
for p in (
    str(SECTION_02_SRC),
    str(SECTION_03_SRC),
    str(SECTION_04_SRC),
    str(SECTION_05_SRC),
    str(SECTION_06_SRC),
):
    if p not in sys.path:
        sys.path.insert(0, p)

from hooks import Hooks  # noqa: E402
from permissions import BYPASS, PLAN, decide  # noqa: E402
import subagents as sec06_subagents  # noqa: E402
from subagents import agent_tool  # noqa: E402
from tools import Registry, Tool  # noqa: E402


@dataclass
class Block:
    type: str
    id: str = ""
    name: str = ""
    input: dict | None = None
    text: str = ""


@dataclass
class FakeResponse:
    stop_reason: str
    content: list[Block]


@dataclass
class SimSession:
    mode: str = BYPASS
    allow_rules: set[str] = field(default_factory=set)
    todos: list = field(default_factory=list)


def final_text(response: FakeResponse) -> str:
    return "".join(b.text for b in response.content if b.type == "text")


def count_items_handler(tool_input: dict) -> str:
    items = (tool_input or {}).get("items", [])
    return f"共清點 {len(items)} 筆項目：{', '.join(str(x) for x in items)}"


def dispatch_block(
    block: Block,
    registry: Registry,
    session: SimSession,
    hooks: Hooks,
    approver,
) -> dict:
    tool = registry.get(block.name)
    if tool is None:
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "is_error": True,
            "content": f"Error: unknown tool '{block.name}'",
        }

    args = dict(block.input or {})
    blocked, args, msg = hooks.fire_pre(block.name, args)
    if blocked:
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "is_error": True,
            "content": msg or f"{block.name} blocked by PreToolUse hook",
        }

    decision = decide(tool, session.mode, session.allow_rules)
    if decision == "deny":
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "is_error": True,
            "content": f"{block.name} not allowed in {session.mode} mode",
        }
    if decision == "ask" and not approver(block.name, args):
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "is_error": True,
            "content": f"{block.name} denied by user",
        }

    try:
        output = str(tool.run(args))
        hooks.fire_post(block.name, args, output)
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "content": output,
        }
    except Exception as exc:
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "is_error": True,
            "content": f"Error running tool '{block.name}': {exc}",
        }


def make_run_turn(registry: Registry, session: SimSession, hooks: Hooks, approver=None):
    approver = approver or (lambda _name, _inp: True)

    def run_turn(
        messages: list[dict],
        model,
        active_registry: Registry | None = None,
        active_session=None,
        max_steps: int = 10,
    ) -> str:
        reg = active_registry or registry
        sess = active_session or session
        for _ in range(max_steps):
            response = model(messages)
            messages.append({"role": "assistant", "content": response.content})
            if response.stop_reason != "tool_use":
                return final_text(response)
            results = [
                dispatch_block(block, reg, sess, hooks, approver)
                for block in response.content
                if block.type == "tool_use"
            ]
            messages.append({"role": "user", "content": results})
        raise RuntimeError("hit max_steps without end_turn")

    return run_turn


def make_shared_model(child_transcripts: list[list[dict]]):
    parent_calls = {"n": 0}
    child_calls = {"n": 0}

    def model(messages: list[dict]) -> FakeResponse:
        first_user = messages[0]["content"] if messages else ""
        if isinstance(first_user, str) and first_user.startswith("[子任務]"):
            child_calls["n"] += 1
            if child_calls["n"] == 1:
                return FakeResponse(
                    stop_reason="tool_use",
                    content=[
                        Block(
                            type="tool_use",
                            id="child_t1",
                            name="count_items",
                            input={"items": ["A1", "B2", "C3"]},
                        )
                    ],
                )
            child_transcripts.append(list(messages))
            return FakeResponse(
                stop_reason="end_turn",
                content=[Block(type="text", text="子代理已完成清點：共 3 筆（A1、B2、C3）。")],
            )

        parent_calls["n"] += 1
        if parent_calls["n"] == 1:
            return FakeResponse(
                stop_reason="tool_use",
                content=[
                    Block(
                        type="tool_use",
                        id="parent_t1",
                        name="Agent",
                        input={"description": "[子任務] 幫我清點 A1、B2、C3 並回報數量"},
                    )
                ],
            )
        return FakeResponse(
            stop_reason="end_turn",
            content=[Block(type="text", text="主代理收到子代理結論：共 3 筆，主對話保持精簡。")],
        )

    return model


if __name__ == "__main__":
    parent_session = SimSession(mode=BYPASS)
    hooks = Hooks()

    child_registry = Registry()
    child_registry.register(
        Tool(
            name="count_items",
            run=count_items_handler,
            description="清點項目清單",
            input_schema={"type": "object", "properties": {"items": {"type": "array"}}},
            is_read_only=True,
            is_concurrency_safe=True,
        )
    )

    parent_registry = Registry()
    child_transcripts: list[list[dict]] = []
    shared_model = make_shared_model(child_transcripts)
    parent_run_turn = make_run_turn(parent_registry, parent_session, hooks)

    def child_run_turn(
        msgs: list[dict],
        mdl,
        reg: Registry,
        sess: SimSession,
        max_steps: int = 10,
    ) -> str:
        for _ in range(max_steps):
            resp = mdl(msgs)
            msgs.append({"role": "assistant", "content": resp.content})
            if resp.stop_reason != "tool_use":
                return final_text(resp)
            res_list = [
                dispatch_block(b, reg, sess, hooks, lambda _n, _a: True)
                for b in resp.content
                if b.type == "tool_use"
            ]
            msgs.append({"role": "user", "content": res_list})
        raise RuntimeError("child hit max_steps")

    sec06_subagents.run_turn = child_run_turn
    parent_registry.register(agent_tool(shared_model, child_registry, parent_session))

    messages: list[dict] = [{"role": "user", "content": "請委派子代理清點清單"}]
    reply = parent_run_turn(messages, shared_model)

    print(f"父層最終回覆：{reply}")
    print(f"父層 messages[] 長度：{len(messages)}")
    for i, m in enumerate(messages):
        print(f"  [父 {i}] role={m['role']} | content={m['content']}")

    print(f"\n子層獨立逐字稿筆數：{len(child_transcripts[0]) if child_transcripts else 0}")
    for j, cm in enumerate(child_transcripts[0] if child_transcripts else []):
        print(f"  [子 {j}] role={cm['role']} | content={cm['content']}")
