from dataclasses import dataclass, field
from pathlib import Path
import shutil
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8")

BASE_DIR = Path(__file__).resolve().parent.parent
SECTION_02_SRC = BASE_DIR / "sections" / "02-tool-runtime" / "src"
SECTION_03_SRC = BASE_DIR / "sections" / "03-permission-sandbox" / "src"
SECTION_04_SRC = BASE_DIR / "sections" / "04-hooks" / "src"
SECTION_07_SRC = BASE_DIR / "sections" / "07-skills" / "src"
for p in (
    str(SECTION_02_SRC),
    str(SECTION_03_SRC),
    str(SECTION_04_SRC),
    str(SECTION_07_SRC),
):
    if p not in sys.path:
        sys.path.insert(0, p)

from hooks import Hooks  # noqa: E402
from permissions import BYPASS, decide  # noqa: E402
from skills import catalog_prompt, load_skills, record_use, stale_skills, write_skill  # noqa: E402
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


def final_text(response: FakeResponse) -> str:
    return "".join(b.text for b in response.content if b.type == "text")


def make_scoped_read_tool(skills_dir: Path) -> Tool:
    base = skills_dir.resolve()

    def read_handler(tool_input: dict) -> str:
        rel_path = (tool_input or {}).get("path", "")
        target = (base / rel_path).resolve()
        if not target.is_relative_to(base):
            raise ValueError(f"path '{rel_path}' escapes skills directory")
        if not target.exists():
            raise FileNotFoundError(f"file '{rel_path}' not found")
        if target.name == "SKILL.md":
            record_use(base, target.parent.name, now=1_700_000_000.0)
        return target.read_text(encoding="utf-8")

    return Tool(
        name="Read",
        run=read_handler,
        description="讀取技能目錄內的檔案",
        input_schema={"type": "object", "properties": {"path": {"type": "string"}}},
        is_read_only=True,
        is_concurrency_safe=True,
    )


def make_write_skill_tool(skills_dir: Path) -> Tool:
    def write_skill_handler(tool_input: dict) -> str:
        inp = tool_input or {}
        path = write_skill(
            skills_dir,
            inp["name"],
            inp["description"],
            inp["body"],
        )
        return f"已建立技能：{path.parent.name}/SKILL.md"

    return Tool(
        name="WriteSkill",
        run=write_skill_handler,
        description="寫入新技能到技能目錄",
        input_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "description": {"type": "string"},
                "body": {"type": "string"},
            },
        },
        is_read_only=False,
        is_concurrency_safe=False,
    )


def dispatch_block(block: Block, registry: Registry, session: SimSession, hooks: Hooks) -> dict:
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


def run_turn(messages: list[dict], model, registry: Registry, session: SimSession, hooks: Hooks, max_steps: int = 10) -> str:
    for _ in range(max_steps):
        response = model(messages)
        messages.append({"role": "assistant", "content": response.content})
        if response.stop_reason != "tool_use":
            return final_text(response)
        results = [
            dispatch_block(block, registry, session, hooks)
            for block in response.content
            if block.type == "tool_use"
        ]
        messages.append({"role": "user", "content": results})
    raise RuntimeError("hit max_steps without end_turn")


def make_model():
    step = {"n": 0}

    def model(_messages: list[dict]) -> FakeResponse:
        step["n"] += 1
        if step["n"] == 1:
            return FakeResponse(
                stop_reason="tool_use",
                content=[
                    Block(
                        type="tool_use",
                        id="t1",
                        name="Read",
                        input={"path": "pdf-fill/SKILL.md"},
                    )
                ],
            )
        if step["n"] == 2:
            return FakeResponse(
                stop_reason="tool_use",
                content=[
                    Block(
                        type="tool_use",
                        id="t2",
                        name="Read",
                        input={"path": "../README.md"},
                    )
                ],
            )
        if step["n"] == 3:
            return FakeResponse(
                stop_reason="tool_use",
                content=[
                    Block(
                        type="tool_use",
                        id="t3",
                        name="WriteSkill",
                        input={
                            "name": "mock-audit",
                            "description": "Use when auditing mock skill store growth and usage tracking.",
                            "body": "# Mock Audit\n1. Check catalog.\n2. Verify usage.",
                        },
                    )
                ],
            )
        return FakeResponse(
            stop_reason="end_turn",
            content=[Block(type="text", text="已完成技能讀取、越界攔截與新技能寫入驗證。")],
        )

    return model


if __name__ == "__main__":
    source_skills_dir = SECTION_07_SRC / "skills"
    tmp_dir = Path(tempfile.mkdtemp(prefix="sec07_mock_"))
    try:
        work_skills_dir = tmp_dir / "skills"
        shutil.copytree(source_skills_dir, work_skills_dir)

        skills = load_skills(work_skills_dir)
        sys_prompt = catalog_prompt(skills, work_skills_dir)
        print("=== L1 系統提示詞目錄 ===")
        print(sys_prompt)

        session = SimSession(mode=BYPASS)
        hooks = Hooks()
        registry = Registry()
        registry.register(make_scoped_read_tool(work_skills_dir))
        registry.register(make_write_skill_tool(work_skills_dir))

        messages: list[dict] = [{"role": "user", "content": "請讀取 pdf-fill 技能、測試越界路徑，並建立 mock-audit 技能"}]
        reply = run_turn(messages, make_model(), registry, session, hooks)

        reloaded_skills = load_skills(work_skills_dir)
        usage_path = work_skills_dir / ".usage.json"
        stale = stale_skills(
            work_skills_dir,
            reloaded_skills,
            now=1_700_000_000.0 + 60 * 60 * 24 * 60,
            stale_after=60 * 60 * 24 * 30,
        )

        print(f"\n最終回覆：{reply}")
        print(f"越界工具結果：{messages[4]['content'][0]}")
        print(f"重新掃描後技能數：{len(reloaded_skills)} -> {[s.name for s in reloaded_skills]}")
        print(f".usage.json 內容：{usage_path.read_text(encoding='utf-8') if usage_path.exists() else '{}'}")
        print(f"逾 30 天未再使用的技能：{stale}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
