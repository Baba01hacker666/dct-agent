"""
dct.agent.tool_schemas
OpenAI-compatible JSON schemas for native tool calling.
"""

from __future__ import annotations

READ_ONLY_TOOLS: frozenset[str] = frozenset(
    {
        "read_file",
        "read_image",
        "list_dir",
        "tree",
        "glob",
        "grep",
        "repo_map",
        "goto_definition",
        "find_references",
        "fetch_url",
        "web_extract",
        "web_search",
        "get_cwd",
        "git_status",
        "git_diff",
        "task_list",
        "task_get",
        "bg_status",
        "list_subagents",
        "skill_list",
        "memory_search",
        "tool_search",
        "mcp_list",
    }
)

_ARG_ALIASES: dict[str, tuple[str, ...]] = {
    "code": ("command", "content"),
    "path": ("file",),
}


def _fn(
    name: str,
    description: str,
    properties: dict | None = None,
    required: list[str] | None = None,
) -> dict:
    """Build an OpenAI-style function tool schema."""
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties or {},
                "required": required or [],
            },
        },
    }


def get_native_tool_schemas() -> list[dict]:
    """Return per-tool native JSON schemas plus the `dct_tool` fallback."""
    return [
        _fn(
            "run_python",
            "Execute Python 3 code locally.",
            {
                "code": {"type": "string", "description": "Python 3 code."},
                "background": {
                    "type": "boolean",
                    "description": "Run in background if true.",
                },
            },
            ["code"],
        ),
        _fn(
            "run_bash",
            "Execute a bash script locally.",
            {
                "code": {"type": "string", "description": "Bash script."},
                "background": {
                    "type": "boolean",
                    "description": "Run in background if true.",
                },
            },
            ["code"],
        ),
        _fn(
            "run_shell",
            "Run a shell command locally.",
            {
                "code": {"type": "string", "description": "Shell command."},
                "background": {
                    "type": "boolean",
                    "description": "Run in background if true.",
                },
            },
            ["code"],
        ),
        _fn(
            "read_file",
            "Read a text file, optionally by line range or tail.",
            {
                "path": {"type": "string", "description": "File path."},
                "start_line": {
                    "type": "integer",
                    "description": "1-based start line.",
                },
                "end_line": {
                    "type": "integer",
                    "description": "1-based end line.",
                },
                "tail": {
                    "type": "integer",
                    "description": "Read last N lines.",
                },
            },
            ["path"],
        ),
        _fn(
            "write_file",
            "Create or overwrite a file with full contents.",
            {
                "path": {"type": "string", "description": "File path."},
                "code": {"type": "string", "description": "Full file text."},
            },
            ["path", "code"],
        ),
        _fn(
            "patch_file",
            "Replace a unique substring in a file.",
            {
                "path": {"type": "string", "description": "File path."},
                "old": {
                    "type": "string",
                    "description": "Exact existing text to replace.",
                },
                "new": {
                    "type": "string",
                    "description": "Replacement text.",
                },
            },
            ["path", "old", "new"],
        ),
        _fn(
            "multi_patch_file",
            "Apply multiple non-contiguous find+replace patches to a file.",
            {
                "path": {"type": "string", "description": "File path."},
                "patches": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "old": {"type": "string"},
                            "new": {"type": "string"},
                        },
                        "required": ["old", "new"],
                    },
                    "description": "List of {old, new} patch objects.",
                },
            },
            ["path", "patches"],
        ),
        _fn(
            "list_dir",
            "List files and directories at a path.",
            {"path": {"type": "string", "description": "Directory path."}},
            ["path"],
        ),
        _fn(
            "tree",
            "Show a directory tree.",
            {"path": {"type": "string", "description": "Root directory."}},
            ["path"],
        ),
        _fn(
            "glob",
            "Find files matching a glob pattern.",
            {
                "pattern": {"type": "string", "description": "Glob pattern."},
                "path": {"type": "string", "description": "Search root."},
            },
            ["pattern"],
        ),
        _fn(
            "grep",
            "Search files with ripgrep regex.",
            {
                "pattern": {"type": "string", "description": "Regex pattern."},
                "path": {"type": "string", "description": "Search path."},
                "glob": {"type": "string", "description": "File filter glob."},
                "output_mode": {
                    "type": "string",
                    "description": "content, files_with_matches, or count.",
                },
                "context": {
                    "type": "integer",
                    "description": "Context lines around matches.",
                },
                "head_limit": {
                    "type": "integer",
                    "description": "Max output lines.",
                },
            },
            ["pattern"],
        ),
        _fn(
            "repo_map",
            "Generate a semantic map of classes and functions.",
            {"path": {"type": "string", "description": "Directory path."}},
        ),
        _fn(
            "goto_definition",
            "Find definition of a symbol at file/line/column.",
            {
                "path": {"type": "string"},
                "line": {"type": "integer"},
                "column": {"type": "integer"},
            },
            ["path", "line", "column"],
        ),
        _fn(
            "find_references",
            "Find all references to a symbol at file/line/column.",
            {
                "path": {"type": "string"},
                "line": {"type": "integer"},
                "column": {"type": "integer"},
            },
            ["path", "line", "column"],
        ),
        _fn(
            "fetch_url",
            "Fetch a URL over HTTP/HTTPS.",
            {"url": {"type": "string", "description": "Target URL."}},
            ["url"],
        ),
        _fn(
            "web_extract",
            "Fetch a webpage and optionally extract via CSS selector.",
            {
                "url": {"type": "string"},
                "selector": {"type": "string"},
            },
            ["url"],
        ),
        _fn(
            "web_search",
            "Search the web via DuckDuckGo.",
            {"query": {"type": "string"}},
            ["query"],
        ),
        _fn("get_cwd", "Get the current working directory."),
        _fn(
            "ask_user",
            "Ask the user a clarifying question.",
            {
                "question": {"type": "string"},
                "choices": {"type": "string"},
            },
            ["question"],
        ),
        _fn(
            "git_status",
            "Check git repository status.",
            {"path": {"type": "string"}},
        ),
        _fn(
            "git_diff",
            "View staged or unstaged git diff.",
            {
                "path": {"type": "string"},
                "cached": {"type": "boolean"},
            },
        ),
        _fn(
            "git_commit",
            "Commit staged changes with a commit message.",
            {"message": {"type": "string"}},
            ["message"],
        ),
        _fn(
            "task_create",
            "Create and track a structured task.",
            {
                "subject": {"type": "string"},
                "description": {"type": "string"},
                "active_form": {"type": "string"},
            },
            ["subject"],
        ),
        _fn(
            "task_update",
            "Update a tracked task's status or details.",
            {
                "task_id": {"type": "string"},
                "status": {"type": "string"},
                "subject": {"type": "string"},
                "description": {"type": "string"},
            },
            ["task_id"],
        ),
        _fn("task_list", "List all tracked tasks and their status."),
        _fn(
            "task_get",
            "Get details of a tracked task.",
            {"task_id": {"type": "string"}},
            ["task_id"],
        ),
        _fn(
            "bg_status",
            "Check status and logs of a background task or subagent.",
            {"id": {"type": "string"}},
            ["id"],
        ),
        _fn(
            "bg_kill",
            "Terminate a running background task.",
            {"id": {"type": "string"}},
            ["id"],
        ),
        _fn(
            "bg_send_input",
            "Send stdin input to a running background task.",
            {
                "id": {"type": "string"},
                "input": {"type": "string"},
            },
            ["id", "input"],
        ),
        _fn("enter_plan_mode", "Enter PLAN mode before making edits."),
        _fn("exit_plan_mode", "Exit PLAN mode and unlock execution."),
        _fn("DONE", "Signal that the task is complete."),
        _fn(
            "dct_tool",
            "Fallback wrapper for any specialized tool in AVAILABLE TOOLS "
            "(e.g. mcp_call, run_subagent, skill_load, memory_search, etc.).",
            {
                "tool_name": {"type": "string", "description": "Tool name."},
                "kwargs": {
                    "type": "object",
                    "description": "Tool arguments.",
                },
            },
            ["tool_name", "kwargs"],
        ),
    ]


_SCHEMA_BY_NAME: dict[str, dict] = {
    t["function"]["name"]: t["function"] for t in get_native_tool_schemas()
}


def validate_tool_args(tool_name: str, call: dict) -> str | None:
    """Validate required arguments against the tool's schema.

    Returns an error string if validation fails, or `None` if valid.
    """
    fn = _SCHEMA_BY_NAME.get(tool_name)
    if not fn:
        return None
    required = fn.get("parameters", {}).get("required") or []
    missing = []
    for key in required:
        val = call.get(key)
        is_missing = val is None or (val == "" and key != "new")
        if is_missing:
            aliases = _ARG_ALIASES.get(key, ())
            if not any(call.get(a) not in (None, "") for a in aliases):
                missing.append(key)
    if missing:
        return (
            f"[TOOL ERROR] Missing required argument(s) for '{tool_name}': "
            f"{', '.join(missing)}."
        )
    return None
