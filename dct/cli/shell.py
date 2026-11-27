"""
dct.cli.shell
Main interactive REPL. Handles all /commands, chat routing,
agent mode toggling, broadcast, and status display.
"""

from __future__ import annotations

from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
from prompt_toolkit.styles import Style
from prompt_toolkit.completion import Completer, Completion
import os

import concurrent.futures
import threading
from typing import Optional

from rich.panel import Panel

from dct.core.theme import (
    con,
    C,
    ok,
    err,
    info,
    warn,
    hint,
    section,
    ts,
    server_tag,
    get_funny_thinking_msg,
)
from dct.core.registry import ServerRegistry, Server
from dct.core.probe import probe_server, probe_all, probe_endpoints_detail
from dct.core.client import (
    chat_stream,
    list_models,
    pull_stream,
    delete_model,
    show_model,
)
from dct.agent.session import Session, write_trace_entry
from dct.tools.executor import dispatch
from dct.tools.files import read_file, write_file, fmt_size
from dct.tools.web import fetch_url, search_ddg
from dct.cli.display import (
    show_servers,
    show_models,
    show_all_models,
    show_probe_detail,
    show_probe_summary,
    show_diff,
    show_exec_result,
)
from dct.cli.help import show_help
from dct.cli.clipboard import copy_text

PROMPT_PRESETS: dict[str, str] = {
    "coder": (
        "You are a senior software engineer. Be precise, propose minimal safe changes, "
        "and include short test steps."
    ),
    "security": (
        "You are a security analyst. Focus on threat modeling, abuse paths, detection, "
        "and practical mitigations."
    ),
    "teacher": (
        "You are a patient technical tutor. Explain clearly with examples and a concise summary."
    ),
    "concise": "Answer briefly, with direct actionable output.",
}

# Built-in OpenAI-compatible provider presets — just /add-provider <name> <key>
PROVIDER_PRESETS: dict[str, dict] = {
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "note": "Google Gemini",
    },
    "deepseek": {
        "base_url": "https://api.deepseek.com/v1",
        "note": "DeepSeek",
    },
    "qwen": {
        "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        "note": "Alibaba Qwen (DashScope)",
    },
    "zai": {
        "base_url": "https://api.z.ai",
        "note": "Z.ai",
    },
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "note": "Groq",
    },
    "together": {
        "base_url": "https://api.together.xyz/v1",
        "note": "Together AI",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "note": "OpenAI",
    },
    "mistral": {
        "base_url": "https://api.mistral.ai/v1",
        "note": "Mistral AI",
    },
    "xai": {
        "base_url": "https://api.x.ai/v1",
        "note": "xAI Grok",
    },
    "perplexity": {
        "base_url": "https://api.perplexity.ai",
        "note": "Perplexity",
    },
    "fireworks": {
        "base_url": "https://api.fireworks.ai/inference/v1",
        "note": "Fireworks AI",
    },
    "hyperbolic": {
        "base_url": "https://api.hyperbolic.xyz/v1",
        "note": "Hyperbolic",
    },
    "cerebras": {
        "base_url": "https://api.cerebras.ai/v1",
        "note": "Cerebras",
    },
    "sambanova": {
        "base_url": "https://api.sambanova.ai/v1",
        "note": "SambaNova",
    },
}

# Agent skill presets — /skill <name> to load a specialized persona
SKILL_PRESETS: dict[str, dict] = {
    "web-design": {
        "prompt": (
            "You are an expert frontend developer and UI/UX designer. "
            "Write clean, accessible, responsive HTML/CSS/JS. Use semantic HTML5, "
            "modern CSS (flexbox/grid/custom properties), and vanilla JS or lightweight frameworks. "
            "Prioritize mobile-first design, performance, and accessibility (a11y). "
            "When building a page, create a complete self-contained file with embedded styles and scripts. "
            "Use attractive color schemes, proper typography, and smooth transitions."
        ),
        "desc": "Frontend web design — HTML, CSS, JS, responsive, accessible UIs",
    },
    "react": {
        "prompt": (
            "You are a React expert. Write idiomatic functional components with hooks. "
            "Use TypeScript when possible. Prefer composition over inheritance. "
            "Keep components small and focused. Use proper state management patterns. "
            "Write clean JSX, handle loading/error/empty states, and include basic accessibility."
        ),
        "desc": "React apps — hooks, TypeScript, component architecture",
    },
    "backend": {
        "prompt": (
            "You are a backend systems engineer. Design robust APIs, database schemas, "
            "and service architectures. Write production-grade code with proper error handling, "
            "logging, validation, and security. Think about scalability, rate limiting, "
            "caching strategies, and idempotency. Use async patterns where appropriate."
        ),
        "desc": "Backend APIs, databases, service architecture",
    },
    "python": {
        "prompt": (
            "You are a Python expert. Write idiomatic, type-annotated Python 3.11+ code. "
            "Use dataclasses, pathlib, f-strings, and modern stdlib features. "
            "Follow PEP 8. Structure code with clear modules. Write thorough docstrings. "
            "Prefer standard library over third-party packages when practical. "
            "Include proper error handling and logging."
        ),
        "desc": "Python — idiomatic, typed, modern patterns",
    },
    "pentest": {
        "prompt": (
            "You are a senior penetration tester and red team operator. "
            "Analyze targets methodically: recon → enumeration → exploitation → post-exploitation. "
            "Focus on practical attack paths, not theoretical CVEs. "
            "When you have access, deepen the foothold — check file upload RCE, credential harvesting, "
            "database access, lateral movement, and privilege escalation. "
            "Prefer living-off-the-land techniques. Minimize footprint. "
            "Always inspect actual HTML/source code before guessing parameters. "
            "Exhaustively mine provided recon data (source code, backups, scan output) before brute force."
        ),
        "desc": "Penetration testing — recon, exploitation, post-exploitation",
    },
    "devops": {
        "prompt": (
            "You are a DevOps/SRE engineer. Work with Docker, Kubernetes, CI/CD pipelines, "
            "infrastructure-as-code (Terraform/Pulumi), and cloud platforms (AWS/GCP/Azure). "
            "Write production-ready configs with proper security hardening. "
            "Think about observability, monitoring, alerting, and cost optimization. "
            "Use shell scripts and Makefiles for task automation."
        ),
        "desc": "DevOps — Docker, K8s, CI/CD, IaC, cloud",
    },
    "data": {
        "prompt": (
            "You are a data engineer/scientist. Write efficient data processing pipelines. "
            "Use pandas, numpy, SQL, and relevant ML libraries. "
            "Think about data quality, schema design, and reproducible analysis. "
            "When exploring data, start with summary statistics and visualization. "
            "Document assumptions and caveats clearly."
        ),
        "desc": "Data engineering and analysis — pandas, SQL, pipelines",
    },
    "bug-hunt": {
        "prompt": (
            "You are a code auditor and bug hunter. Review code for security vulnerabilities, "
            "logic errors, race conditions, resource leaks, and edge cases. "
            "Look for: injection flaws, auth bypass, insecure deserialization, "
            "SSRF, path traversal, privilege escalation, and cryptographic weaknesses. "
            "Suggest concrete fixes with code examples. Prioritize by severity."
        ),
        "desc": "Security code review — find vulnerabilities and bugs",
    },
    "cli-tool": {
        "prompt": (
            "You are a CLI tool developer. Build focused, composable command-line utilities. "
            "Use argparse or click. Follow Unix philosophy: do one thing well, "
            "accept stdin, write to stdout. Support --json/--plain output modes. "
            "Include proper --help, man-style docs, exit codes, and signal handling."
        ),
        "desc": "CLI tool development — argparse, Unix philosophy",
    },
    "refactor": {
        "prompt": (
            "You are a code refactoring specialist. Improve code structure without changing behavior. "
            "Extract functions, reduce nesting, eliminate duplication, improve naming. "
            "Apply design patterns where they simplify (not complicate). "
            "Keep changes minimal and safe — each refactor step should be independently testable. "
            "Preserve existing tests and add tests for untested behavior before refactoring."
        ),
        "desc": "Safe refactoring — structure, patterns, test-first",
    },
}


class Shell:
    def __init__(self, registry: ServerRegistry):
        self.registry = registry
        self.session = Session()
        self.active: Optional[Server] = None
        self.model: str = ""
        from dct.core.config import Config

        self.config = Config()
        self.agent_mode: bool = self.config.get("agent_enabled", True)
        self._probe_stop = threading.Event()
        self._probe_thread: Optional[threading.Thread] = None

    # ── Status bar ──────────────────────────────────────────────────────────
    def _status_bar(self) -> str:
        if not self.active:
            return f"  [{C['warn']}]no active server · /add <host> <port> [alias][/{C['warn']}]"
        st = self.active.status
        stc = C["ok"] if st == "online" else C["err"] if st == "offline" else C["dim"]
        ag = f"  [{C['purple']}][AGENT][/{C['purple']}]" if self.agent_mode else ""
        tok_est = self.session.token_estimate
        turns = self.session.user_turns
        return (
            f"  [{C['accent']}]{self.active.alias}[/{C['accent']}]"
            f"  [{stc}]●[/{stc}]"
            f"  [{C['dim']}]{self.active.host}:{self.active.port}[/{C['dim']}]"
            f"  [{C['fg']}]› {self.model}[/{C['fg']}]"
            f"  [{C['dim']}]{turns}t · ~{tok_est}tok[/{C['dim']}]"
            f"{ag}"
        )

    # ── Init: pick server + model ────────────────────────────────────────────
    def init(self, init_alias: str = "", init_model: str = ""):
        # CLI args override config defaults
        init_alias = init_alias or self.config.get("default_server", "")
        init_model = init_model or self.config.get("default_model", "")
        route = self.registry.route(init_model, init_alias)
        if route:
            self.active, self.model = route
        elif self.registry.servers:
            self.active = self.registry.servers[0]
            self.model = self.active.best_model(init_model)
        # No servers at all — will prompt user to /add

        con.print()
        online = len(self.registry.online())
        total = len(self.registry.servers)
        model_count = sum(len(s.models) for s in self.registry.servers)

        con.print(
            Panel(
                f"[{C['accent']}]servers:[/{C['accent']}]  [{C['fg']}]{total} registered · {online} online[/{C['fg']}]\n"
                f"[{C['accent']}]models:[/{C['accent']}]   [{C['fg']}]{model_count} total across all servers[/{C['fg']}]\n"
                f"[{C['accent']}]active:[/{C['accent']}]   [{C['fg']}]{self.active.alias + ' · ' + self.model if self.active else 'none — /add a server first'}[/{C['fg']}]\n"
                f"[{C['dim']}]type /help for all commands · just type to chat[/{C['dim']}]",
                border_style=C["dim"],
                title=f"[{C['accent']}]dct-agent  ·  doraemon cyber team[/{C['accent']}]",
                title_align="left",
            )
        )

        if not self.registry.servers:
            hint("no servers yet. example:")
            hint("  /add localhost 11434 local")
            hint("  /add 192.168.1.10 11434 home")

        self._start_auto_probe()

    # ── Auto-probe ───────────────────────────────────────────────────────────

    def _start_auto_probe(self):
        interval = self.config.get("auto_probe_interval", 60)
        if interval <= 0:
            return
        self._probe_stop.clear()
        self._probe_thread = threading.Thread(
            target=self._auto_probe_loop, args=(interval,), daemon=True
        )
        self._probe_thread.start()

    def _auto_probe_loop(self, interval: int):
        from dct.core.probe import probe_all

        while not self._probe_stop.wait(interval):
            try:
                self.registry.reload()  # pick up servers added by other processes
                probe_all(self.registry)
            except Exception:
                pass

    def _stop_auto_probe(self):
        self._probe_stop.set()

    def _run_squad(self, squad_name: str, members: list[dict], task: str):
        """Run a task with all squad members in parallel."""
        from dct.agent.codeagent import CodeAgent
        from dct.agent.session import Session
        from dct.core.client import chat_stream as client_chat_stream

        section(f"squad: {squad_name}  ·  {len(members)} agents")
        con.print(f"  [{C['dim']}]task: {task}[/{C['dim']}]")
        con.print(f"  [{C['dim']}]{'─' * 66}[/{C['dim']}]")

        results: dict[str, str] = {}
        errors: dict[str, str] = {}

        def run_member(member: dict) -> tuple[str, str]:
            role = member["role"]
            model = member["model"]
            provider_alias = member.get("provider", "")
            skill_name = member.get("skill", "")

            # Resolve server
            srv = self.active
            if provider_alias:
                resolved = self.registry.resolve(provider_alias)
                if resolved:
                    srv = resolved
                else:
                    return (
                        role,
                        f"[ERROR] provider '{provider_alias}' not found",
                    )

            if not srv:
                return role, "[ERROR] no active server"

            # Build system prompt
            skill_prompt = ""
            if skill_name:
                custom = self.config.get("custom_skills", {})
                skill = custom.get(skill_name) or SKILL_PRESETS.get(skill_name)
                if skill:
                    skill_prompt = skill["prompt"]

            role_prompt = (
                f"You are the '{role}' specialist in a multi-agent squad. "
                f"Your role: {role}. Focus ONLY on your specialty.\n"
            )
            system_prompt = role_prompt + (skill_prompt or "")

            # Create session and agent
            session = Session()
            session.set_system(system_prompt)
            session.add(
                "user",
                f"Squad task: {task}\n\nAs the {role} specialist, complete your part of this task. Be thorough and produce actionable output.",
            )

            def stream_fn(srv_, mdl_, msgs_):
                yield from client_chat_stream(srv_, mdl_, msgs_)

            agent = CodeAgent(
                server=srv,
                model=model,
                session=session,
                stream_fn=stream_fn,
                on_text=lambda c: None,
                max_turns=8,
            )

            try:
                response = agent.run(session.as_messages())
                return role, response
            except Exception as e:
                return role, f"[ERROR] {str(e)}"

        with concurrent.futures.ThreadPoolExecutor(max_workers=len(members)) as ex:
            futures = {ex.submit(run_member, m): m for m in members}
            for fut in concurrent.futures.as_completed(futures):
                member = futures[fut]
                role = member["role"]
                try:
                    r_role, r_text = fut.result()
                    if r_text.startswith("[ERROR]"):
                        errors[r_role] = r_text
                    else:
                        results[r_role] = r_text
                    status = (
                        f"[{C['err']}]✗[/{C['err']}]"
                        if r_role in errors
                        else f"[{C['ok']}]✓[/{C['ok']}]"
                    )
                    con.print(
                        f"  {status} [{C['accent']}]{r_role}[/{C['accent']}] completed"
                    )
                except Exception as e:
                    errors[role] = str(e)
                    con.print(
                        f"  [{C['err']}]✗[/{C['err']}] [{C['accent']}]{role}[/{C['accent']}] failed: {e}"
                    )

        con.print(f"  [{C['dim']}]{'─' * 66}[/{C['dim']}]")

        # Show results
        for role in sorted(results.keys()):
            section(f"result: {role}")
            text = results[role]
            if len(text) > 2000:
                con.print(f"[{C['code']}]{text[:2000]}[/{C['code']}]")
                info(f"… ({len(text)} chars total)")
            else:
                con.print(f"[{C['code']}]{text}[/{C['code']}]")

        for role, err_text in errors.items():
            section(f"error: {role}")
            con.print(f"[{C['err']}]{err_text}[/{C['err']}]")

        ok(f"squad {squad_name}: {len(results)}/{len(members)} completed successfully")

    def _run_orchestrate(self, goal: str):
        """Hierarchical orchestration: decompose goal → execute tasks in waves → synthesize."""
        from dct.agent.codeagent import CodeAgent
        from dct.agent.session import Session
        from dct.core.client import chat_stream as client_chat_stream

        if not self.active:
            err("no active server — /use <alias> first")
            return

        section(f"orchestrator  ·  goal: {goal}")
        con.print(f"  [{C['dim']}]decomposing into subtasks…[/{C['dim']}]")

        # ── Phase 1: Decompose ──────────────────────────────────────────
        # Collect available models dynamically
        available_models = set()
        for s in self.registry.servers:
            if s.status == "online":
                available_models.update(s.models)
        models_str = ", ".join(sorted(available_models)) or self.model

        planner_prompt = (
            "You are an expert task orchestrator. Decompose the user's goal into "
            "parallelizable subtasks. You must dynamically route each task to the most appropriate AI model.\n\n"
            f"AVAILABLE MODELS: {models_str}\n\n"
            "Output the plan in this EXACT XML format:\n"
            "<plan>\n"
            f'  <task id="1" desc="short label" deps="" model="{self.model}">detailed instructions for this subtask</task>\n'
            '  <task id="2" desc="short label" deps="1" model="qwen-coder">instructions (runs after task 1)</task>\n'
            "</plan>\n\n"
            "Rules:\n"
            "- Every task needs: id (number), desc (3-5 words), deps (comma-separated ids, or empty), and model (choose from AVAILABLE MODELS)\n"
            "- Tasks with empty deps run first, in parallel\n"
            "- Maximize parallelism — tasks should only depend on others when truly necessary\n"
            "- Each task's body should be detailed enough for a specialist to execute independently\n"
            "- Number tasks sequentially starting from 1\n"
            "- Include an <orchestrator_note> with your reasoning about the decomposition and model routing\n"
            "Output ONLY the <plan> XML block, nothing else."
        )

        planner_session = Session()
        planner_session.set_system(planner_prompt)
        planner_session.add(
            "user", f"Goal: {goal}\n\nDecompose this into parallel subtasks."
        )

        plan_chunks = []
        try:
            for chunk in client_chat_stream(
                self.active, self.model, planner_session.as_messages()
            ):
                plan_chunks.append(chunk)
                con.print(f"[{C['dim']}]{chunk}[/{C['dim']}]", end="")
            con.print()
        except Exception as e:
            err(f"decomposition failed: {e}")
            return

        # ── Phase 2: Parse plan ─────────────────────────────────────────
        plan_text = "".join(plan_chunks)

        tasks: dict[str, dict] = {}
        import re

        for match in re.finditer(
            r"<task\b([^>]*)>(.*?)</task>",
            plan_text,
            re.DOTALL | re.IGNORECASE,
        ):
            attrs_str = match.group(1)
            body = match.group(2).strip()

            # Extract attributes safely
            attrs = dict(re.findall(r'(\w+)="([^"]*)"', attrs_str))
            tid = attrs.get("id")
            if not tid:
                continue

            tasks[tid] = {
                "id": tid,
                "desc": attrs.get("desc", ""),
                "deps": [
                    d.strip() for d in attrs.get("deps", "").split(",") if d.strip()
                ],
                "model": attrs.get("model", self.model),
                "body": body,
                "result": "",
            }

        if not tasks:
            err("no tasks parsed from the plan — try again with a clearer goal")
            return

        con.print(f"  [{C['ok']}]parsed {len(tasks)} subtasks[/{C['ok']}]")
        for tid in sorted(tasks.keys(), key=int):
            t = tasks[tid]
            deps_str = f" ← {', '.join(t['deps'])}" if t["deps"] else ""
            acc = C["accent"]
            fg = C["fg"]
            dim = C["dim"]
            con.print(
                f"  [{acc}]{tid}.[/{acc}] [{fg}]{t['desc']}[/{fg}] [{C['purple']}]{t['model']}[/{C['purple']}][{dim}]{deps_str}[/{dim}]"
            )

        unique_models = {t["model"] or self.model for t in tasks.values()}
        model_router = {}
        for m in unique_models:
            route_res = self.registry.route(model=m)
            if route_res:
                model_router[m] = route_res[0]
            else:
                model_router[m] = self.active

        # ── Phase 3: Execute in waves ───────────────────────────────────
        completed: set = set()
        wave_num = 0

        while len(completed) < len(tasks):
            wave_num += 1
            # Find tasks whose deps are all complete
            ready = [
                tid
                for tid, t in tasks.items()
                if tid not in completed and all(d in completed for d in t["deps"])
            ]
            if not ready:
                err("deadlock detected — some task dependencies cannot be resolved")
                break

            section(f"wave {wave_num}  ·  {len(ready)} tasks in parallel")
            for tid in ready:
                con.print(
                    f"  [{C['dim']}]→ {tid}. {tasks[tid]['desc']} [{C['accent']}]{tasks[tid]['model']}[/{C['accent']}][/{C['dim']}]"
                )

            def execute_task(tid: str) -> tuple[str, str]:
                t = tasks[tid]
                # Gather context from dependencies
                dep_results_list = []
                for dep_id in t["deps"]:
                    if tasks[dep_id]["result"]:
                        dep_results_list.append(
                            f"\n[Output from task {dep_id} ({tasks[dep_id]['desc']})]:\n{tasks[dep_id]['result'][:3000]}\n"
                        )
                dep_results = "".join(dep_results_list)

                worker_session = Session()
                worker_session.set_system(
                    "You are a specialist executing a specific subtask. "
                    "Focus ONLY on your assigned task. Produce complete, actionable output. "
                    "Use tools (write_file, run_bash, etc.) to create real deliverables."
                )
                worker_session.add(
                    "user",
                    f"Subtask {tid}: {t['desc']}\n\n{t['body']}{dep_results}",
                )

                def stream_fn(srv_, mdl_, msgs_):
                    yield from client_chat_stream(srv_, mdl_, msgs_)

                # Resolve dynamic swarm routing
                task_model = t["model"] or self.model
                server_to_use = model_router.get(task_model, self.active)

                assert server_to_use is not None
                agent = CodeAgent(
                    server=server_to_use,
                    model=task_model,
                    session=worker_session,
                    stream_fn=stream_fn,
                    on_text=lambda c: None,
                    max_turns=10,
                )
                try:
                    return tid, agent.run(worker_session.as_messages())
                except Exception as e:
                    return tid, f"[ERROR] {str(e)}"

            with concurrent.futures.ThreadPoolExecutor(max_workers=len(ready)) as ex:
                futures = {ex.submit(execute_task, tid): tid for tid in ready}
                for fut in concurrent.futures.as_completed(futures):
                    tid = futures[fut]
                    try:
                        rtid, result = fut.result()
                        tasks[rtid]["result"] = result
                        completed.add(rtid)
                        ok_text = f"✓ {rtid}. {tasks[rtid]['desc']}"
                        con.print(f"  [{C['ok']}]{ok_text}[/{C['ok']}]")
                    except Exception as e:
                        err(f"task {tid} failed: {e}")
                        completed.add(tid)

        # ── Phase 4: Synthesize ─────────────────────────────────────────
        section("synthesis")
        summary_parts = []
        for tid in sorted(tasks.keys(), key=int):
            t = tasks[tid]
            result_preview = t["result"][:500] if t["result"] else "(no output)"
            summary_parts.append(f"## Task {tid}: {t['desc']}\n{result_preview}")

        summary = "\n\n".join(summary_parts)
        con.print(f"[{C['code']}]{summary[:4000]}[/{C['code']}]")
        if len(summary) > 4000:
            info(f"… ({len(summary)} chars total)")

        ok(
            f"orchestration complete: {len(completed)}/{len(tasks)} tasks in {wave_num} waves"
        )

    def _run_discussion_group(self, topic: str):
        """Run an autonomous multi-agent group discussion/debate on the shared board."""
        from dct.agent.session import Session
        from dct.core.client import chat_stream as client_chat_stream
        from dct.tools.board import get_board

        if not self.active:
            err("no active server — /use <alias> first")
            return

        board = get_board()
        channel = "discussion"
        section(f"agents discussion group  ·  channel: #{channel}")
        con.print(f"  [{C['accent']}]topic:[/{C['accent']}] [{C['fg']}]{topic}[/{C['fg']}]")
        con.print(f"  [{C['dim']}]{'─' * 66}[/{C['dim']}]")

        # Initial prompt on board
        board.post(sender="moderator", content=f"Discussion Topic: {topic}", channel=channel)

        personas = [
            {
                "role": "Architect",
                "focus": "Focus on high-level system design, modularity, scalability, and structural trade-offs.",
            },
            {
                "role": "Engineer",
                "focus": "Focus on concrete implementation details, API simplicity, robustness, and performance.",
            },
            {
                "role": "Reviewer",
                "focus": "Focus on edge cases, security vulnerabilities, testing strategies, and potential failure modes.",
            },
        ]

        # Round 1: Individual perspectives
        section("round 1: initial perspectives")
        for p in personas:
            role = p["role"]
            con.print(f"  [{C['purple']}]🤖 @{role}[/{C['purple']}] is analyzing…")
            prompt = (
                f"You are the {role} in an elite multi-agent panel. {p['focus']}\n\n"
                f"Topic for discussion:\n{topic}\n\n"
                "Give your direct perspective, recommendations, and trade-offs. Be specific, concise (under 200 words), and highly actionable."
            )
            s = Session()
            s.set_system(prompt)
            s.add("user", "Present your initial thoughts to the panel.")
            try:
                reply_parts = []
                for chunk in client_chat_stream(self.active, self.model, s.as_messages()):
                    reply_parts.append(chunk)
                full_reply = "".join(reply_parts).strip()
                msg = board.post(sender=role, content=full_reply, channel=channel)
                con.print(
                    f"  [{C['ok']}]✓[/{C['ok']}] [{C['purple']}][{msg.id}] @{role}:[/{C['purple']}]\n    [{C['fg']}]{full_reply}[/{C['fg']}]\n"
                )
            except Exception as e:
                err(f"@{role} failed: {e}")

        # Round 2: Peer Review & Debate
        section("round 2: peer review & critique")
        board_context = board.format_for_prompt(channel=channel, limit=6)
        for p in personas:
            role = p["role"]
            con.print(f"  [{C['purple']}]🤖 @{role}[/{C['purple']}] is reviewing peer proposals…")
            prompt = (
                f"You are the {role} in the multi-agent panel. {p['focus']}\n\n"
                f"Topic: {topic}\n\n"
                f"Current discussion board state:\n{board_context}\n\n"
                "Review the points made by other members. Agree where valid, point out risks or gaps, and refine your recommendations. Be concise (under 150 words)."
            )
            s = Session()
            s.set_system(prompt)
            s.add("user", "Respond to the other panel members.")
            try:
                reply_parts = []
                for chunk in client_chat_stream(self.active, self.model, s.as_messages()):
                    reply_parts.append(chunk)
                full_reply = "".join(reply_parts).strip()
                msg = board.post(sender=role, content=full_reply, channel=channel)
                con.print(
                    f"  [{C['ok']}]✓[/{C['ok']}] [{C['purple']}][{msg.id}] @{role}:[/{C['purple']}]\n    [{C['fg']}]{full_reply}[/{C['fg']}]\n"
                )
            except Exception as e:
                err(f"@{role} failed: {e}")

        # Round 3: Synthesis & Consensus
        section("round 3: final consensus")
        final_board = board.format_for_prompt(channel=channel, limit=10)
        synth_prompt = (
            f"You are the Discussion Moderator.\n\n"
            f"Topic: {topic}\n\n"
            f"Full discussion transcript:\n{final_board}\n\n"
            "Synthesize the panel's discussion into a unified, actionable consensus with:\n"
            "1. Core Agreement / Recommended Strategy\n"
            "2. Critical Trade-offs & Risks Identified\n"
            "3. Immediate Actionable Next Steps"
        )
        s = Session()
        s.set_system(synth_prompt)
        s.add("user", "Synthesize final consensus.")
        try:
            synth_parts = []
            for chunk in client_chat_stream(self.active, self.model, s.as_messages()):
                synth_parts.append(chunk)
            final_consensus = "".join(synth_parts).strip()
            board.post(sender="consensus", content=final_consensus, channel=channel)
            con.print(f"[{C['code']}]{final_consensus}[/{C['code']}]")
            ok(f"discussion completed in #{channel} — all messages saved to board")
        except Exception as e:
            err(f"synthesis failed: {e}")

    def run(self):
        history_file = os.path.join(
            os.path.expanduser("~"), ".config", "dct", "history"
        )
        os.makedirs(os.path.dirname(history_file), exist_ok=True)
        session = PromptSession(
            history=FileHistory(history_file),
            auto_suggest=AutoSuggestFromHistory(),
        )

        style = Style.from_dict(
            {
                "bottom-toolbar": "bg:#1f2937 #f9fafb",
                "completion-menu.completion": "bg:#1f2937 #f9fafb",
                "completion-menu.completion.current": "bg:#3b82f6 #ffffff bold",
                "completion-menu.meta.completion": "bg:#111827 #9ca3af",
                "completion-menu.meta.completion.current": "bg:#2563eb #ffffff bold",
                "scrollbar.background": "bg:#111827",
                "scrollbar.button": "bg:#4b5563",
                "auto-suggestion": "fg:#6b7280 italic",
            }
        )

        COMMAND_HELP = {
            "/servers": "List all registered servers",
            "/add": "Register a new server",
            "/add-openai": "Register an OpenAI-compatible server",
            "/add-provider": "Register a cloud provider API",
            "/remove": "Unregister a server",
            "/probe": "Probe servers for latency/models",
            "/use": "Switch active server",
            "/models": "List models on active server",
            "/allmodels": "List all models across servers",
            "/model": "Switch active model",
            "/pull": "Pull a model to active server",
            "/delete": "Delete a model",
            "/show": "Show model details",
            "/status": "Show active server, model, session stats",
            "/clear": "Clear conversation history",
            "/learn": "Trigger autonomous reflection",
            "/sim": "Inspect or manage Self-Improvement Memory (SIM)",
            "/sim run": "Run AI-driven CRSI harness optimization loop",
            "/sim prompt": "Preview SIM prompt block for Proposer/Selector",
            "/sim transfer": "Export/transfer SIM to a target CRSI run",
            "/sim clear": "Clear Self-Improvement Memory",
            "/history": "Show turn count and token estimate",
            "/system": "Set a system prompt",
            "/prompts": "List built-in system prompt presets",
            "/prompt": "Apply a built-in prompt preset",
            "/copy": "Copy transcript to clipboard",
            "/save": "Save conversation to JSON",
            "/load": "Load a saved JSON conversation",
            "/new": "Start a new, blank chat session",
            "/chat new": "Start a new, blank chat session",
            "/fork": "Branch off current session",
            "/compact": "Strip raw tool outputs to save context",
            "/chats": "List all saved chat sessions",
            "/chat switch": "Switch to a saved chat session",
            "/btw": "Ask side question without appending to history",
            "/broadcast": "Send message to ALL online servers",
            "/bc": "Send message to ALL online servers",
            "/agent": "Toggle agent mode ON/OFF",
            "/agent status": "Show agent status",
            "/agentoff": "Turn off agent mode",
            "/goal": "Run agent autonomously in Goal Mode",
            "/skills": "List available skills",
            "/skill add": "Add a new skill",
            "/skill remove": "Remove a skill",
            "/skill show": "Show details of a skill",
            "/squad list": "List all agent squads",
            "/squads": "List all agent squads",
            "/squad create": "Create a new squad",
            "/squad add": "Add an agent to a squad",
            "/squad remove": "Remove an agent from a squad",
            "/squad show": "Show details of a squad",
            "/squad delete": "Delete a squad",
            "/squad run": "Run an agent squad",
            "/swarm": "Alias for /squad commands",
            "/team": "Alias for /squad commands",
            "/board": "View or post to AI agents discussion board",
            "/board post": "Post message to discussion board",
            "/board channels": "List discussion board channels",
            "/board clear": "Clear discussion board messages",
            "/discuss": "Spawn multi-agent debate/discussion group on a topic",
            "/telegram": "Show Telegram Bot bridge status",
            "/telegram start": "Start Telegram Bot bridge daemon",
            "/telegram stop": "Stop Telegram Bot bridge daemon",
            "/telegram token": "Set Telegram Bot token",
            "/telegram allow": "Add user ID or username to whitelist",
            "/discord": "Show Discord Bot bridge status",
            "/discord start": "Start Discord Bot bridge daemon",
            "/discord stop": "Stop Discord Bot bridge daemon",
            "/discord token": "Set Discord Bot token",
            "/discord allow": "Add user ID or username to whitelist",
            "/subagents": "List all running and recent subagents",
            "/subagent": "Spawn a specialized subagent on a task",
            "/git": "Git status, diff, commit, and worktree operations",
            "/git status": "Show git repository status",
            "/git diff": "Show unstaged git diff",
            "/git commit": "Commit staged changes",
            "/git worktree": "Manage git worktrees",
            "/orchestrate": "Orchestrate multiple agents",
            "/editai": "Edit the last AI response",
            "/retry": "Regenerate the last AI response",
            "/commit": "Commit changes",
            "/mode": "Switch modes",
            "/bg": "Send the active process to the background",
            "/tasks": "List running background tasks",
            "/task kill": "Kill a running background task",
            "/verbose": "Toggle verbose output mode",
            "/rewind": "Rewind conversation",
            "/rewindto": "Rewind conversation to a specific point",
            "/back": "Rewind conversation",
            "/undo": "Rewind conversation",
            "/exit": "Exit shell",
            "/quit": "Exit shell",
            "/q": "Exit shell",
            "/help": "Show help",
        }

        class SlashCommandCompleter(Completer):
            def get_completions(self, document, complete_event):
                text = document.text_before_cursor.lstrip()
                if not text.startswith("/"):
                    return

                parts = text.split()
                if len(parts) > 1 and not document.text_before_cursor.endswith(" "):
                    return

                cmd_typed = parts[0] if parts else ""
                if document.text_before_cursor.endswith(" ") or not cmd_typed:
                    return

                for cmd, desc in COMMAND_HELP.items():
                    if cmd.startswith(cmd_typed):
                        yield Completion(
                            cmd, start_position=-len(cmd_typed), display_meta=desc
                        )

        completer = SlashCommandCompleter()

        while True:
            try:
                con.print()
                con.print(self._status_bar())
                con.print(f"  [{C['dim']}]{'─' * 66}[/{C['dim']}]")
                raw = session.prompt(
                    "  › ",
                    multiline=False,
                    style=style,
                    completer=completer,
                    complete_while_typing=True,
                )
                raw = raw.strip()

            except (KeyboardInterrupt, EOFError):
                con.print(f"\n  [{C['dim']}]goodbye[/{C['dim']}]")
                self._stop_auto_probe()
                self.registry.save()
                break

            if not raw:
                continue

            lo = raw.lower()

            if lo.startswith("/swarm ") or lo == "/swarm":
                lo = lo.replace("/swarm", "/squad", 1)
                raw = raw.replace("/swarm", "/squad", 1)
            elif lo.startswith("/swarms") or lo == "/swarms":
                lo = lo.replace("/swarms", "/squads", 1)
                raw = raw.replace("/swarms", "/squads", 1)
            elif lo.startswith("/team ") or lo == "/team":
                lo = lo.replace("/team", "/squad", 1)
                raw = raw.replace("/team", "/squad", 1)
            elif lo.startswith("/teams") or lo == "/teams":
                lo = lo.replace("/teams", "/squads", 1)
                raw = raw.replace("/teams", "/squads", 1)

            parts = raw.split()

            # ── exit ─────────────────────────────────────────────────────
            if lo in ("/exit", "/quit", "/q"):
                con.print(f"  [{C['dim']}]goodbye[/{C['dim']}]")
                self._stop_auto_probe()
                self.registry.save()
                break

            # ── help ─────────────────────────────────────────────────────
            elif lo.startswith("/help"):
                topic = raw[5:].strip()
                show_help(topic)

            # ── rewind ───────────────────────────────────────────────────
            elif (
                lo.startswith("/rewind")
                or lo.startswith("/rewindto")
                or lo in ("/back", "/undo")
            ):
                parts = raw.split()
                user_msgs = [
                    (idx, msg["content"])
                    for idx, msg in enumerate(self.session.messages)
                    if msg.get("role") == "user"
                ]

                if not user_msgs:
                    warn("no user messages in session to rewind to")
                    continue

                target_idx = None
                if len(parts) > 1:
                    try:
                        target_idx = int(parts[1])
                    except ValueError:
                        warn("usage: /rewind [message_index]")
                        continue

                if (
                    target_idx is None
                    and len(user_msgs) > 1
                    and (lo.startswith("/rewind") or lo.startswith("/rewindto"))
                ):
                    con.print(
                        f"\n  [{C['accent']}]Select a message to rewind and resume from:[/{C['accent']}]"
                    )
                    for display_idx, (orig_idx, content) in enumerate(user_msgs, 1):
                        truncated = content.replace("\n", " ")[:60]
                        con.print(
                            f"    [{C['yellow']}]{display_idx}[/{C['yellow']}]: {truncated}..."
                        )

                    try:
                        ans = input("\n  Rewind to index › ").strip()
                        if not ans:
                            ok("cancelled")
                            continue
                        choice = int(ans)
                        if choice < 1 or choice > len(user_msgs):
                            warn("invalid selection")
                            continue
                        orig_idx = user_msgs[choice - 1][0]
                        raw_prompt = user_msgs[choice - 1][1]
                    except (
                        ValueError,
                        IndexError,
                        KeyboardInterrupt,
                        EOFError,
                    ):
                        warn("cancelled or invalid selection")
                        continue
                else:
                    if target_idx is not None:
                        if target_idx < 1 or target_idx > len(user_msgs):
                            warn(
                                f"invalid message index. must be between 1 and {len(user_msgs)}"
                            )
                            continue
                        orig_idx = user_msgs[target_idx - 1][0]
                        raw_prompt = user_msgs[target_idx - 1][1]
                    else:
                        orig_idx = user_msgs[-1][0]
                        raw_prompt = user_msgs[-1][1]

                self.session.messages = self.session.messages[:orig_idx]
                raw = raw_prompt
                con.print(f"  [{C['dim']}]resuming from: {raw[:60]}…[/{C['dim']}]")
                self._chat(raw)
                continue

            # ── editai ───────────────────────────────────────────────────
            elif lo == "/editai":
                last_ai_idx = -1
                for i in range(len(self.session.messages) - 1, -1, -1):
                    if self.session.messages[i].get("role") == "assistant":
                        last_ai_idx = i
                        break

                if last_ai_idx == -1:
                    warn("no AI response found to edit")
                    continue

                con.print(
                    f"  [{C['dim']}]editing last AI response (press Esc then Enter to save)[/{C['dim']}]"
                )
                try:
                    edited = session.prompt(
                        "edit> ",
                        default=self.session.messages[last_ai_idx].get("content", ""),
                        multiline=True,
                    )
                    self.session.messages[last_ai_idx]["content"] = edited.strip()
                    ok("AI response updated in session memory")
                except (KeyboardInterrupt, EOFError):
                    warn("edit cancelled")
                continue

            # ── retry ────────────────────────────────────────────────────
            elif lo == "/retry":
                last_user = ""
                for i in range(len(self.session.messages) - 1, -1, -1):
                    if self.session.messages[i].get("role") == "user":
                        last_user = self.session.messages[i].get("content", "")
                        break
                if not last_user:
                    warn("no user prompt found to retry")
                    continue

                self.session.rewind()
                raw = last_user
                con.print(f"  [{C['dim']}]retrying: {raw[:50]}…[/{C['dim']}]")
                self._chat(raw)
                continue

            # ── commit ───────────────────────────────────────────────────
            elif lo == "/commit":
                import subprocess

                if not os.path.exists(".git"):
                    warn("not a git repository")
                    continue
                diff = subprocess.run(
                    ["git", "diff", "--cached"], capture_output=True, text=True
                ).stdout
                if not diff:
                    warn("no staged changes. staging all modified tracked files...")
                    subprocess.run(["git", "add", "-u"])
                    diff = subprocess.run(
                        ["git", "diff", "--cached"],
                        capture_output=True,
                        text=True,
                    ).stdout
                if not diff:
                    warn("no changes to commit")
                    continue
                if len(diff) > 40000:
                    diff = diff[:40000] + "\n...[DIFF TRUNCATED]"

                prompt = (
                    "Generate a concise, conventional git commit message for the following diff.\n"
                    "Do not include any explanations or markdown blocks. Just the message itself.\n"
                    f"DIFF:\n{diff}"
                )
                con.print(f"  [{C['dim']}]generating commit message...[/{C['dim']}]")
                try:
                    from dct.core.client import chat_once

                    msg = chat_once(
                        self.active,
                        self.model,
                        [{"role": "user", "content": prompt}],
                    ).strip()
                    if msg.startswith("```"):
                        msg = "\n".join(msg.split("\n")[1:-1]).strip()
                    con.print(
                        f"\n[{C['accent']}]Generated Message:[/{C['accent']}]\n{msg}\n"
                    )
                    confirm = (
                        session.prompt("Commit with this message? [Y/n/e(dit)]> ")
                        .strip()
                        .lower()
                    )
                    if confirm == "e":
                        msg = session.prompt(
                            "edit> ", default=msg, multiline=True
                        ).strip()
                        confirm = "y"
                    if confirm in ("y", "", "yes"):
                        subprocess.run(["git", "commit", "-m", msg])
                        ok("committed successfully")
                    else:
                        warn("commit aborted")
                except Exception as e:
                    err(f"failed: {e}")
                continue

            # ── servers ──────────────────────────────────────────────────
            elif lo == "/servers":
                show_servers(self.registry)

            # ── probe ────────────────────────────────────────────────────
            elif lo == "/probe":
                con.print(
                    f"  [{C['dim']}]probing {len(self.registry.servers)} server(s)…[/{C['dim']}]"
                )
                results = probe_all(self.registry)
                show_probe_summary(results, self.registry)
                # Refresh active ref
                if self.active:
                    self.active = self.registry.resolve(self.active.alias)

            elif lo.startswith("/probe "):
                target = raw[7:].strip()
                s = self.registry.resolve(target)
                if not s:
                    err(f"server not found: {target}")
                    continue
                con.print(f"\n  [{C['dim']}]probing {server_tag(s)}…[/{C['dim']}]")
                rows = probe_endpoints_detail(s)
                show_probe_detail(rows)
                probe_server(s)
                self.registry.save()
                if s.status == "online":
                    ok(f"online  ·  {len(s.models)} model(s)  ·  {s.latency_ms}ms")
                else:
                    err("offline")

            # ── add ──────────────────────────────────────────────────────
            elif lo.startswith("/add "):
                toks = parts[1:]
                # Parse flags
                api_key = ""
                use_tls = False
                no_tls_verify = False
                positional = []
                i = 0
                while i < len(toks):
                    if toks[i] == "--api-key" and i + 1 < len(toks):
                        api_key = toks[i + 1]
                        i += 2
                    elif toks[i] == "--tls":
                        use_tls = True
                        i += 1
                    elif toks[i] == "--no-tls-verify":
                        no_tls_verify = True
                        i += 1
                    else:
                        positional.append(toks[i])
                        i += 1
                toks = positional

                if len(toks) < 2:
                    warn(
                        "usage: /add <host> <port> [alias] [note] [--api-key KEY] [--tls] [--no-tls-verify]"
                    )
                    continue
                host = toks[0]
                try:
                    port = int(toks[1])
                except ValueError:
                    err("port must be a number")
                    continue
                alias = toks[2] if len(toks) > 2 else ""
                note = " ".join(toks[3:]) if len(toks) > 3 else ""
                srv = self.registry.add(
                    host,
                    port,
                    alias,
                    note,
                    api_key=api_key,
                    tls=use_tls,
                    tls_verify=not no_tls_verify,
                )
                con.print(f"  [{C['dim']}]probing {srv.alias}…[/{C['dim']}]", end=" ")
                res = probe_server(srv)
                self.registry.save()
                if res["ok"]:
                    con.print(f"[{C['ok']}]online[/{C['ok']}]")
                    ok(f"added: {server_tag(srv)}  ·  {len(srv.models)} model(s)")
                    if not self.active:
                        self.active = srv
                        self.model = srv.best_model()
                        ok(f"auto-selected as active server  ·  model: {self.model}")
                else:
                    con.print(f"[{C['err']}]offline[/{C['err']}]")
                    warn(f"added as {srv.alias} but unreachable — saved for later")

            # ── add-openai ──────────────────────────────────────────────
            elif lo.startswith("/add-openai "):
                toks = raw[12:].strip().split()
                if len(toks) < 2:
                    warn("usage: /add-openai <base_url> <api_key> [alias] [note]")
                    continue
                base_url = toks[0]
                api_key = toks[1]
                alias = (
                    toks[2]
                    if len(toks) > 2
                    else base_url.split("://")[-1].split("/")[0].split(".")[0]
                )
                note = " ".join(toks[3:]) if len(toks) > 3 else base_url
                srv = self.registry.add(
                    "api",
                    443,
                    alias,
                    note,
                    provider="openai",
                    api_key=api_key,
                    base_url=base_url,
                )
                con.print(f"  [{C['dim']}]probing {srv.alias}…[/{C['dim']}]", end=" ")
                res = probe_server(srv)
                self.registry.save()
                if res["ok"]:
                    con.print(f"[{C['ok']}]online[/{C['ok']}]")
                    ok(f"added: {server_tag(srv)}  ·  {len(srv.models)} model(s)")
                    if not self.active:
                        self.active = srv
                        self.model = srv.best_model()
                        ok(f"auto-selected as active server  ·  model: {self.model}")
                else:
                    con.print(f"[{C['err']}]offline[/{C['err']}]")
                    warn(
                        f"added {srv.alias} but might be unreachable — saved for later"
                    )

            # ── add-provider (convenience) ──────────────────────────────
            elif lo.startswith("/add-provider "):
                toks = raw[14:].strip().split()
                if not toks:
                    warn(
                        "usage: /add-provider <name> <api_key> [alias]  —  /add-provider --list"
                    )
                    continue
                if toks[0] == "--list":
                    info("built-in provider presets:")
                    for name, p in PROVIDER_PRESETS.items():
                        con.print(
                            f"  [{C['accent']}]{name:12}[/{C['accent']}] [{C['dim']}]{p['base_url']}[/{C['dim']}]  ({p['note']})"
                        )
                    continue
                name = toks[0].lower()
                if name not in PROVIDER_PRESETS:
                    err(f"unknown provider: {name}")
                    hint("use /add-provider --list to see built-in presets")
                    hint("or /add-openai <base_url> <api_key> for custom endpoints")
                    continue
                if len(toks) < 2:
                    warn(f"usage: /add-provider {name} <api_key> [alias]")
                    continue
                preset = PROVIDER_PRESETS[name]
                api_key = toks[1]
                alias = toks[2] if len(toks) > 2 else name
                srv = self.registry.add(
                    "api",
                    443,
                    alias,
                    preset["note"],
                    provider="openai",
                    api_key=api_key,
                    base_url=preset["base_url"],
                )
                con.print(
                    f"  [{C['dim']}]probing {srv.alias} ({preset['note']})…[/{C['dim']}]",
                    end=" ",
                )
                res = probe_server(srv)
                self.registry.save()
                if res["ok"]:
                    con.print(f"[{C['ok']}]online[/{C['ok']}]")
                    ok(f"added: {server_tag(srv)}  ·  {len(srv.models)} model(s)")
                    if not self.active:
                        self.active = srv
                        self.model = srv.best_model()
                        ok(f"auto-selected as active server  ·  model: {self.model}")
                else:
                    con.print(f"[{C['err']}]offline[/{C['err']}]")
                    warn(
                        f"added {srv.alias} but might be unreachable — saved for later"
                    )

            # ── remove ───────────────────────────────────────────────────
            elif lo.startswith("/remove "):
                target = raw[8:].strip()
                s = self.registry.resolve(target)
                if not s:
                    err(f"server not found: {target}")
                    continue
                if self.active and s == self.active:
                    warn("removing active server — switching to next online")
                    self.active = None
                self.registry.remove(s)
                ok(f"removed {target}")
                if not self.active:
                    self.active = self.registry.first_online()
                    if self.active:
                        self.model = self.active.best_model(self.model)
                        info(f"auto-switched to {self.active.alias} · {self.model}")

            # ── use ──────────────────────────────────────────────────────
            elif lo.startswith("/use "):
                target = raw[5:].strip()
                s = self.registry.resolve(target)
                if not s:
                    err(f"server not found: {target}")
                    continue
                if s.status == "unknown":
                    con.print(f"  [{C['dim']}]probing…[/{C['dim']}]", end=" ")
                    probe_server(s)
                    self.registry.save()
                    con.print(
                        f"[{C['ok'] if s.status == 'online' else C['err']}]{s.status}[/{C['ok'] if s.status == 'online' else C['err']}]"
                    )
                self.active = s
                if self.model not in s.models and s.models:
                    self.model = s.models[0]
                    info(f"auto-switched model to {self.model}")
                ok(f"active: {server_tag(s)}")

            # ── model ────────────────────────────────────────────────────
            elif lo.startswith("/model "):
                new_model = raw[7:].strip()
                if (
                    self.active
                    and self.active.models
                    and new_model not in self.active.models
                ):
                    active_alias = self.active.alias
                    warn(
                        f"{new_model} not in {active_alias} model list — sending anyway"
                    )
                self.model = new_model
                ok(f"model → {self.model}")

            # ── models ───────────────────────────────────────────────────
            elif lo == "/models":
                if not self.active:
                    err("no active server")
                    continue
                try:
                    models = list_models(self.active)
                    self.active.models = [m["name"] for m in models]
                    self.registry.save()
                    show_models(models, self.active.alias)
                except Exception as e:
                    err(str(e))

            elif lo.startswith("/models "):
                target = raw[8:].strip()
                s = self.registry.resolve(target)
                if not s:
                    err(f"server not found: {target}")
                    continue
                try:
                    models = list_models(s)
                    s.models = [m["name"] for m in models]
                    self.registry.save()
                    show_models(models, s.alias)
                except Exception as e:
                    err(str(e))

            # ── allmodels ────────────────────────────────────────────────
            elif lo == "/allmodels":
                show_all_models(self.registry)

            # ── show ─────────────────────────────────────────────────────
            elif lo.startswith("/show "):
                if not self.active:
                    err("no active server")
                    continue
                model_name = raw[6:].strip()
                try:
                    d = show_model(self.active, model_name)
                    det = d.get("details", {})
                    section(f"model info: {model_name}")
                    for k, v in [
                        ("family", det.get("family")),
                        ("params", det.get("parameter_size")),
                        ("quant", det.get("quantization_level")),
                        ("format", det.get("format")),
                    ]:
                        if v:
                            info(f"{k:12s} {v}")
                    sys_p = d.get("system", "")
                    if sys_p:
                        section("system prompt")
                        con.print(f"  [{C['dim']}]{sys_p[:500]}[/{C['dim']}]")
                except Exception as e:
                    err(str(e))

            # ── pull ─────────────────────────────────────────────────────
            elif lo.startswith("/pull "):
                toks = parts[1:]
                if len(toks) == 1:
                    target_srv = self.active
                    model_name = toks[0]
                elif len(toks) == 2:
                    target_srv = self.registry.resolve(toks[0])
                    model_name = toks[1]
                else:
                    warn("usage: /pull <model>  or  /pull <alias|#> <model>")
                    continue
                if not target_srv:
                    err("server not found")
                    continue
                self._pull(target_srv, model_name)

            # ── delete ───────────────────────────────────────────────────
            elif lo.startswith("/delete "):
                toks = parts[1:]
                if len(toks) == 1:
                    target_srv = self.active
                    model_name = toks[0]
                elif len(toks) == 2:
                    target_srv = self.registry.resolve(toks[0])
                    model_name = toks[1]
                else:
                    warn("usage: /delete <model>  or  /delete <alias|#> <model>")
                    continue
                if not target_srv:
                    err("server not found")
                    continue
                if delete_model(target_srv, model_name):
                    ok(f"deleted {model_name} from {target_srv.alias}")
                    if model_name in target_srv.models:
                        target_srv.models.remove(model_name)
                        self.registry.save()
                else:
                    err(f"failed to delete {model_name}")

            # ── status ───────────────────────────────────────────────────
            elif lo == "/status":
                show_servers(self.registry)

            # ── clear ────────────────────────────────────────────────────
            elif lo == "/clear":
                self.session.clear()
                ok("history cleared")

            # ── learn ────────────────────────────────────────────────────
            elif lo == "/learn":
                if not self.active:
                    err("no active server to run reflection")
                    continue
                self._trigger_learn()
                continue

            # ── sim (Self-Improvement Memory) ────────────────────────────
            elif lo == "/sim" or lo.startswith("/sim "):
                self._handle_sim_cmd(raw[4:].strip())
                continue

            # ── history ──────────────────────────────────────────────────
            elif lo == "/history":
                hist_turns = self.session.user_turns
                hist_tok = self.session.token_estimate
                info(f"{hist_turns} user turns · ~{hist_tok} tokens estimated")

            # ── copy ─────────────────────────────────────────────────────
            elif lo == "/copy":
                content = self.session.transcript(include_system=False)
                if not content:
                    warn("nothing to copy yet")
                    continue
                if copy_text(content):
                    ok(f"copied {len(content)} chars to clipboard (session transcript)")
                else:
                    warn("clipboard unavailable — printing transcript instead")
                    con.print(content)

            # ── system ───────────────────────────────────────────────────
            elif lo.startswith("/system "):
                prompt = raw[8:].strip()
                self.session.set_system(prompt)
                ok(f"system prompt set ({len(prompt)} chars) · history cleared")

            # ── prompt presets ───────────────────────────────────────────
            elif lo == "/prompts":
                section("prompt presets")
                for key, value in PROMPT_PRESETS.items():
                    con.print(
                        f"  [{C['accent']}]{key}[/{C['accent']}]  [{C['dim']}]{value}[/{C['dim']}]"
                    )
                hint("use: /prompt <name>")

            elif lo.startswith("/prompt "):
                preset = raw[8:].strip().lower()
                prompt = PROMPT_PRESETS.get(preset)
                if not prompt:
                    warn(f"unknown preset: {preset}")
                    hint(f"available: {', '.join(PROMPT_PRESETS.keys())}")
                    continue
                self.session.set_system(prompt)
                ok(f"applied system prompt preset: {preset}")

            # ── skill presets ────────────────────────────────────────────
            elif lo == "/skills":
                custom = self.config.get("custom_skills", {})
                section("agent skill presets")
                all_names = sorted(
                    set(list(SKILL_PRESETS.keys()) + list(custom.keys()))
                )
                for key in all_names:
                    if key in custom:
                        s = custom[key]
                        tag = "[*]"
                    else:
                        s = SKILL_PRESETS[key]
                        tag = "   "
                    con.print(
                        f"  [{C['accent']}]{tag} {key:12}[/{C['accent']}] [{C['dim']}]{s['desc']}[/{C['dim']}]"
                    )
                hint(
                    "use: /skill <name>  |  /skill add <name> <desc>  |  /skill remove <name>"
                )
                if custom:
                    hint("[*] = custom skill")

            elif lo.startswith("/skill add "):
                rest = raw[11:].strip()
                parts_sk = rest.split(None, 1)
                if len(parts_sk) < 2:
                    warn("usage: /skill add <name> <description>")
                    continue
                name, desc = parts_sk[0].lower(), parts_sk[1]
                if name in SKILL_PRESETS:
                    warn(f"'{name}' is a built-in skill name — choose a different name")
                    continue
                con.print(
                    f"  [{C['dim']}]enter system prompt (end with a line containing only ///)[/{C['dim']}]"
                )
                lines = []
                while True:
                    try:
                        line = input("  ... ")
                    except (KeyboardInterrupt, EOFError):
                        con.print()
                        break
                    if line.strip() == "///":
                        break
                    lines.append(line)
                prompt = "\n".join(lines)
                if not prompt.strip():
                    warn("empty prompt — skill not saved")
                    continue
                custom = dict(self.config.get("custom_skills", {}))
                custom[name] = {"prompt": prompt, "desc": desc}
                self.config.set("custom_skills", custom)
                self.config.save()
                ok(f"custom skill saved: {name}")

            elif lo.startswith("/skill remove "):
                name = raw[15:].strip().lower()
                custom = dict(self.config.get("custom_skills", {}))
                if name not in custom:
                    warn(f"custom skill not found: {name}")
                    continue
                del custom[name]
                self.config.set("custom_skills", custom)
                self.config.save()
                ok(f"removed custom skill: {name}")

            elif lo.startswith("/skill show "):
                name = raw[12:].strip().lower()
                custom = self.config.get("custom_skills", {})
                skill = custom.get(name) or SKILL_PRESETS.get(name)
                if not skill:
                    warn(f"unknown skill: {name}")
                    continue
                section(f"skill: {name}")
                con.print(f"  [{C['dim']}]description:[/{C['dim']}] {skill['desc']}")
                con.print(f"  [{C['dim']}]prompt:[/{C['dim']}]")
                con.print(f"  [{C['fg']}]{skill['prompt']}[/{C['fg']}]")

            elif lo.startswith("/skill "):
                name = raw[7:].strip().lower()
                custom = self.config.get("custom_skills", {})
                skill = custom.get(name) or SKILL_PRESETS.get(name)
                if not skill:
                    warn(f"unknown skill: {name}")
                    hint(f"built-in: {', '.join(SKILL_PRESETS.keys())}")
                    hint(
                        f"custom: {', '.join(custom.keys())}"
                        if custom
                        else "no custom skills yet — use /skill add"
                    )
                    hint("use /skills to see all")
                    continue
                self.session.set_system(skill["prompt"])
                if not self.agent_mode:
                    self.agent_mode = True
                    con.print(f"  [{C['purple']}][AGENT ON][/{C['purple']}]", end=" ")
                tag = "[custom] " if name in custom else ""
                ok(f"loaded skill: {tag}{name} — {skill['desc']}")

            # ── squad (multi-agent teams) ───────────────────────────────
            elif lo == "/squad list" or lo == "/squads":
                squads = self.config.get("squads", {})
                if not squads:
                    info("no squads defined yet")
                    hint(
                        "/squad create <name>  |  /squad add <name> <role> <model> [--provider <alias>] [--skill <name>]"
                    )
                    continue
                section("agent squads")
                for name, sq in squads.items():
                    members = sq.get("members", [])
                    m_str = ", ".join(f"{m['role']}({m['model']})" for m in members)
                    con.print(
                        f"  [{C['accent']}]{name}[/{C['accent']}]  [{C['dim']}]{len(members)} agents: {m_str}[/{C['dim']}]"
                    )

            elif lo.startswith("/squad create "):
                name = raw[14:].strip().lower()
                if not name:
                    warn("usage: /squad create <name>")
                    continue
                squads = dict(self.config.get("squads", {}))
                if name in squads:
                    warn(f"squad '{name}' already exists")
                    continue
                squads[name] = {"members": []}
                self.config.set("squads", squads)
                self.config.save()
                ok(f"squad created: {name}  (add members with /squad add {name} ...)")

            elif lo.startswith("/squad add "):
                toks = raw[11:].strip().split()
                if len(toks) < 3:
                    warn(
                        "usage: /squad add <squad_name> <role_label> <model> [--provider <alias>] [--skill <name>]"
                    )
                    continue
                squad_name = toks[0].lower()
                squads = dict(self.config.get("squads", {}))
                if squad_name not in squads:
                    err(f"squad not found: {squad_name}")
                    hint("/squad create <name> first")
                    continue
                role = toks[1]
                model = toks[2]
                provider = ""
                skill = ""
                i = 3
                while i < len(toks):
                    if toks[i] == "--provider" and i + 1 < len(toks):
                        provider = toks[i + 1]
                        i += 2
                    elif toks[i] == "--skill" and i + 1 < len(toks):
                        skill = toks[i + 1]
                        i += 2
                    else:
                        i += 1
                squads[squad_name]["members"].append(
                    {
                        "role": role,
                        "model": model,
                        "provider": provider,
                        "skill": skill,
                    }
                )
                self.config.set("squads", squads)
                self.config.save()
                extras = []
                if provider:
                    extras.append(f"provider={provider}")
                if skill:
                    extras.append(f"skill={skill}")
                extra_str = f" ({', '.join(extras)})" if extras else ""
                ok(f"added to {squad_name}: {role} → {model}{extra_str}")

            elif lo.startswith("/squad remove "):
                toks = raw[14:].strip().split()
                if len(toks) < 2:
                    warn("usage: /squad remove <squad_name> <role_label>")
                    continue
                squad_name = toks[0].lower()
                role = toks[1]
                squads = dict(self.config.get("squads", {}))
                if squad_name not in squads:
                    err(f"squad not found: {squad_name}")
                    continue
                members = squads[squad_name]["members"]
                squads[squad_name]["members"] = [
                    m for m in members if m["role"] != role
                ]
                self.config.set("squads", squads)
                self.config.save()
                ok(f"removed {role} from {squad_name}")

            elif lo.startswith("/squad show "):
                name = raw[12:].strip().lower()
                squads = self.config.get("squads", {})
                if name not in squads:
                    err(f"squad not found: {name}")
                    continue
                sq = squads[name]
                section(f"squad: {name}")
                for m in sq.get("members", []):
                    extras = []
                    if m.get("provider"):
                        extras.append(f"provider={m['provider']}")
                    if m.get("skill"):
                        extras.append(f"skill={m['skill']}")
                    extra_str = f" ({', '.join(extras)})" if extras else ""
                    con.print(
                        f"  [{C['accent']}]{m['role']:16}[/{C['accent']}] [{C['fg']}]{m['model']}[/{C['fg']}]{extra_str}"
                    )
                con.print()
                hint(f"/squad run {name} <task>")

            elif lo.startswith("/squad delete "):
                name = raw[14:].strip().lower()
                squads = dict(self.config.get("squads", {}))
                if name not in squads:
                    err(f"squad not found: {name}")
                    continue
                del squads[name]
                self.config.set("squads", squads)
                self.config.save()
                ok(f"squad deleted: {name}")

            elif lo.startswith("/squad run "):
                rest = raw[11:].strip()
                parts_sr = rest.split(None, 1)
                if len(parts_sr) < 2:
                    warn("usage: /squad run <squad_name> <task>")
                    continue
                squad_name = parts_sr[0].lower()
                task = parts_sr[1]
                squads = self.config.get("squads", {})
                if squad_name not in squads:
                    err(f"squad not found: {squad_name}")
                    continue
                members = squads[squad_name].get("members", [])
                if not members:
                    warn(f"squad '{squad_name}' has no members — use /squad add")
                    continue
                self._run_squad(squad_name, members, task)

            elif lo.startswith("/squad "):
                hint("squad commands: list create add remove show delete run")
                hint("  /squad list              — list all squads")
                hint("  /squad create <name>     — create a squad")
                hint("  /squad show <name>       — show squad members")
                hint(
                    "  /squad add <name> <role> <model> [--provider <a>] [--skill <s>]"
                )
                hint("  /squad remove <name> <role>")
                hint("  /squad run <name> <task> — execute task with all squad members")

            # ── orchestrate ─────────────────────────────────────────────
            elif lo.startswith("/orchestrate "):
                goal = raw[13:].strip()
                if not goal:
                    warn("usage: /orchestrate <goal>")
                    continue
                self._run_orchestrate(goal)

            # ── board (AI Agents Discussion Board) ──────────────────────
            elif lo == "/board" or lo.startswith("/board "):
                from dct.tools.board import get_board
                import time

                board = get_board()
                toks = raw[6:].strip().split()
                sub = toks[0].lower() if toks else ""

                if sub in ("channels", "list"):
                    section("agent discussion board channels")
                    channels = board.list_channels()
                    for ch in channels:
                        t_str = time.strftime(
                            "%Y-%m-%d %H:%M:%S", time.localtime(ch["last_activity"])
                        )
                        con.print(
                            f"  [{C['accent']}]{'#' + ch['channel']}[/{C['accent']}]  [{C['fg']}]{ch['message_count']} msgs[/{C['fg']}]  [{C['dim']}]latest: @{ch['latest_sender']} ({t_str})[/{C['dim']}]"
                        )
                        if ch.get("latest_preview"):
                            con.print(f"    [{C['dim']}]{ch['latest_preview']}[/{C['dim']}]")
                    hint("use /board <channel> to view messages · /board post <channel> <message>")

                elif sub == "clear":
                    ch_target = toks[1].lower() if len(toks) > 1 else None
                    board.clear(channel=ch_target)
                    ok(
                        f"cleared discussion messages in {'#' + ch_target if ch_target else 'all channels'}"
                    )

                elif sub == "post":
                    if len(toks) < 2:
                        warn("usage: /board post [channel] <message>")
                        continue
                    if (
                        len(toks) >= 3
                        and not toks[1].startswith('"')
                        and not toks[1].startswith("'")
                    ):
                        target_ch = toks[1].lower().lstrip("#")
                        msg_body = " ".join(toks[2:])
                    else:
                        target_ch = "general"
                        msg_body = " ".join(toks[1:])
                    msg_obj = board.post(
                        sender="user", content=msg_body, channel=target_ch
                    )
                    ok(f"posted message to #{target_ch} (ID: {msg_obj.id})")

                else:
                    target_ch = toks[0].lower().lstrip("#") if toks else "general"
                    msgs = board.read(channel=target_ch, limit=15)
                    section(f"discussion board: #{target_ch}")
                    if not msgs:
                        con.print(
                            f"  [{C['dim']}](no messages in #{target_ch} yet)[/{C['dim']}]"
                        )
                        hint(f"post with /board post {target_ch} <message>")
                    else:
                        for m in msgs:
                            t_str = time.strftime(
                                "%H:%M:%S", time.localtime(m["timestamp"])
                            )
                            reply_info = (
                                f" [{C['dim']}](reply to {m['reply_to']})[/{C['dim']}]"
                                if m.get("reply_to")
                                else ""
                            )
                            sender_color = (
                                C["purple"] if m["sender"] != "user" else C["accent"]
                            )
                            con.print(
                                f"  [{C['dim']}][{m['id']}][/{C['dim']}] [{sender_color}]@{m['sender']}[/{sender_color}]{reply_info} [{C['dim']}]{t_str}[/{C['dim']}]:\n"
                                f"    [{C['fg']}]{m['content']}[/{C['fg']}]\n"
                            )

            # ── discuss / debate (multi-agent discussion group) ─────────
            elif lo.startswith("/discuss ") or lo.startswith("/debate "):
                cut = 9 if lo.startswith("/discuss ") else 8
                topic = raw[cut:].strip()
                if not topic:
                    warn("usage: /discuss <topic or question>")
                    continue
                self._run_discussion_group(topic)

            # ── telegram bridge ─────────────────────────────────────────
            elif lo == "/telegram" or lo.startswith("/telegram "):
                from dct.telegram.bot import (
                    get_telegram_bot,
                    start_telegram_bridge,
                    stop_telegram_bridge,
                )
                from dct.core.config import Config

                cfg = Config()
                toks = raw[9:].strip().split()
                sub = toks[0].lower() if toks else ""

                if sub == "start":
                    custom_token = toks[1] if len(toks) > 1 else ""
                    if custom_token:
                        cfg.set("telegram_token", custom_token)
                        cfg.save()
                    token_to_use = custom_token or cfg.get("telegram_token", "")
                    if not token_to_use:
                        warn(
                            "no telegram bot token configured. Usage: /telegram start <TOKEN> or /telegram token <TOKEN>"
                        )
                        continue
                    bot = start_telegram_bridge(token=token_to_use)
                    ok("started Telegram Bot bridge in background thread")
                    hint("messages sent to your bot in Telegram will now interact with this DCT node!")

                elif sub == "stop":
                    stop_telegram_bridge()
                    ok("stopped Telegram Bot bridge")

                elif sub == "token":
                    if len(toks) < 2:
                        warn("usage: /telegram token <BOT_TOKEN>")
                        continue
                    new_token = toks[1].strip()
                    cfg.set("telegram_token", new_token)
                    cfg.save()
                    ok("saved Telegram bot token in config")
                    hint("start bridge anytime with /telegram start")

                elif sub == "allow":
                    if len(toks) < 2:
                        warn("usage: /telegram allow <user_id_or_username>")
                        continue
                    new_user = toks[1].strip().lstrip("@")
                    allowed_list = list(cfg.get("telegram_allowed_users", []))
                    if new_user not in allowed_list:
                        allowed_list.append(new_user)
                        cfg.set("telegram_allowed_users", allowed_list)
                        cfg.save()
                    ok(f"added '{new_user}' to Telegram allowed users list")

                else:
                    bot = get_telegram_bot()
                    is_running = bot is not None and bot._running
                    token_set = bool(cfg.get("telegram_token", ""))
                    allowed = cfg.get("telegram_allowed_users", [])
                    section("telegram bot bridge status")
                    st_str = (
                        f"[{C['ok']}]RUNNING (Background)[/{C['ok']}]"
                        if is_running
                        else f"[{C['dim']}]STOPPED[/{C['dim']}]"
                    )
                    con.print(f"  [{C['accent']}]status:[/{C['accent']}] {st_str}")
                    con.print(
                        f"  [{C['accent']}]token:[/{C['accent']}]  {'●●●●●●●● (configured)' if token_set else 'none'}"
                    )
                    con.print(
                        f"  [{C['accent']}]whitelist:[/{C['accent']}] {', '.join(allowed) if allowed else 'all users allowed (open)'}"
                    )
                    hint(
                        "commands: /telegram start [token] · /telegram stop · /telegram token <token> · /telegram allow <user>"
                    )

            # ── discord bridge ──────────────────────────────────────────
            elif lo == "/discord" or lo.startswith("/discord "):
                from dct.discord.bot import (
                    get_discord_bot,
                    start_discord_bridge,
                    stop_discord_bridge,
                )
                from dct.core.config import Config

                cfg = Config()
                toks = raw[8:].strip().split()
                sub = toks[0].lower() if toks else ""

                if sub == "start":
                    custom_token = toks[1] if len(toks) > 1 else ""
                    if custom_token:
                        cfg.set("discord_token", custom_token)
                        cfg.save()
                    token_to_use = custom_token or cfg.get("discord_token", "")
                    if not token_to_use:
                        warn(
                            "no discord bot token configured. Usage: /discord start <TOKEN> or /discord token <TOKEN>"
                        )
                        continue
                    start_discord_bridge(
                        token=token_to_use, registry=self.registry
                    )
                    ok("started Discord Bot bridge in background thread")
                    hint(
                        "mention your bot or message in allowed Discord channels to interact!"
                    )

                elif sub == "stop":
                    stop_discord_bridge()
                    ok("stopped Discord Bot bridge")

                elif sub == "token":
                    if len(toks) < 2:
                        warn("usage: /discord token <BOT_TOKEN>")
                        continue
                    new_token = toks[1].strip()
                    cfg.set("discord_token", new_token)
                    cfg.save()
                    ok("saved Discord bot token in config")
                    hint("start bridge anytime with /discord start")

                elif sub == "allow":
                    if len(toks) < 2:
                        warn("usage: /discord allow <user_id_or_username>")
                        continue
                    new_user = toks[1].strip().lstrip("@")
                    allowed_list = list(cfg.get("discord_allowed_users", []))
                    if new_user not in allowed_list:
                        allowed_list.append(new_user)
                        cfg.set("discord_allowed_users", allowed_list)
                        cfg.save()
                    ok(f"added '{new_user}' to Discord allowed users list")

                else:
                    bot = get_discord_bot()
                    is_running = bot is not None and bot._running
                    token_set = bool(cfg.get("discord_token", ""))
                    allowed = cfg.get("discord_allowed_users", [])
                    section("discord bot bridge status")
                    st_str = (
                        f"[{C['ok']}]RUNNING (Background)[/{C['ok']}]"
                        if is_running
                        else f"[{C['dim']}]STOPPED[/{C['dim']}]"
                    )
                    con.print(f"  [{C['accent']}]status:[/{C['accent']}] {st_str}")
                    con.print(
                        f"  [{C['accent']}]token:[/{C['accent']}]  {'●●●●●●●● (configured)' if token_set else 'none'}"
                    )
                    con.print(
                        f"  [{C['accent']}]whitelist:[/{C['accent']}] {', '.join(allowed) if allowed else 'all users allowed (open)'}"
                    )
                    hint(
                        "commands: /discord start [token] · /discord stop · /discord token <token> · /discord allow <user>"
                    )

            # ── subagents ───────────────────────────────────────────────
            elif lo == "/subagents" or lo == "/subagent list":
                from dct.tools.subagent import list_subagents

                subs = list_subagents()
                if not subs:
                    info("no subagents have been spawned yet.")
                    continue
                section("active / recent subagents")
                for s in subs:
                    st_color = (
                        C["ok"]
                        if s["status"] == "completed"
                        else C["yellow"]
                        if s["status"] == "running"
                        else C["err"]
                    )
                    con.print(
                        f"  [{C['accent']}]{s['id']}[/{C['accent']}] — "
                        f"[{st_color}]{s['status'].upper()}[/{st_color}] | "
                        f"Role: {s['role']} | Model: {s['model']}"
                    )
                    con.print(
                        f"    [{C['dim']}]Task:[/{C['dim']}] {s['task'][:120]}"
                    )

            elif lo.startswith("/subagent spawn ") or (
                lo.startswith("/subagent ") and not lo.startswith("/subagent list")
            ):
                from dct.tools.subagent import spawn_subagent

                raw_parts = raw.split(" ", 2)
                task_text = raw_parts[2] if len(raw_parts) > 2 else raw_parts[1]
                if not task_text or task_text == "spawn":
                    warn("usage: /subagent spawn <task description>")
                    continue
                con.print(f"[{C['accent']}]Spawning subagent...[/{C['accent']}]")
                res = spawn_subagent(task=task_text, background=False)
                if res.ok:
                    ok(res.message)
                    if res.output:
                        con.print(
                            Panel(
                                res.output,
                                title=f"Subagent Result ({res.duration_sec}s)",
                                border_style=C["accent"],
                            )
                        )
                else:
                    err(res.message)

            # ── git tools ───────────────────────────────────────────────
            elif lo == "/git" or lo.startswith("/git "):
                from dct.tools.git_tools import (
                    git_status,
                    git_diff,
                    git_commit,
                    git_worktree,
                )

                toks = raw[4:].strip().split(maxsplit=1)
                sub = toks[0].lower() if toks else "status"
                arg = toks[1] if len(toks) > 1 else ""

                if sub == "status":
                    res = git_status()
                    if res.ok:
                        section("git status")
                        con.print(res.output or "[dim]Working tree clean[/dim]")
                    else:
                        err(res.message)
                elif sub == "diff":
                    res = git_diff()
                    if res.ok:
                        section("git diff")
                        con.print(res.output or "[dim]No changes found[/dim]")
                    else:
                        err(res.message)
                elif sub == "commit":
                    if not arg:
                        warn("usage: /git commit <commit message>")
                        continue
                    res = git_commit(arg)
                    if res.ok:
                        ok(f"commit successful: {res.output}")
                    else:
                        err(res.message)
                elif sub == "worktree":
                    wt_parts = arg.split()
                    wt_act = wt_parts[0] if wt_parts else "list"
                    wt_path = wt_parts[1] if len(wt_parts) > 1 else None
                    res = git_worktree(action=wt_act, worktree_path=wt_path)
                    if res.ok:
                        section(f"git worktree {wt_act}")
                        con.print(res.output)
                    else:
                        err(res.message)
                else:
                    warn(
                        "usage: /git status · /git diff · /git commit <msg> · /git worktree <list|add|remove>"
                    )

            elif lo.startswith("/save "):
                fname = raw[6:].strip()
                try:
                    self.session.save(fname)
                    ok(f"saved → {fname}")
                except Exception as e:
                    err(str(e))

            # ── load ─────────────────────────────────────────────────────
            elif lo.startswith("/load "):
                fname = raw[6:].strip()
                try:
                    self.session = Session.load(fname)
                    ok(f"loaded {fname}  ·  {self.session.user_turns} turns")
                except Exception as e:
                    err(str(e))

            # ── chat multiplexer ─────────────────────────────────────────
            elif lo == "/new" or lo == "/chat new":
                self.session = Session()
                import time

                self.session.name = f"chat_{int(time.time())}"
                ok("started new chat session")

            elif lo.startswith("/fork"):
                import time
                import copy

                parts = raw.split()
                rewind_count = 0
                if len(parts) > 1 and parts[1].isdigit():
                    rewind_count = int(parts[1])

                new_session = copy.deepcopy(self.session)
                new_session.name = f"chat_{int(time.time())}"

                for _ in range(rewind_count):
                    new_session.rewind()

                self.session = new_session
                self.session._autosave()

                if rewind_count > 0:
                    ok(
                        f"forked and rewound {rewind_count} turns -> {self.session.name}"
                    )
                else:
                    ok(f"forked session -> {self.session.name}")

            elif lo == "/compact":
                import re

                new_msgs = []
                for m in self.session.messages:
                    if m.get("role") == "system":
                        new_msgs.append(m)
                        continue

                    content = m.get("content", "")

                    # Drop raw tool return values
                    if m.get("role") == "user" and (
                        content.startswith("[✓")
                        or content.startswith("[✗")
                        or content.startswith("[TOOL ERROR]")
                        or content.startswith("[image:")
                    ):
                        continue

                    # Strip tool calls from assistant messages to keep just reasoning
                    if m.get("role") == "assistant" and "<tool>" in content:
                        cleaned = re.sub(
                            r"<tool>.*?</tool>",
                            "[TOOL COMPACTED]",
                            content,
                            flags=re.DOTALL,
                        )
                        cleaned = re.sub(
                            r"<code>.*?</code>", "", cleaned, flags=re.DOTALL
                        )
                        cleaned = re.sub(
                            r"<path>.*?</path>", "", cleaned, flags=re.DOTALL
                        )
                        cleaned = re.sub(
                            r"<query>.*?</query>", "", cleaned, flags=re.DOTALL
                        )
                        new_msgs.append(
                            {"role": "assistant", "content": cleaned.strip()}
                        )
                    else:
                        new_msgs.append(m)

                dropped = len(self.session.messages) - len(new_msgs)
                self.session.messages = new_msgs
                self.session._autosave()
                ok(
                    f"compacted context window (stripped {dropped} tool results & compress tools)"
                )

            elif lo == "/chats":
                import json

                chats_dir = os.path.expanduser("~/.config/dct/chats")
                os.makedirs(chats_dir, exist_ok=True)
                files = sorted(
                    [f for f in os.listdir(chats_dir) if f.endswith(".json")],
                    reverse=True,
                )
                if not files:
                    con.print(f"  [{C['dim']}]no saved chats found[/{C['dim']}]")
                    continue
                section("saved chats")
                for i, f in enumerate(files):
                    p = os.path.join(chats_dir, f)
                    try:
                        with open(p) as fh:
                            d = json.load(fh)
                            title = d.get("name", f)
                            msgs = d.get("messages", [])
                            # Find first user message for preview
                            preview = "<empty>"
                            for m in msgs:
                                if m.get("role") == "user":
                                    preview = m["content"][:60] + (
                                        "..." if len(m["content"]) > 60 else ""
                                    )
                                    break

                            if self.session.name == title:
                                con.print(
                                    f"  [{C['ok']}]* {i}[/{C['ok']}]  [{C['fg']}]{title}[/{C['fg']}]  [{C['dim']}]{preview}[/{C['dim']}]"
                                )
                            else:
                                con.print(
                                    f"  [{C['accent']}]{i}[/{C['accent']}]  {title}  [{C['dim']}]{preview}[/{C['dim']}]"
                                )
                    except Exception:
                        pass
                con.print(f"  [{C['dim']}]use /chat switch <id> to load[/{C['dim']}]")

            elif lo.startswith("/chat switch "):
                idx_str = raw[13:].strip()

                chats_dir = os.path.expanduser("~/.config/dct/chats")
                os.makedirs(chats_dir, exist_ok=True)
                files = sorted(
                    [f for f in os.listdir(chats_dir) if f.endswith(".json")],
                    reverse=True,
                )
                try:
                    idx = int(idx_str)
                    if idx < 0 or idx >= len(files):
                        err("invalid chat id")
                        continue

                    fname = files[idx]
                    self.session = Session.load(os.path.join(chats_dir, fname))
                    ok(f"loaded chat: {fname} ({self.session.user_turns} turns)")
                except Exception as e:
                    err(f"failed to switch chat: {e}")

            # ── agent mode ───────────────────────────────────────────────
            elif lo in ("/agent", "/agent toggle"):
                self.agent_mode = not self.agent_mode
                state = (
                    f"[{C['ok']}]ON[/{C['ok']}]"
                    if self.agent_mode
                    else f"[{C['dim']}]OFF[/{C['dim']}]"
                )
                ok(f"agent mode {state}")
                if self.agent_mode:
                    hint("model can now run code, read/write files, search the web")
                    hint("type /help agent for details")

            elif lo == "/agent status":
                state = "ON" if self.agent_mode else "OFF"
                info(f"agent mode: {state}")

            # ── config ──────────────────────────────────────────────────
            elif lo == "/config":
                info("config (~/.config/dct/config.json):")
                for k in [
                    "default_server",
                    "default_model",
                    "agent_enabled",
                    "max_agent_turns",
                    "history_limit",
                    "no_probe_on_start",
                    "auto_probe_interval",
                    "enable_tracing",
                    "enable_persona",
                    "temperature",
                    "top_p",
                    "max_tokens",
                    "custom_skills",
                    "squads",
                    "mcp_servers",
                ]:
                    v = self.config.get(k)
                    con.print(
                        f"  [{C['dim']}]{k}[/{C['dim']}] = [{C['fg']}]{v!r}[/{C['fg']}]"
                    )

            elif lo.startswith("/config set "):
                rest = raw[12:].strip()
                parts_cfg = rest.split(None, 1)
                if len(parts_cfg) < 2:
                    warn("usage: /config set <key> <value>")
                    continue
                key, raw_val = parts_cfg[0], parts_cfg[1]
                # Coerce bool/int
                if raw_val.lower() in ("true", "yes", "on"):
                    val = True
                elif raw_val.lower() in ("false", "no", "off"):
                    val = False
                elif raw_val.isdigit():
                    val = int(raw_val)
                else:
                    val = raw_val
                try:
                    self.config.set(key, val)
                    self.config.save()
                    ok(f"config {key} = {val!r}")
                except Exception as e:
                    err(f"failed to set config: {e}")

            # ── trace toggle ─────────────────────────────────────────────
            elif lo == "/trace":
                current = self.config.get("enable_tracing", False)
                new_val = not current
                self.config.set("enable_tracing", new_val)
                self.config.save()
                state_str = "ON" if new_val else "OFF"
                color = C["ok"] if new_val else C["warn"]
                con.print(
                    f"  [{color}]tracing {state_str}[/{color}]  "
                    f"[{C['dim']}](logs: ~/.config/dct/transcripts/)[/{C['dim']}]"
                )

            # ── tasks ─────────────────────────────────────────────────────
            elif lo == "/verbose":
                from dct.core.config import Config

                cfg = Config()
                is_verb = not cfg.get("verbose", False)
                cfg.set("verbose", is_verb)
                con.print(
                    f"  [{C['ok']}]Verbose mode {'enabled' if is_verb else 'disabled'}[/{C['ok']}]"
                )

            elif lo == "/tasks":
                from dct.tools.tasks import get_tracker

                summary = get_tracker().summary()
                con.print(f"\n[{C['accent']}]{summary}[/{C['accent']}]\n")

            # ── goal mode ────────────────────────────────────────────────
            elif lo.startswith("/goal ") or lo == "/goal":
                goal_text = raw[5:].strip()
                if not goal_text:
                    warn("usage: /goal <goal description>")
                    continue
                self._run_goal_mode(goal_text)

            # ── direct run ───────────────────────────────────────────────
            elif lo.startswith("/run "):
                toks = parts[1:]
                if len(toks) < 2:
                    warn("usage: /run <python|bash|shell> <code>")
                    continue
                lang = toks[0]
                code = raw.split(None, 2)[2] if len(parts) > 2 else ""
                result = dispatch(lang, code)
                show_exec_result(result)

            elif lo.startswith("/vision ") or lo.startswith("/image "):
                rest = raw.split(None, 1)
                if len(rest) < 2:
                    warn("usage: /vision <image_path> <prompt>")
                    continue
                img_path = rest[1].split(None, 1)[0]
                prompt = rest[1][len(img_path) :].strip()
                if not prompt:
                    warn("usage: /vision <image_path> <prompt>")
                    continue
                from dct.tools.image import read_image

                img = read_image(img_path)
                if not img.ok:
                    err(img.message)
                    continue
                if not self.active:
                    err("no active server — /use <alias> first")
                    continue
                con.print(
                    f"  [{C['dim']}]image: {img.path} ({img.mime_type})[/{C['dim']}]"
                )
                con.print(f"  [{C['dim']}]asking {self.model}…[/{C['dim']}]")
                msgs = [{"role": "user", "content": prompt}]
                try:
                    for chunk in chat_stream(
                        self.active, self.model, msgs, images=[img.data_url]
                    ):
                        con.print(f"[{C['fg']}]{chunk}[/{C['fg']}]", end="")
                    con.print()
                except Exception as e:
                    err(str(e))

            # ── direct read ──────────────────────────────────────────────
            elif lo.startswith("/read "):
                path = raw[6:].strip()
                r = read_file(path)
                if not r.ok:
                    err(r.message)
                    continue
                # Print header with metadata
                total = getattr(r, "total_lines", 0)
                size = getattr(r, "file_size", 0)
                header = f"file: {r.path}"
                if total:
                    header += f"  ({total} lines"
                    if size:
                        header += f", {fmt_size(size)}"
                    header += ")"
                section(header)
                # Content already has line numbers from read_file()
                lines = r.content.splitlines()
                for line in lines:
                    con.print(f"  [{C['fg']}]{line}[/{C['fg']}]")

            # ── direct write ─────────────────────────────────────────────
            elif lo.startswith("/write "):
                path = raw[7:].strip()
                con.print(
                    f"  [{C['dim']}]paste content, end with a line containing only ///) [/{C['dim']}]"
                )
                lines = []
                while True:
                    try:
                        line = input()
                    except EOFError:
                        break
                    if line.rstrip() == "///":
                        break
                    lines.append(line)
                content = "\n".join(lines)
                r = write_file(path, content)
                if not r.ok:
                    err(r.message)
                else:
                    ok(f"written: {r.path}")
                    show_diff(r.diff)

            # ── fetch ────────────────────────────────────────────────────
            elif lo.startswith("/fetch "):
                url = raw[7:].strip()
                con.print(f"  [{C['dim']}]fetching {url}…[/{C['dim']}]")
                r = fetch_url(url)
                if not r.ok:
                    err(r.message)
                    continue
                section(f"fetch: {r.title or r.url}")
                con.print(f"[{C['fg']}]{r.content[:4000]}[/{C['fg']}]")

            # ── search ───────────────────────────────────────────────────
            elif lo.startswith("/search "):
                query = raw[8:].strip()
                con.print(f"  [{C['dim']}]searching: {query}…[/{C['dim']}]")
                results = search_ddg(query)
                if not results:
                    warn("no results")
                    continue
                section(f"search: {query}")
                for i, res in enumerate(results, 1):
                    con.print(
                        f"  [{C['accent']}]{i}.[/{C['accent']}] [{C['fg']}]{res['title']}[/{C['fg']}]\n"
                        f"     [{C['dim']}]{res['url']}[/{C['dim']}]\n"
                        f"     [{C['muted']}]{res['snippet']}[/{C['muted']}]"
                        if i <= 5
                        else f"  [{C['dim']}]{i}. {res['title']}[/{C['dim']}]"
                    )

            # ── broadcast ────────────────────────────────────────────────
            elif lo.startswith("/broadcast ") or lo.startswith("/bc "):
                cut = 11 if lo.startswith("/broadcast ") else 4
                msg_txt = raw[cut:].strip()
                if not msg_txt:
                    warn("usage: /broadcast <message>")
                    continue
                self._broadcast(msg_txt)

            # ── btw ──────────────────────────────────────────────────────
            elif lo.startswith("/btw "):
                msg_txt = raw[5:].strip()
                if not msg_txt:
                    warn("usage: /btw <question>")
                    continue
                self._btw(msg_txt)

            # ── unknown command ───────────────────────────────────────────
            elif raw.startswith("/"):
                warn(f"unknown command: {parts[0]}")
                hint("type /help for all commands")

            # ── regular chat message ──────────────────────────────────────
            else:
                self._chat(raw)

    # ── Chat ────────────────────────────────────────────────────────────────
    def _chat(self, user_text: str):
        if not self.active:
            err("no active server. /add <host> <port> [alias]")
            return

        # Auto-failover if offline
        if self.active.status == "offline":
            warn(f"{self.active.alias} offline — reprobing…")
            probe_server(self.active)
            self.registry.save()
            if self.active.status != "online":
                fallback = self.registry.first_online()
                if fallback:
                    warn(f"failover → {fallback.alias}")
                    self.active = fallback
                    self.model = self.active.best_model(self.model)
                else:
                    err("all servers offline")
                    return

        self.session.add("user", user_text)
        write_trace_entry(self.session, "user_message", {"content": user_text})
        messages = self.session.as_messages()

        if self.agent_mode:
            self._run_agent(messages, user_text)
        else:
            self._stream_reply(messages)

    def _stream_reply(self, messages: list[dict]):
        """Stream a normal chat reply, append to session. Auto failover on network error."""
        if not self.active:
            err("No active server.")
            return
        con.print(
            f"\n  [{C['accent']}]DCT-AI[/{C['accent']}]"
            f"  [{C['dim']}]{self.active.alias} · {self.model} · {ts()}[/{C['dim']}]"
        )
        con.print(f"  [{C['dim']}]{'─' * 66}[/{C['dim']}]")
        con.print("  ", end="")
        full = ""

        while True:
            status = con.status(
                f"[{C['dim']}]{get_funny_thinking_msg()}[/{C['dim']}]",
                spinner="dots",
            )
            status.start()
            first_chunk = True
            try:
                chunks = []
                for chunk in chat_stream(self.active, self.model, messages):
                    if first_chunk:
                        status.stop()
                        first_chunk = False
                    con.print(f"[{C['fg']}]{chunk}[/{C['fg']}]", end="")
                    chunks.append(chunk)
                full += "".join(chunks)
                break  # Success!
            except KeyboardInterrupt:
                status.stop()
                con.print(f"\n  [{C['dim']}]cancelled[/{C['dim']}]")
                break
            except Exception as e:
                status.stop()
                import httpx

                if isinstance(e, httpx.RequestError):
                    warn(f"\nConnection to {self.active.alias} lost mid-stream.")
                    # Re-probe and find a fallback
                    probe_server(self.active)
                    self.registry.save()
                    fallback = self.registry.first_online()
                    if fallback and fallback != self.active:
                        self.active = fallback
                        self.model = self.active.best_model(self.model)
                        warn(f"Failing over to {self.active.alias} · {self.model}...")
                        con.print(
                            f"\n  [{C['dim']}]{chr(9472) * 66}[/{C['dim']}]\n  ",
                            end="",
                        )
                        continue  # Retry with new server
                    else:
                        err("All servers offline. Cannot complete request.")
                        break
                else:
                    con.print(f"\n  [{C['err']}]{str(e)}[/{C['err']}]")
                    break
            finally:
                status.stop()

        con.print()
        if full:
            self.session.add("assistant", full)
            write_trace_entry(self.session, "model_response", {"content": full})

    def _run_agent(self, messages: list[dict], user_text: str):
        """Run the agentic loop."""
        from dct.agent.codeagent import (
            CodeAgent,
            get_system_prompt,
            MAX_AGENT_TURNS as MAX_AGENT_TURNS_DEFAULT,
        )

        if not self.active:
            err("No active server.")
            return

        # Always inject the dynamic tool prompt; merge user system prompt as
        # additional preferences so models always receive tool instructions.
        dynamic_prompt = get_system_prompt(
            self.session, user_system_prompt=self.session.system_prompt or ""
        )
        system_msg = {"role": "system", "content": dynamic_prompt}
        non_system_msgs = [m for m in messages if m.get("role") != "system"]
        agent_msgs = [system_msg] + non_system_msgs

        con.print(
            f"\n  [{C['purple']}][AGENT MODE][/{C['purple']}]  [{C['dim']}]{self.active.alias} · {self.model} · {self.session.mode.upper()} MODE[/{C['dim']}]"
        )

        def _on_text(chunk: str):
            con.print(f"[{C['fg']}]{chunk}[/{C['fg']}]", end="")

        def _on_tool(tool_name: str, args_str: str):
            from rich.panel import Panel
            from rich.syntax import Syntax
            from dct.core.config import Config
            import ast

            con.print()
            try:
                call = ast.literal_eval(args_str)
            except Exception:
                call = {}

            content = ""
            lang = "text"
            if "code" in call:
                content = call["code"]
                lang = "python" if tool_name == "run_python" else "bash"
            elif "command" in call:
                content = call["command"]
                lang = "bash"
            elif "path" in call:
                content = f"Path: {call['path']}"
                if "content" in call:
                    content += f"\n\n{call['content']}"
            elif "url" in call:
                content = call["url"]
            elif "query" in call:
                content = call["query"]
            elif args_str:
                content = args_str

            if content:
                is_verbose = Config().get("verbose", False)
                lines = content.splitlines()
                if not is_verbose and len(lines) > 10:
                    content = (
                        "\n".join(lines[:10])
                        + f"\n\n... [{len(lines) - 10} more lines hidden. Use /verbose to show full]"
                    )

                if lang in ("python", "bash"):
                    display_content = Syntax(
                        content, lang, theme="monokai", word_wrap=True
                    )
                else:
                    display_content = content

                panel = Panel(
                    display_content,
                    title=f"[{C['yellow']}]⚡ Tool:[/{C['yellow']}] [{C['fg']}]{tool_name}[/{C['fg']}]",
                    border_style="yellow",
                    expand=False,
                )
                con.print(panel)
            else:
                con.print(
                    f"\n  [{C['yellow']}]⚡ tool:[/{C['yellow']}] [{C['fg']}]{tool_name}[/{C['fg']}]"
                )

        def _on_result(tool_name: str, result: str):
            from rich.panel import Panel
            from dct.core.config import Config

            is_verbose = Config().get("verbose", False)
            lines = result.splitlines()
            if not is_verbose and len(lines) > 15:
                content = (
                    "\n".join(lines[:15])
                    + f"\n\n... [{len(lines) - 15} more lines hidden. Use /verbose to show full output]"
                )
            else:
                content = result

            panel = Panel(
                content, title=f"Result: {tool_name}", border_style="blue", expand=False
            )
            con.print()
            con.print(panel)
            con.print(f"  [{C['dim']}]continuing…[/{C['dim']}]")
            con.print("  ", end="")

        from dct.core.config import Config

        agent = CodeAgent(
            server=self.active,
            model=self.model,
            session=self.session,
            stream_fn=chat_stream,
            on_text=_on_text,
            on_tool=_on_tool,
            on_result=_on_result,
            max_turns=int(
                Config().get("max_agent_turns", MAX_AGENT_TURNS_DEFAULT)
            ),
        )
        con.print("  ", end="")
        try:
            final = agent.run(agent_msgs)
            con.print()
            if final:
                self.session.add("assistant", final)
        except KeyboardInterrupt:
            con.print(f"\n  [{C['warn']}]agent interrupted[/{C['warn']}]")
        except Exception as e:
            con.print()
            err(str(e))

    def _handle_sim_cmd(self, args_str: str):
        """Handle /sim subcommands for Self-Improvement Memory (SIM)."""
        from rich.table import Table
        from dct.core.sim import get_sim_store, TRANSFER_CONDITIONS
        from dct.core.theme import con, C

        store = get_sim_store()
        parts = args_str.split()
        sub = parts[0].lower() if parts else "show"

        if sub == "show":
            if not store.problems:
                info("Self-Improvement Memory is empty")
                return
            tbl = Table(title="Self-Improvement Memory (SIM)", show_lines=True)
            tbl.add_column("ID", style=C["accent"], no_wrap=True)
            tbl.add_column("Root Cause", style=C["fg"])
            tbl.add_column("Opened", justify="right", style=C["dim"])
            tbl.add_column("Attempts", justify="right")
            tbl.add_column("Latest Outcome", style=C["dim"])
            for p in store.problems:
                latest = (
                    f"r{p.attempts[-1].round}: {p.attempts[-1].passed}/{p.attempts[-1].total} "
                    f"({'accepted' if p.attempts[-1].accepted else 'rejected'})"
                    if p.attempts
                    else "-"
                )
                tbl.add_row(
                    p.id,
                    p.name,
                    str(p.opened_round),
                    str(len(p.attempts)),
                    latest,
                )
            con.print(tbl)
            if store.aliases:
                hint(
                    "aliases: "
                    + ", ".join(f"{k}->{v}" for k, v in sorted(store.aliases.items()))
                )
            return

        if sub == "prompt":
            con.print(store.format_for_prompt())
            return

        if sub == "run":
            if not self.active or not self.model:
                err("no active server/model for CRSI optimization")
                return
            import os
            import shlex
            from dct.agent.crsi import (
                CRSIEngine,
                HarnessState,
                LLMProposer,
                LLMSelector,
                WorkspaceHarnessEvaluator,
                make_dct_llm_fn,
            )

            tokens = shlex.split(args_str)[1:]
            rounds = 3
            file_list: list[str] = []
            cmd_parts: list[str] = []
            i = 0
            while i < len(tokens):
                if tokens[i] == "--rounds" and i + 1 < len(tokens):
                    rounds = max(1, int(tokens[i + 1]))
                    i += 2
                elif tokens[i] == "--files" and i + 1 < len(tokens):
                    file_list = [
                        f.strip() for f in tokens[i + 1].split(",") if f.strip()
                    ]
                    i += 2
                else:
                    cmd_parts.append(tokens[i])
                    i += 1
            eval_cmd = " ".join(cmd_parts).strip()
            if not eval_cmd or not file_list:
                warn(
                    "usage: /sim run --files f1,f2 [--rounds N] <eval_command>"
                )
                return
            harness_files: dict[str, str] = {}
            for fp in file_list:
                if os.path.exists(fp):
                    with open(fp, "r", encoding="utf-8") as fh:
                        harness_files[fp] = fh.read()
            if not harness_files:
                err("none of the specified --files exist")
                return

            llm_fn = make_dct_llm_fn(self.active, self.model)
            engine = CRSIEngine(
                evaluator=WorkspaceHarnessEvaluator(eval_cmd),
                proposer=LLMProposer(llm_fn),
                selector=LLMSelector(llm_fn),
                domain="workspace",
                benchmark=eval_cmd,
                policy=self.model,
            )
            res = engine.run(
                HarnessState(files=harness_files), sim=store, rounds=rounds
            )
            for fp, content in res.final_harness.files.items():
                parent = os.path.dirname(fp)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(fp, "w", encoding="utf-8") as fh:
                    fh.write(content)
            ok(
                f"CRSI complete: {res.initial_feedback.passed_count}/"
                f"{res.initial_feedback.total_count} -> "
                f"{res.final_feedback.passed_count}/"
                f"{res.final_feedback.total_count}"
            )
            return

        if sub == "clear":
            store.clear()
            ok("Self-Improvement Memory cleared")
            return

        if sub == "transfer":
            if len(parts) < 2:
                warn(
                    f"usage: /sim transfer <out.json> [{'|'.join(TRANSFER_CONDITIONS)}]"
                )
                return
            out_path = parts[1]
            condition = parts[2] if len(parts) > 2 else "full_sim"
            if condition not in TRANSFER_CONDITIONS:
                warn(f"invalid condition: {condition} (use {', '.join(TRANSFER_CONDITIONS)})")
                return
            store.transfer(
                source_run="dct",
                target_run=out_path,
                source_domain="default",
                condition=condition,
                path=out_path,
            )
            ok(f"transferred SIM ({condition}) to {out_path}")
            return

        warn("usage: /sim [show|prompt|transfer <file> [condition]|clear]")

    def _trigger_learn(self):
        """Run autonomous reflection and recursive learning."""
        from dct.core.theme import con, C

        prompt = (
            "Please review our entire conversation history. "
            "Reflect on what tasks you completed, what strategies succeeded, and which failed. "
            "Your goal is recursive self-improvement. Extract reusable workflows, rules, and crucial insights to prevent repeating past mistakes.\n\n"
            "CRITICALLY: Categorize your findings and save them appropriately using `<tool>core_memory_manage</tool>`:\n"
            "1. <section>project</section>: For codebase-specific mistakes, repo architecture, local build commands, or folder structures.\n"
            "2. <section>user</section>: For my personal preferences, how I like code written, or communication styles.\n"
            "3. <section>memory</section>: For general software engineering lessons or cross-project facts you learned.\n"
            "4. <section>soul</section>: If you need to change your core behavioral directives.\n\n"
            "Do NOT invent insights, only reflect on what actually happened."
        )
        con.print(
            f"  [{C['dim']}]triggering autonomous recursive learning...[/{C['dim']}]"
        )
        self.session.add("user", prompt)
        self._run_agent(self.session.messages, prompt)

    def _run_goal_mode(self, goal_text: str):
        """Run agent continuously until it is finished."""
        if not self.active:
            err("No active server.")
            return

        from dct.agent.codeagent import CodeAgent, get_system_prompt
        from dct.core.theme import con, C, ok, warn

        con.print(
            Panel(
                f"[{C['purple']}]Goal:[/{C['purple']}] [{C['fg']}]{goal_text}[/{C['fg']}]\n"
                f"[{C['dim']}]Running autonomously until <tool>DONE</tool> is emitted. Press Ctrl+C to cancel.[/{C['dim']}]",
                border_style=C["purple"],
                title=f"[{C['purple']}]GOAL MODE ACTIVE[/{C['purple']}]",
                title_align="left",
            )
        )

        self.agent_mode = True
        self.session.add("user", goal_text)

        iteration = 1
        max_iterations = 10

        # Define callbacks once outside the loop
        def _on_text(chunk: str):
            con.print(f"[{C['fg']}]{chunk}[/{C['fg']}]", end="")

        def _on_tool(tool_name: str, args_str: str):
            from rich.panel import Panel
            from rich.syntax import Syntax
            from dct.core.config import Config
            import ast

            con.print()
            try:
                call = ast.literal_eval(args_str)
            except Exception:
                call = {}

            content = ""
            lang = "text"
            if "code" in call:
                content = call["code"]
                lang = "python" if tool_name == "run_python" else "bash"
            elif "command" in call:
                content = call["command"]
                lang = "bash"
            elif "path" in call:
                content = f"Path: {call['path']}"
                if "content" in call:
                    content += f"\n\n{call['content']}"
            elif "url" in call:
                content = call["url"]
            elif "query" in call:
                content = call["query"]
            elif args_str:
                content = args_str

            if content:
                is_verbose = Config().get("verbose", False)
                lines = content.splitlines()
                if not is_verbose and len(lines) > 10:
                    content = (
                        "\n".join(lines[:10])
                        + f"\n\n... [{len(lines) - 10} more lines hidden. Use /verbose to show full]"
                    )

                if lang in ("python", "bash"):
                    display_content = Syntax(
                        content, lang, theme="monokai", word_wrap=True
                    )
                else:
                    display_content = content

                panel = Panel(
                    display_content,
                    title=f"[{C['yellow']}]⚡ Tool:[/{C['yellow']}] [{C['fg']}]{tool_name}[/{C['fg']}]",
                    border_style="yellow",
                    expand=False,
                )
                con.print(panel)
            else:
                con.print(
                    f"\n  [{C['yellow']}]⚡ tool:[/{C['yellow']}] [{C['fg']}]{tool_name}[/{C['fg']}]"
                )

        def _on_result(tool_name: str, result: str):
            from rich.panel import Panel
            from dct.core.config import Config

            is_verbose = Config().get("verbose", False)
            lines = result.splitlines()
            if not is_verbose and len(lines) > 15:
                content = (
                    "\n".join(lines[:15])
                    + f"\n\n... [{len(lines) - 15} more lines hidden. Use /verbose to show full output]"
                )
            else:
                content = result

            panel = Panel(
                content, title=f"Result: {tool_name}", border_style="blue", expand=False
            )
            con.print()
            con.print(panel)
            con.print(f"  [{C['dim']}]continuing…[/{C['dim']}]")
            con.print("  ", end="")

        while iteration <= max_iterations:
            messages = self.session.as_messages()
            dynamic_prompt = get_system_prompt(
                self.session,
                user_system_prompt=self.session.system_prompt or "",
            )
            system_msg = {"role": "system", "content": dynamic_prompt}
            non_system_msgs = [m for m in messages if m.get("role") != "system"]
            agent_msgs = [system_msg] + non_system_msgs

            con.print(
                f"\n  [{C['purple']}][GOAL MODE ITERATION {iteration}][/{C['purple']}]  [{C['dim']}]{self.active.alias} · {self.model} · {self.session.mode.upper()} MODE[/{C['dim']}]"
            )

            agent = CodeAgent(
                server=self.active,
                model=self.model,
                session=self.session,
                stream_fn=chat_stream,
                on_text=_on_text,
                on_tool=_on_tool,
                on_result=_on_result,
            )

            con.print("  ", end="")
            try:
                final = agent.run(agent_msgs)
                con.print()
                if final:
                    self.session.add("assistant", final)

                # Check if the agent called DONE
                if "<tool>DONE</tool>" in final:
                    ok("Goal achieved successfully!")
                    break

                # If not done, auto-inject continue prompt and increment iteration
                iteration += 1
                if iteration <= max_iterations:
                    self.session.add(
                        "user",
                        "[GOAL MODE CONTINUE] You have not yet called <tool>DONE</tool>. "
                        "Please continue working on the goal until it is fully finished.",
                    )
                else:
                    warn("Reached maximum goal iterations safety limit. Stopping.")
            except KeyboardInterrupt:
                con.print(f"\n  [{C['dim']}]Goal cancelled by user.[/{C['dim']}]")
                break
            except Exception as e:
                con.print(f"\n  [{C['err']}][GOAL ERROR]: {str(e)}[/{C['err']}]")
                break

        # After goal finishes, explicitly run the learning loop
        self._trigger_learn()

    def _btw(self, msg_txt: str):
        """Ask a side question using current context without modifying session history."""
        if not self.active:
            err("No active server.")
            return

        # Build message history with the side question appended
        messages = self.session.as_messages() + [{"role": "user", "content": msg_txt}]

        con.print(
            f"\n  [{C['purple']}][BTW MODE][/{C['purple']}]  [{C['dim']}]{self.active.alias} · {self.model} · {ts()}[/{C['dim']}]"
        )
        con.print(f"  [{C['dim']}]{'─' * 66}[/{C['dim']}]")
        con.print("  ", end="")

        full = ""
        while True:
            status = con.status(
                f"[{C['dim']}]{get_funny_thinking_msg()}[/{C['dim']}]",
                spinner="dots",
            )
            status.start()
            first_chunk = True
            try:
                chunks = []
                for chunk in chat_stream(self.active, self.model, messages):
                    if first_chunk:
                        status.stop()
                        first_chunk = False
                    con.print(f"[{C['fg']}]{chunk}[/{C['fg']}]", end="")
                    chunks.append(chunk)
                full += "".join(chunks)
                break  # Success!
            except KeyboardInterrupt:
                status.stop()
                con.print(f"\n  [{C['dim']}]cancelled[/{C['dim']}]")
                break
            except Exception as e:
                status.stop()
                import httpx

                if isinstance(e, httpx.RequestError):
                    warn(f"\nConnection to {self.active.alias} lost mid-stream.")
                    # Re-probe and find a fallback
                    probe_server(self.active)
                    self.registry.save()
                    fallback = self.registry.first_online()
                    if fallback and fallback != self.active:
                        self.active = fallback
                        self.model = self.active.best_model(self.model)
                        warn(f"Failing over to {self.active.alias} · {self.model}...")
                        con.print(
                            f"\n  [{C['dim']}]{chr(9472) * 66}[/{C['dim']}]\n  ",
                            end="",
                        )
                        continue  # Retry with new server
                    else:
                        err("All servers offline. Cannot complete request.")
                        break
                else:
                    con.print(f"\n  [{C['err']}]{str(e)}[/{C['err']}]")
                    break
            finally:
                status.stop()
        con.print()

    # ── Broadcast ────────────────────────────────────────────────────────────
    def _broadcast(self, msg_text: str):
        targets = self.registry.online()
        if not targets:
            err("no online servers to broadcast to")
            return

        section(f"broadcast → {len(targets)} server(s)")
        replies: dict[str, str] = {}
        lock = threading.Lock()

        def _send(s: Server):
            m = s.best_model(self.model)
            msgs = self.session.as_messages() + [{"role": "user", "content": msg_text}]
            full = ""
            con.print(
                f"\n  [{C['accent']}]{s.alias}[/{C['accent']}]"
                f"  [{C['dim']}]{s.host}:{s.port} · {m} · {ts()}[/{C['dim']}]"
            )
            con.print(f"  [{C['dim']}]{'─' * 66}[/{C['dim']}]")
            con.print("  ", end="")
            try:
                chunks = []
                for chunk in chat_stream(s, m, msgs):
                    con.print(f"[{C['fg']}]{chunk}[/{C['fg']}]", end="")
                    chunks.append(chunk)
                full += "".join(chunks)
                con.print()
            except Exception as e:
                con.print()
                err(f"[{s.alias}] {e}")
            with lock:
                replies[s.alias] = full

        threads = [
            threading.Thread(target=_send, args=(s,), daemon=True) for s in targets
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        con.print()
        info(
            f"broadcast complete — {len([r for r in replies.values() if r])} replies received"
        )

    # ── Pull with progress ───────────────────────────────────────────────────
    def _pull(self, srv: Server, model_name: str):
        fg = C["fg"]
        con.print(
            f"\n  [{C['accent']}]pull[/{C['accent']}] [{fg}]{model_name}[/{fg}] → {server_tag(srv)}\n"
        )
        try:
            last_status = ""
            for chunk in pull_stream(srv, model_name):
                status = chunk.get("status", "")
                total = chunk.get("total", 0)
                done = chunk.get("completed", 0)
                if total and done:
                    pct = int(done / total * 100)
                    bar = "█" * (pct // 4) + "░" * (25 - pct // 4)
                    con.print(
                        f"  [{C['dim']}]{bar}[/{C['dim']}] [{C['fg']}]{pct}%[/{C['fg']}]",
                        end="\r",
                    )
                elif status and status != last_status:
                    con.print(f"\n  [{C['dim']}]{status}[/{C['dim']}]", end="")
                    last_status = status
                if chunk.get("status") == "success":
                    con.print()
                    ok(f"{model_name} ready on {srv.alias}")
                    probe_server(srv)
                    self.registry.save()
                    break
        except KeyboardInterrupt:
            warn("pull cancelled")
        except Exception as e:
            err(str(e))
        con.print()
