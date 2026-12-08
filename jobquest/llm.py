"""LLM backend: the Claude Code CLI, driven headlessly.

Why the CLI and not the Anthropic SDK: the SDK bills API credits separately. `claude -p`
reuses the Claude Code login you already have, so the agent runs on your existing
subscription with nothing extra to pay for and no API key to manage.

Two things learned from measuring this, which shape the code below:

  1. Every headless call re-sends Claude Code's agent preamble (~7-12k cached tokens).
     That is fixed overhead per invocation, so the design is "few big calls", never
     "one small call per item" - website classification is batched into a single request.
  2. Asking for JSON gets you JSON-ish (`{ok: true}` - unquoted keys). Line-oriented
     `key=value` output parses reliably, so that is what the prompts ask for.

Tools are disabled and turns capped at 1: this is a text generator, not an agent. If the
CLI is missing or logged out, `available()` returns False and every caller falls back to
deterministic output.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import time

from . import config

log = logging.getLogger("jobquest.llm")

#: This is a pure text-generation backend - no file, shell or network access.
DISABLED_TOOLS = (
    "Bash,Read,Write,Edit,MultiEdit,Glob,Grep,WebFetch,WebSearch,"
    "Task,Agent,TodoWrite,NotebookEdit"
)

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_status: dict = {"checked_at": 0.0, "ok": False, "detail": "not checked yet"}
_CHECK_TTL = 60.0


def cli_path() -> str | None:
    configured = config.get("llm.cli_path")
    if configured:
        return configured
    return shutil.which("claude")


def model(purpose: str = "report") -> str:
    """Reports use a strong model; classification uses a cheap one."""
    key = "llm.model_fast" if purpose == "fast" else "llm.model"
    return str(config.get(key, "claude-haiku-4-5" if purpose == "fast" else "default"))


def available(force: bool = False) -> bool:
    if not config.get("llm.enabled", True):
        _status.update(ok=False, detail="disabled in settings.json", checked_at=time.time())
        return False

    if not force and time.time() - _status["checked_at"] < _CHECK_TTL:
        return _status["ok"]

    exe = cli_path()
    if not exe:
        _status.update(ok=False, detail="claude CLI not found on PATH", checked_at=time.time())
        return False

    try:
        proc = subprocess.run(
            [exe, "--version"], capture_output=True, text=True, timeout=30,
            creationflags=_NO_WINDOW,
        )
        ok = proc.returncode == 0
        detail = (proc.stdout or proc.stderr or "").strip() if ok else "claude --version failed"
        _status.update(ok=ok, detail=detail, checked_at=time.time())
    except (OSError, subprocess.SubprocessError) as exc:
        _status.update(ok=False, detail=f"could not run claude: {exc}", checked_at=time.time())

    return _status["ok"]


def status() -> dict:
    available()
    return {
        "ok": _status["ok"],
        "detail": _status["detail"],
        "model": model("report"),
        "backend": cli_path() or "claude (not found)",
    }


def generate(
    prompt: str, system: str | None = None, purpose: str = "report", timeout: float | None = None
) -> str | None:
    """One-shot completion via `claude -p`. Returns the text, or None on any failure.

    [timeout] overrides `llm.timeout_seconds` for jobs that are meant to take longer than a
    report paragraph - writing a whole study guide, for instance.
    """
    if not available():
        return None

    exe = cli_path()
    cmd = [
        exe, "-p",                       # no prompt argument: it is piped in on stdin
        "--output-format", "text",
        "--max-turns", "1",
        "--disallowedTools", DISABLED_TOOLS,
        # Drop Claude Code's dynamic preamble (git status, directory listings): it is
        # irrelevant here and is pure token overhead on every call.
        "--exclude-dynamic-system-prompt-sections",
    ]
    chosen = model(purpose)
    if chosen and chosen != "default":
        cmd += ["--model", chosen]
    if system:
        # Replace rather than append: this is not a coding session. Flattened to one line
        # for the same cmd.exe reason the prompt goes over stdin (see below).
        cmd += ["--system-prompt", " ".join(system.split())]

    try:
        # The prompt goes over STDIN, never as an argv element. On Windows the `claude`
        # launcher is a .CMD, so arguments pass through cmd.exe, which truncates them at
        # the first newline - a multi-line prompt silently arrives cut off at line one,
        # with a normal exit code and a confused-looking reply. stdin has no such problem.
        proc = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=float(timeout or config.get("llm.timeout_seconds", 180)),
            creationflags=_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        log.warning("claude -p timed out after %ss", config.get("llm.timeout_seconds", 180))
        _status.update(ok=False, detail="last call timed out", checked_at=time.time())
        return None
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("claude -p failed: %s", exc)
        _status.update(ok=False, detail=f"call failed: {exc}", checked_at=time.time())
        return None

    if proc.returncode != 0:
        err = (proc.stderr or "").strip()[:300]
        log.warning("claude -p exited %s: %s", proc.returncode, err)
        # A logged-out CLI is the common case worth naming explicitly.
        hint = "not logged in - run `claude` once to sign in" if "login" in err.lower() else err
        _status.update(ok=False, detail=hint or "non-zero exit", checked_at=time.time())
        return None

    return (proc.stdout or "").strip() or None
