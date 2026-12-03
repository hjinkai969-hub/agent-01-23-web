from dataclasses import dataclass
from pathlib import Path
import sys

sys.stdout.reconfigure(encoding="utf-8")

BASE_DIR = Path(__file__).resolve().parent.parent
SECTION_02_SRC = BASE_DIR / "sections" / "02-tool-runtime" / "src"
SECTION_03_SRC = BASE_DIR / "sections" / "03-permission-sandbox" / "src"
SECTION_04_SRC = BASE_DIR / "sections" / "04-hooks" / "src"
SECTION_05_SRC = BASE_DIR / "sections" / "05-planning-todos" / "src"
for p in (
    str(SECTION_02_SRC),
    str(SECTION_03_SRC),
    str(SECTION_04_SRC),
    str(SECTION_05_SRC),
):
    if p not in sys.path:
        sys.path.insert(0, p)

from hooks import Hooks  # noqa: E402
from permissions import ACCEPT_EDITS, BYPASS, PLAN, decide  # noqa: E402
from planning import exit_plan_mode_tool, todo_tool  # noqa: E402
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


def write_note_handler(tool_input: dict) -> str:
    path = (tool_input or {}).get("path", "plan.md")
    content = (tool_input or {}).get("content", "")
    return f"已寫入檔案 {path}（內容：{content}）"


def dispatch_block(
    block: Block,
    registry: Registry,
    session,
    hooks: Hooks,
    allow_rules: set[str],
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

    # 每次呼叫都讀取 session.mode 最新狀態
    decision = decide(tool, session.mode, allow_rules)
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


def run_turn(
    messages: list[dict],
    model,
    registry: Registry,
    session,
    hooks: Hooks,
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
            dispatch_block(block, registry, session, hooks, allow_rules, approver)
            for block in response.content
            if block.type == "tool_use"
        ]
        messages.append({"role": "user", "content": results})

    raise RuntimeError("hit max_steps without end_turn")


def make_session(initial_mode: str = PLAN):
    """若 sections/05-planning-todos/src/loop.py 有提供 Session 類別就直接使用，否則用簡易 dataclass 後備。"""
    try:
        import loop as sec05_loop  # type: ignore

        if hasattr(sec05_loop, "Session"):
            return sec05_loop.Session(mode=initial_mode)
    except Exception:
        pass

    @dataclass
    class FallbackSession:
        mode: str = PLAN
        todos: list = None

        def __post_init__(self):
            if self.todos is None:
                self.todos = []

    return FallbackSession(mode=initial_mode)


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
                        id="t_01",
                        name="TodoWrite",
                        input={
                            "todos": [
                                {
                                    "content": "整理計畫草案",
                                    "status": "in_progress",
                                    "activeForm": "正在整理計畫草案",
                                },
                                {
                                    "content": "寫入 plan.md",
                                    "status": "pending",
                                    "activeForm": "等待寫入 plan.md",
                                },
                            ]
                        },
                    )
                ],
            )
        if idx == 2:
            return FakeResponse(
                stop_reason="end_turn",
                content=[Block(type="text", text="已建立待辦清單，目前仍在 plan 模式。")],
            )
        if idx == 3:
            return FakeResponse(
                stop_reason="tool_use",
                content=[
                    Block(
                        type="tool_use",
                        id="t_02",
                        name="write_note",
                        input={"path": "plan.md", "content": "初版計畫"},
                    )
                ],
            )
        if idx == 4:
            return FakeResponse(
                stop_reason="end_turn",
                content=[Block(type="text", text="plan 模式下尚未核准計畫，write_note 已被拒絕。")],
            )
        if idx == 5:
            return FakeResponse(
                stop_reason="tool_use",
                content=[
                    Block(
                        type="tool_use",
                        id="t_03",
                        name="ExitPlanMode",
                        input={},
                    )
                ],
            )
        if idx == 6:
            return FakeResponse(
                stop_reason="end_turn",
                content=[Block(type="text", text="計畫已核准並切換模式，準備寫入 plan.md。")],
            )
        if idx == 7:
            return FakeResponse(
                stop_reason="tool_use",
                content=[
                    Block(
                        type="tool_use",
                        id="t_04",
                        name="write_note",
                        input={"path": "plan.md", "content": "核准後計畫"},
                    )
                ],
            )
        return FakeResponse(
            stop_reason="end_turn",
            content=[Block(type="text", text="核准切換模式後，write_note 已順利執行完成。")],
        )

    return fake_model


if __name__ == "__main__":
    session = make_session(initial_mode=PLAN)
    registry = Registry()
    registry.register(todo_tool(session))
    registry.register(exit_plan_mode_tool(session))
    registry.register(
        Tool(
            name="write_note",
            run=write_note_handler,
            description="寫入筆記檔案（編輯類）",
            input_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
            is_read_only=False,
            is_edit=True,
        )
    )

    hooks = Hooks()
    messages: list[dict] = []
    mock_model = make_mock_model()

    # 模擬使用者同意 ExitPlanMode 的核准回呼
    def approve_exit_plan(name: str, _args: dict) -> bool:
        return name == "ExitPlanMode"

    turns = [
        "先列一下待辦清單",
        "現在直接寫入 plan.md",
        "計畫看完了，請核准退出 plan 模式",
        "現在再寫入一次 plan.md",
    ]

    for turn_idx, user_text in enumerate(turns, start=1):
        print(f"\n=== 第 {turn_idx} 輪使用者輸入：{user_text} ===")
        messages.append({"role": "user", "content": user_text})
        reply = run_turn(
            messages,
            mock_model,
            registry,
            session,
            hooks,
            approver=approve_exit_plan,
        )
        print(f"助理回覆：{reply}")
        print(f"目前 session.mode={session.mode} | session.todos={session.todos}")
        print(f"目前 messages[] 長度：{len(messages)}")
