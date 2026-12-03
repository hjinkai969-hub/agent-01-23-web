from __future__ import annotations

import contextlib
import copy
from dataclasses import dataclass, field
import importlib.util
import inspect
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import ModuleType
from typing import Any, Callable

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_STATE_DIR = Path(os.environ.get("AGENT_STATE_DIR", str(BASE_DIR / ".agent_state")))
MAX_HISTORY_MESSAGES = 20


@contextlib.contextmanager
def _prioritized_sys_path(priority_dirs: list[Path]):
    original_path = list(sys.path)
    priority_strs = [str(d) for d in priority_dirs if d.exists()]
    filtered = [p for p in original_path if p not in set(priority_strs)]
    sys.path = priority_strs + filtered
    try:
        yield
    finally:
        sys.path = original_path


def _find_section_src(prefix: str) -> Path | None:
    matches = sorted((BASE_DIR / "sections").glob(f"{prefix}-*/src"))
    return matches[0] if matches else None


def load_section_module(
    prefix: str,
    filename: str,
    alias: str,
    extra_dirs: list[Path] | None = None,
) -> ModuleType | None:
    matches = sorted((BASE_DIR / "sections").glob(f"{prefix}-*/src/{filename}"))
    if not matches:
        return None
    if alias in sys.modules:
        return sys.modules[alias]
    target = matches[0]
    spec = importlib.util.spec_from_file_location(alias, str(target))
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod

    dirs: list[Path] = [target.parent]
    if extra_dirs:
        dirs.extend(extra_dirs)
    sec02_src = _find_section_src("02")
    if sec02_src and sec02_src not in dirs:
        dirs.append(sec02_src)

    with _prioritized_sys_path(dirs):
        spec.loader.exec_module(mod)
    return mod


def _build_tool_instance(
    tool_cls: type,
    name: str,
    description: str,
    handler: Callable[[dict[str, Any]], Any],
    parameters: dict[str, Any],
) -> Any:
    if not callable(handler):
        raise TypeError(f"工具 '{name}' 的 handler 必須是可呼叫物件")

    sig = inspect.signature(tool_cls)
    params = sig.parameters
    accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())

    kw_candidates: dict[str, Any] = {}
    if "name" in params or accepts_kwargs:
        kw_candidates["name"] = name
    if "description" in params or accepts_kwargs:
        kw_candidates["description"] = description
    if "parameters" in params:
        kw_candidates["parameters"] = parameters
    elif "input_schema" in params:
        kw_candidates["input_schema"] = parameters
    elif "schema" in params:
        kw_candidates["schema"] = parameters

    for fn_field in ("handler", "fn", "func", "run", "callback", "execute"):
        if fn_field in params:
            kw_candidates[fn_field] = handler
            break

    required_names = {
        k
        for k, p in params.items()
        if p.default is inspect.Parameter.empty
        and p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    }
    if required_names.issubset(kw_candidates.keys()) and kw_candidates:
        return tool_cls(**kw_candidates)

    for pos_args in (
        (name, description, parameters, handler),
        (name, description, handler),
        (name, handler, description),
    ):
        try:
            inst = tool_cls(*pos_args)
            if callable(getattr(inst, "run", None)):
                return inst
        except TypeError:
            continue

    raise TypeError(f"無法依簽章 {sig} 建立工具 '{name}'")


def _extract_cost(tracker: Any) -> Any:
    if tracker is None:
        return None
    for attr in ("total_cost", "total_usd", "total", "cost", "total_cents"):
        if hasattr(tracker, attr):
            val = getattr(tracker, attr)
            if not callable(val):
                return val
            try:
                return val()
            except TypeError:
                continue
    for seq_attr in ("records", "entries", "calls", "items", "events", "usage"):
        items = getattr(tracker, seq_attr, None)
        if isinstance(items, list) and items:
            total = 0.0
            found = False
            for item in items:
                if isinstance(item, dict) and "cost" in item:
                    total += float(item["cost"])
                    found = True
                elif hasattr(item, "cost"):
                    total += float(getattr(item, "cost"))
                    found = True
            if found:
                return round(total, 8)
    for attr, val in vars(tracker).items():
        if "cost" in attr.lower() and isinstance(val, (int, float)):
            return val
    return None


@dataclass
class SessionConfig:
    mode: str = "bypass"
    allow_rules: set[str] = field(default_factory=set)
    cwd: Path = BASE_DIR


class AgentRuntime:
    """整合 02–23 模組的完整 Agent 執行器（單檔入口）。"""

    def __init__(self, session: SessionConfig | None = None, state_dir: Path | None = None) -> None:
        self.session = session or SessionConfig()
        self.state_dir = state_dir or DEFAULT_STATE_DIR
        self.state_dir.mkdir(parents=True, exist_ok=True)

        self.tools_mod = load_section_module("02", "tools.py", "app_ch02_tools")
        self.perm_mod = load_section_module("03", "permissions.py", "app_ch03_permissions")
        self.hooks_mod = load_section_module("04", "hooks.py", "app_ch04_hooks")
        self.ctx_mod = load_section_module("08", "context.py", "app_ch08_context")
        self.mem_mod = load_section_module("09", "memory.py", "app_ch09_memory")
        self.prompt_mod = load_section_module("10", "prompt.py", "app_ch10_prompt")
        self.retry_mod = load_section_module("11", "recovery.py", "app_ch11_recovery")
        self.tasks_mod = load_section_module("12", "tasks.py", "app_ch12_tasks")

        self.tel_mod = load_section_module("20", "telemetry.py", "app_ch20_telemetry")
        self.verify_mod = load_section_module("21", "verify.py", "app_ch21_verify")
        self.decide_mod = load_section_module("22", "decide.py", "app_ch22_decide")
        self.graph_mod = load_section_module("22", "graph.py", "app_ch22_graph")
        self.eval_mod = load_section_module("23", "evaluation.py", "app_ch23_evaluation")

        self.registry = self.tools_mod.Registry() if self.tools_mod and hasattr(self.tools_mod, "Registry") else None
        self.hooks = self.hooks_mod.Hooks() if self.hooks_mod and hasattr(self.hooks_mod, "Hooks") else None
        self.audit_log: list[str] = []
        self.conversation_history: list[dict[str, Any]] = []

        self.telemetry = self.tel_mod.Telemetry() if self.tel_mod and hasattr(self.tel_mod, "Telemetry") else None
        self.cost_tracker = (
            self.tel_mod.CostTracker() if self.tel_mod and hasattr(self.tel_mod, "CostTracker") else None
        )
        self.events: list[tuple[str, dict[str, Any]]] = []
        if self.telemetry is not None and hasattr(self.telemetry, "attach"):
            self.telemetry.attach(lambda name, meta: self.events.append((name, meta)))

        self.task_dir = self.state_dir / "tasks"
        self.task_dir.mkdir(parents=True, exist_ok=True)
        self.task_store = (
            self.tasks_mod.TaskStore(self.task_dir)
            if self.tasks_mod and hasattr(self.tasks_mod, "TaskStore")
            else None
        )
        self.mem_store = self._init_memory_store()

        self._initial_snapshot: dict[str, Any] = {
            "mode": self.session.mode,
            "allow_rules": set(self.session.allow_rules),
            "cwd": str(self.session.cwd),
        }

        if self.hooks is not None and hasattr(self.hooks, "on_post"):
            self.hooks.on_post(
                lambda name, _args, output: self.audit_log.append(f"post:{name} -> {str(output)[:60]}")
            )

    def _init_memory_store(self) -> Any:
        if not self.mem_mod:
            return None
        store_cls = getattr(self.mem_mod, "Store", None) or getattr(self.mem_mod, "MemoryStore", None)
        if store_cls is None:
            return None
        mem_root = self.state_dir / "memories"
        mem_root.mkdir(parents=True, exist_ok=True)
        db_path = self.state_dir / "sessions.db"
        try:
            return store_cls(root=mem_root, db=db_path, session_id="agent-app-main", extractor=None)
        except TypeError:
            try:
                return store_cls(mem_root)
            except TypeError:
                return None

    def _append_history(self, role: str, content: str) -> None:
        self.conversation_history.append({"role": role, "content": content})
        if len(self.conversation_history) > MAX_HISTORY_MESSAGES:
            self.conversation_history = self.conversation_history[-MAX_HISTORY_MESSAGES:]

    def reset_session_config(self) -> None:
        snap = copy.deepcopy(self._initial_snapshot)
        self.session.mode = snap["mode"]
        self.session.allow_rules = set(snap["allow_rules"])
        self.session.cwd = Path(snap["cwd"])
        self.audit_log.clear()
        self.events.clear()
        self.conversation_history.clear()

    def register_tool(
        self,
        name: str,
        description: str,
        handler: Callable[[dict[str, Any]], Any],
        parameters: dict[str, Any] | None = None,
    ) -> None:
        if self.registry is None or self.tools_mod is None or not hasattr(self.tools_mod, "Tool"):
            return
        tool = _build_tool_instance(
            self.tools_mod.Tool,
            name=name,
            description=description,
            handler=handler,
            parameters=parameters or {"type": "object", "properties": {}},
        )
        self.registry.register(tool)

    def build_system_prompt(self) -> str:
        tool_names = list(getattr(self.registry, "_tools", {}).keys()) if self.registry is not None else []
        if not self.prompt_mod or not hasattr(self.prompt_mod, "assemble"):
            return f"cwd={self.session.cwd.as_posix()} | tools={tool_names}"
        Section = self.prompt_mod.Section
        static = self.prompt_mod.static
        sections = [
            static("role", "You are a modular AI agent built from sections 01-23."),
            Section("env", lambda s: f"cwd={s['cwd']}"),
            Section("tools", lambda s: f"tools={', '.join(s['tools'])}" if s.get("tools") else None),
        ]
        return self.prompt_mod.assemble(
            sections,
            {"cwd": self.session.cwd.as_posix(), "tools": tool_names},
        )

    def dispatch_tool(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        tool = self.registry.get(name) if self.registry is not None else None
        if tool is None:
            return {"ok": False, "error": f"unknown tool '{name}'"}

        call_args = dict(args or {})
        if self.hooks is not None and hasattr(self.hooks, "fire_pre"):
            blocked, call_args, msg = self.hooks.fire_pre(name, call_args)
            if blocked:
                reason = msg or f"blocked by pre hook: {name}"
                self.audit_log.append(f"pre_blocked:{name}:{reason}")
                return {"ok": False, "error": reason}

        if self.perm_mod is not None and hasattr(self.perm_mod, "decide"):
            mode = (
                getattr(self.perm_mod, "BYPASS", self.session.mode)
                if self.session.mode == "bypass"
                else self.session.mode
            )
            decision = self.perm_mod.decide(tool, mode, self.session.allow_rules)
            if decision == "deny":
                reason = f"permission denied for '{name}' in mode '{mode}'"
                self.audit_log.append(f"perm_denied:{name}")
                return {"ok": False, "error": reason}

        try:
            raw_result = tool.run(call_args)
            output = str(raw_result)
            if self.hooks is not None and hasattr(self.hooks, "fire_post"):
                self.hooks.fire_post(name, call_args, output)
            return {"ok": True, "output": output}
        except Exception as exc:  # noqa: BLE001
            err = f"tool '{name}' failed: {exc}"
            self.audit_log.append(f"error:{err}")
            return {"ok": False, "error": err}

    def run_turn(self, user_text: str, model_fn: Callable[[list[dict[str, Any]], str], str]) -> str:
        prompt_text = user_text
        if self.mem_store is not None and hasattr(self.mem_store, "recall"):
            recalled = self.mem_store.recall(user_text)
            if recalled:
                prompt_text = f"<system-reminder>\n{recalled}\n</system-reminder>\n\n{user_text}"

        messages: list[dict[str, Any]] = [
            {"role": m["role"], "content": m["content"]}
            for m in self.conversation_history
            if m.get("role") in ("user", "assistant") and m.get("content") is not None
        ]
        messages.append({"role": "user", "content": prompt_text})

        if self.ctx_mod and hasattr(self.ctx_mod, "manage"):
            messages = self.ctx_mod.manage(messages)

        system_prompt = self.build_system_prompt()

        def _call_model() -> str:
            return model_fn(messages, system_prompt)

        if self.retry_mod and hasattr(self.retry_mod, "with_retry"):
            reply = self.retry_mod.with_retry(_call_model, sleep=lambda _d: None)
        else:
            reply = _call_model()

        reply_str = str(reply)
        self._append_history("user", user_text)
        self._append_history("assistant", reply_str)

        turn_pair = [
            {"role": "user", "content": prompt_text},
            {"role": "assistant", "content": reply_str},
        ]
        if self.mem_store is not None and hasattr(self.mem_store, "write"):
            self.mem_store.write(turn_pair)
        return reply_str

    def run_governed_pipeline(
        self,
        user_text: str,
        model_fn: Callable[[list[dict[str, Any]], str], str],
        *,
        risk_p: float = 0.05,
        conf: float = 0.95,
        verify_budget: int = 2,
    ) -> dict[str, Any]:
        self.events.clear()

        def _gate_node(state: dict[str, Any]) -> dict[str, Any]:
            if self.decide_mod and hasattr(self.decide_mod, "route"):
                decision = self.decide_mod.route(state["risk_p"], state["conf"])
            else:
                decision = "allow"
            if self.telemetry and hasattr(self.telemetry, "emit"):
                self.telemetry.emit("gate", decision=decision)
            return {"gate": decision}

        def _verify_node(state: dict[str, Any]) -> dict[str, Any]:
            if state.get("gate") != "allow":
                return {"verify_ok": False, "reply": None}

            attempt = {"n": 0}

            def _worker(_task: str) -> str:
                attempt["n"] += 1
                if self.cost_tracker and hasattr(self.cost_tracker, "add"):
                    self.cost_tracker.add("claude-sonnet-4-6", 100, 40)
                return self.run_turn(state["prompt"], model_fn)

            def _checker(_task: str, out: Any) -> dict[str, Any]:
                text = str(out or "").strip()
                ok = bool(text) and not text.lower().startswith("error:")
                return {"passed": ok, "reason": "ok" if ok else "empty or error reply"}

            if self.verify_mod and hasattr(self.verify_mod, "verified_run"):
                vr = self.verify_mod.verified_run(state["prompt"], _worker, _checker, budget=verify_budget)
                ok = bool(vr.get("ok") or vr.get("passed")) if isinstance(vr, dict) else False
                reply = vr.get("output") if isinstance(vr, dict) else None
            else:
                reply = _worker(state["prompt"])
                ok = _checker(state["prompt"], reply)["passed"]

            if self.telemetry and hasattr(self.telemetry, "emit"):
                self.telemetry.emit("verify", ok=ok)
            return {"verify_ok": ok, "reply": reply}

        def _evaluate_node(state: dict[str, Any]) -> dict[str, Any]:
            passed = bool(state.get("verify_ok") and state.get("reply"))
            if self.telemetry and hasattr(self.telemetry, "emit"):
                self.telemetry.emit("evaluate", passed=passed)
            return {"eval_passed": passed}

        if self.graph_mod and hasattr(self.graph_mod, "run_graph"):
            graph_res = self.graph_mod.run_graph(
                nodes={"gate": _gate_node, "verify": _verify_node, "evaluate": _evaluate_node},
                edges={
                    "gate": lambda s: "verify" if s.get("gate") == "allow" else self.graph_mod.END,
                    "verify": lambda s: "evaluate" if s.get("verify_ok") else self.graph_mod.END,
                    "evaluate": self.graph_mod.END,
                },
                state={"prompt": user_text, "risk_p": risk_p, "conf": conf},
                start="gate",
                budget=6,
            )
            trace = graph_res.get("trace", [])
            final_state = copy.deepcopy(graph_res.get("state", {}))
        else:
            s = {"prompt": user_text, "risk_p": risk_p, "conf": conf}
            trace = ["gate"]
            s.update(_gate_node(s))
            if s.get("gate") == "allow":
                trace.append("verify")
                s.update(_verify_node(s))
                if s.get("verify_ok"):
                    trace.append("evaluate")
                    s.update(_evaluate_node(s))
            final_state = s

        history_snapshot = copy.deepcopy(self.conversation_history)
        final_state["history"] = history_snapshot

        return {
            "trace": trace,
            "state": final_state,
            "history": history_snapshot,
            "events": list(self.events),
            "total_cost": _extract_cost(self.cost_tracker),
        }


def run_self_checks() -> None:
    """在暫存目錄跑單檔自我檢查，不修改專案其他檔案。"""
    tmp_dir = Path(tempfile.mkdtemp(prefix="agent_app_check_"))
    orig_cwd = Path.cwd()
    try:
        os.chdir(tmp_dir)
        runtime = AgentRuntime(SessionConfig(mode="bypass", cwd=tmp_dir), state_dir=tmp_dir / "state")
        runtime.register_tool(
            name="list_sections",
            description="列出目前專案 sections 下的章節資料夾",
            handler=lambda _args: sorted(p.name for p in (BASE_DIR / "sections").iterdir() if p.is_dir()),
        )

        tool_res = runtime.dispatch_tool("list_sections", {})
        assert tool_res["ok"] is True

        governed = runtime.run_governed_pipeline(
            "請整理目前章節與治理管線狀態",
            lambda _msgs, _sys: f"已完成掃描（共 {len(eval(tool_res['output']))} 個章節）與治理管線驗證。",
            risk_p=0.05,
            conf=0.95,
            verify_budget=2,
        )
        assert governed["trace"] == ["gate", "verify", "evaluate"]

        followup = runtime.run_governed_pipeline(
            "延續上一題，若權限沙盒攔截了工具呼叫，Hook 應該如何處理並回報？",
            lambda msgs, _sys: (
                f"接續前文（共 {len(msgs)} 則訊息）：由 Hook 攔截後記錄拒絕原因並回報。"
                if len(msgs) > 1
                else "單輪回覆"
            ),
            risk_p=0.05,
            conf=0.95,
            verify_budget=2,
        )
        assert len(followup["history"]) == 4

        runtime.reset_session_config()
        assert runtime.events == []
        assert runtime.conversation_history == []

        print("圖執行軌跡：", governed["trace"])
        print("最終回覆：", governed["state"].get("reply"))
        print("對話輪數：", len(followup["history"]))
        print("遙測事件：", governed["events"])
        print("累計成本：", governed["total_cost"])
        print("自我檢查：通過")
    finally:
        os.chdir(orig_cwd)
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_self_checks()