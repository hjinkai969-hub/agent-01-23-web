from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from agent_app import BASE_DIR, DEFAULT_STATE_DIR, AgentRuntime, SessionConfig

app = FastAPI(title="Agent 01-23 Web Console")

runtime = AgentRuntime(
    SessionConfig(mode="bypass", cwd=BASE_DIR),
    state_dir=DEFAULT_STATE_DIR,
)

runtime.register_tool(
    name="list_sections",
    description="列出目前專案 sections 下的章節資料夾",
    handler=lambda _args: sorted(p.name for p in (BASE_DIR / "sections").iterdir() if p.is_dir()),
)


class PipelineRequest(BaseModel):
    prompt: str = Field(..., min_length=1)
    risk_p: float = Field(default=0.05, ge=0.0, le=1.0)
    conf: float = Field(default=0.95, ge=0.0, le=1.0)
    verify_budget: int = Field(default=2, ge=1, le=5)


class ToolRequest(BaseModel):
    name: str = Field(..., min_length=1)
    args: dict[str, Any] = Field(default_factory=dict)


HTML_PAGE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Agent 01-23 治理管線控制台</title>
  <style>
    body { font-family: system-ui, -apple-system, sans-serif; max-width: 860px; margin: 2rem auto; padding: 0 1rem; background: #f8fafc; color: #0f172a; }
    .card { background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 1.25rem; margin-bottom: 1rem; }
    label { display: block; font-weight: 600; margin-top: 0.75rem; }
    input, textarea { width: 100%; box-sizing: border-box; padding: 0.5rem; margin-top: 0.25rem; border: 1px solid #cbd5e1; border-radius: 6px; }
    .row { display: grid; grid-template-columns: repeat(3, 1fr); gap: 0.75rem; }
    button { margin-top: 1rem; padding: 0.6rem 1rem; border: none; border-radius: 6px; background: #2563eb; color: #fff; font-weight: 600; cursor: pointer; }
    button.secondary { background: #475569; margin-left: 0.5rem; }
    pre { background: #0f172a; color: #e2e8f0; padding: 1rem; border-radius: 8px; overflow-x: auto; white-space: pre-wrap; }
  </style>
</head>
<body>
  <h1>Agent 01-23 治理管線控制台</h1>
  <div class="card">
    <label for="prompt">輸入指令（Prompt）</label>
    <textarea id="prompt" rows="3">請整理目前章節與治理管線狀態</textarea>
    <div class="row">
      <div>
        <label for="risk_p">風險值 risk_p (0~1)</label>
        <input id="risk_p" type="number" step="0.01" min="0" max="1" value="0.05" />
      </div>
      <div>
        <label for="conf">信心度 conf (0~1)</label>
        <input id="conf" type="number" step="0.01" min="0" max="1" value="0.95" />
      </div>
      <div>
        <label for="verify_budget">驗證預算 verify_budget</label>
        <input id="verify_budget" type="number" min="1" max="5" value="2" />
      </div>
    </div>
    <button onclick="runPipeline()">執行治理管線</button>
    <button class="secondary" onclick="runListSections()">測試 list_sections 工具</button>
    <button class="secondary" onclick="resetState()">重置狀態</button>
  </div>
  <div class="card">
    <strong>執行輸出</strong>
    <pre id="output">尚未執行</pre>
  </div>
  <script>
    const outEl = document.getElementById("output");
    async function runPipeline() {
      outEl.textContent = "執行中...";
      const payload = {
        prompt: document.getElementById("prompt").value,
        risk_p: parseFloat(document.getElementById("risk_p").value),
        conf: parseFloat(document.getElementById("conf").value),
        verify_budget: parseInt(document.getElementById("verify_budget").value, 10),
      };
      const res = await fetch("/api/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      outEl.textContent = JSON.stringify(await res.json(), null, 2);
    }
    async function runListSections() {
      outEl.textContent = "呼叫工具中...";
      const res = await fetch("/api/tool", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: "list_sections", args: {} }),
      });
      outEl.textContent = JSON.stringify(await res.json(), null, 2);
    }
    async function resetState() {
      const res = await fetch("/api/reset", { method: "POST" });
      outEl.textContent = JSON.stringify(await res.json(), null, 2);
    }
  </script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    return HTML_PAGE


@app.post("/api/run")
def api_run(req: PipelineRequest) -> dict[str, Any]:
    sections_res = runtime.dispatch_tool("list_sections", {})
    count = 24
    if sections_res.get("ok") and sections_res.get("output"):
        try:
            parsed = ast.literal_eval(sections_res["output"])
            if isinstance(parsed, list):
                count = len(parsed)
        except (ValueError, SyntaxError):
            pass

    result = runtime.run_governed_pipeline(
        req.prompt,
        lambda _msgs, _sys: f"[{req.prompt}] 已完成掃描（共 {count} 個章節）與治理管線驗證。",
        risk_p=req.risk_p,
        conf=req.conf,
        verify_budget=req.verify_budget,
    )
    if isinstance(result.get("total_cost"), float):
        result["total_cost"] = round(result["total_cost"], 8)
    return result


@app.post("/api/tool")
def api_tool(req: ToolRequest) -> dict[str, Any]:
    return runtime.dispatch_tool(req.name, req.args)


@app.post("/api/reset")
def api_reset() -> dict[str, Any]:
    runtime.reset_session_config()
    return {"ok": True, "message": "已重置工作階段狀態"}