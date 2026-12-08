"""Local LLM backend: Ollama running on this machine.

The point of this module is a guarantee, not a convenience: nothing sent through it can leave
the laptop. It only ever talks to a loopback address (127.0.0.1 / localhost / ::1) and refuses
any other `local_llm.url`, so a mistyped or malicious setting cannot quietly turn it into a
remote call. Compare llm.py, which drives the Claude CLI and therefore does send text to
Anthropic.

Models run on the CPU on this machine (no dedicated GPU), so calls are slow - tens of seconds
to a few minutes - and callers should treat them as background work.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import shutil
import subprocess
import time
from urllib.parse import urlparse

import httpx

from . import config

log = logging.getLogger("jobquest.llm_local")

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0)


class LocalLLMError(RuntimeError):
    """A readable reason the local model could not be used."""


def base_url() -> str:
    url = str(config.get("local_llm.url", "http://127.0.0.1:11434")).rstrip("/")
    host = urlparse(url).hostname or ""
    try:
        loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if not loopback:
        raise LocalLLMError(
            f"local_llm.url must point at this machine (127.0.0.1 or localhost), not {host!r}: "
            "this backend exists so that nothing leaves the laptop."
        )
    return url


def model_name() -> str:
    return str(config.get("local_llm.model", "gemma3:4b"))


def _tags(timeout: float = 3.0) -> list[str] | None:
    """Names of installed models, or None when the server isn't answering."""
    try:
        resp = httpx.get(f"{base_url()}/api/tags", timeout=timeout)
        resp.raise_for_status()
        return [m["name"] for m in resp.json().get("models", [])]
    except (httpx.HTTPError, ValueError, KeyError):
        return None


def _ollama_exe() -> str | None:
    configured = config.get("local_llm.ollama_path")
    if configured:
        return str(configured)
    found = shutil.which("ollama")
    if found:
        return found
    local = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe")
    return local if os.path.exists(local) else None


def ensure_running(wait: float = 25.0) -> None:
    """Make sure the Ollama server is answering on loopback, starting it if it isn't."""
    if _tags() is not None:
        return
    exe = _ollama_exe()
    if not exe:
        raise LocalLLMError("Ollama is not installed (https://ollama.com). It runs the model on this laptop.")
    log.info("Starting Ollama (%s)", exe)
    env = {**os.environ, "OLLAMA_HOST": urlparse(base_url()).netloc}   # loopback only
    try:
        subprocess.Popen([exe, "serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=_NO_WINDOW | _DETACHED)
    except OSError as exc:
        raise LocalLLMError(f"Could not start Ollama: {exc}") from exc
    deadline = time.time() + wait
    while time.time() < deadline:
        if _tags(1.5) is not None:
            return
        time.sleep(1)
    raise LocalLLMError("Ollama did not start in time; start it and try again.")


def status() -> dict:
    try:
        names = _tags()
        want = model_name()
        return {
            "url": base_url(), "model": want, "running": names is not None,
            "installed": names is not None and any(n == want or n.split(":")[0] == want for n in names),
            "ollama": bool(_ollama_exe()),
        }
    except LocalLLMError as exc:
        return {"running": False, "installed": False, "error": str(exc), "model": model_name()}


def chat_json(system: str, prompt: str, schema: dict, *, num_ctx: int | None = None,
              timeout: float = 900.0) -> dict:
    """One schema-constrained chat call; returns the parsed JSON object. Raises LocalLLMError."""
    ensure_running()
    want = model_name()
    names = _tags() or []
    if not any(n == want or n.split(":")[0] == want for n in names):
        raise LocalLLMError(f"Model {want!r} is not downloaded. Run:  ollama pull {want}")
    payload = {
        "model": want,
        "stream": False,
        "format": schema,                       # constrained decoding: always valid JSON of this shape
        "keep_alive": str(config.get("local_llm.keep_alive", "5m")),
        "options": {"num_ctx": int(num_ctx or config.get("local_llm.num_ctx", 4096)), "temperature": 0.1},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
    }
    try:
        resp = httpx.post(f"{base_url()}/api/chat", json=payload, timeout=timeout)
        resp.raise_for_status()
        return json.loads(resp.json()["message"]["content"])
    except httpx.TimeoutException as exc:
        raise LocalLLMError("The local model took too long (this laptop has no GPU); try a shorter posting.") from exc
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise LocalLLMError(f"The local model call failed: {exc.__class__.__name__}") from exc
