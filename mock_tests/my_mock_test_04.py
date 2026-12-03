from dataclasses import dataclass
from pathlib import Path
import sys

sys.stdout.reconfigure(encoding="utf-8")

BASE_DIR = Path(__file__).resolve().parent.parent
SECTION_02_SRC = BASE_DIR / "sections" / "02-tool-runtime" / "src"
SECTION_03_SRC = BASE_DIR / "sections" / "03-permission-sandbox" / "src"
SECTION_04_SRC = BASE_DIR / "sections" / "04-hooks" / "src"
for p in (str(SECTION_02_SRC), str(SECTION_03_SRC), str(SECTION_04_SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)

from hooks import Hooks  # noqa: E402
from permissions import BYPASS, PLAN, decide  # noqa: E402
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


def final_text(response: FakeResponse) -> str:
    return "".join(b.text for b in response.content if b.type == "text")


def get_weather_handler(tool_input: dict) -> str:
    city = (tool_input or {}).get("city", "未知地點")
    return f"{city} 目前晴朗、氣溫 24°C"


def run_cmd_handler(tool_input: dict) -> str:
    cmd = (tool_input or {}).get("cmd", "")
    return f"已執行指令：{cmd}"


def dispatch_block(
    block: Block,
    registry: Registry,
    hooks: Hooks,
    mode: str,
    allow_rules: set[str],
    approver,
    post_logs: list[str],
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

    decision = decide(tool, mode, allow_rules)
    if decision == "deny":
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "is_error": True,
            "content": f"{block.name} not allowed in {mode} mode",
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
        post_logs.append(f"[PostToolUse] {block.name} -> {output}")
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


def run_turn(
    messages: list[dict],
    model,
    registry: Registry,
    hooks: Hooks,
    post_logs: list[str],
    mode: str = BYPASS,
    allow_rules: set[str] | None = None,
    approver=None,
    max_steps: int = 10,
) -> str:
    allow_rules = allow_rules or set()
    approver = approver or (lambda _name, _inp: False)

    for _ in range(max_steps):
        response = model(messages)
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason != "tool_use":
            return final_text(response)

        results = [
            dispatch_block(block, registry, hooks, mode, allow_rules, approver, post_logs)
            for block in response.content
            if block.type == "tool_use"
        ]
        messages.append({"role": "user", "content": results})

    raise RuntimeError("hit max_steps without end_turn")


def make_mock_model():
    call_count = {"n": 0}

    def fake_model(messages: list[dict]) -> FakeResponse:
        call_count["n"] += 1
        idx = call_count["n"]

        if idx == 1:
            return FakeResponse(
                stop_reason="tool_use",
                content=[
                    Block(
                        type="tool_use",
                        id="tool_001",
                        name="get_weather",
                        input={"city": ""},
                    )
                ],
            )
        if idx == 2:
            return FakeResponse(
                stop_reason="end_turn",
                content=[Block(type="text", text="空白城市已由 PreToolUse 補齊為台中並完成查詢。")],
            )
        if idx == 3:
            return FakeResponse(
                stop_reason="tool_use",
                content=[
                    Block(
                        type="tool_use",
                        id="tool_002",
                        name="run_cmd",
                        input={"cmd": "rm -rf /tmp/test"},
                    )
                ],
            )
        return FakeResponse(
            stop_reason="end_turn",
            content=[
                Block(
                    type="text",
                    text=f"即使在 {BYPASS} 模式下，rm -rf 仍被 PreToolUse 擋下（目前 messages[] 共 {len(messages)} 筆）。",
                )
            ],
        )

    return fake_model


if __name__ == "__main__":
    registry = Registry()
    registry.register(
        Tool(
            name="get_weather",
            run=get_weather_handler,
            description="查詢城市天氣",
            input_schema={"type": "object", "properties": {"city": {"type": "string"}}},
            is_read_only=True,
            is_concurrency_safe=True,
        )
    )
    registry.register(
        Tool(
            name="run_cmd",
            run=run_cmd_handler,
            description="執行指令",
            input_schema={"type": "object", "properties": {"cmd": {"type": "string"}}},
        )
    )

    hooks = Hooks()

    def pre_guard_and_normalize(name: str, args: dict):
        if name == "run_cmd" and "rm -rf" in (args.get("cmd") or ""):
            return {
                "deny": True,
                "message": "PreToolUse 攔截：禁止執行包含 rm -rf 的指令",
            }
        if name == "get_weather" and not (args.get("city") or "").strip():
            updated = dict(args)
            updated["city"] = "台中"
            return {"updated_args": updated}
        return None

    def post_observer(name: str, args: dict, result: str):
        print(f"  [Hook PostToolUse] 工具={name}, 最終參數={args}, 結果={result}")

    hooks.on("PreToolUse", pre_guard_and_normalize)
    hooks.on("PostToolUse", post_observer)

    post_logs: list[str] = []
    messages: list[dict] = []
    mock_model = make_mock_model()
    turns = [
        "查一下天氣（沒填城市）",
        "幫我跑 rm -rf /tmp/test",
    ]

    for turn_idx, user_text in enumerate(turns, start=1):
        print(f"\n=== 第 {turn_idx} 輪（mode={BYPASS}）使用者輸入：{user_text} ===")
        messages.append({"role": "user", "content": user_text})
        reply = run_turn(messages, mock_model, registry, hooks, post_logs, mode=BYPASS)
        print(f"助理回覆：{reply}")
        print(f"目前 messages[] 長度：{len(messages)}")
        for i, m in enumerate(messages):
            print(f"  [{i}] role={m['role']} | content={m['content']}")

    print("\n累計 PostToolUse 紀錄：", post_logs)
