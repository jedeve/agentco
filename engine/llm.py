"""LLM backends. The rest of the engine only needs
`await complete(model, system, user, max_tokens, images=None) -> str`; images are (media type, data) pairs.

- ClaudeCLI: shells out to the `claude` CLI (`claude -p`), so it runs on your Claude
  subscription login instead of an API key.
- ClaudeLLM: the Anthropic API (pay per token, needs ANTHROPIC_API_KEY).
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import tempfile

log = logging.getLogger("agentco.llm")


def content_with(images: list[tuple[str, bytes]], user: str) -> list[dict]:
    return [
        {"type": "image", "source": {"type": "base64", "media_type": kind, "data": base64.b64encode(data).decode()}} for kind, data in images
    ] + [{"type": "text", "text": user}]


class ClaudeCLIError(RuntimeError):
    pass


class ClaudeCLI:
    def __init__(self, concurrency: int = 2, timeout: float = 120, binary: str = "claude"):
        self.binary = binary
        self.timeout = timeout
        self._sem = asyncio.Semaphore(concurrency)
        # Run from an empty directory so no project CLAUDE.md / settings leak into the characters.
        self._cwd = tempfile.mkdtemp(prefix="agentco-cli-")

    async def complete(self, model: str, system: str, user: str, max_tokens: int, images=None) -> str:
        # max_tokens is not a CLI option; the 1-3 sentence rule in the prompt keeps replies short.
        cmd = [
            self.binary, "-p",
            "--model", model,
            "--system-prompt", system,
            "--tools", "",  # pure text: no file/shell access
            "--disable-slash-commands",
            "--no-session-persistence",
            "--output-format", "stream-json" if images else "text",
        ]
        if images:  # plain text input can't carry a picture
            cmd += ["--input-format", "stream-json", "--verbose"]
            user = json.dumps({"type": "user", "message": {"role": "user", "content": content_with(images, user)}}) + "\n"
        # Without the API key: this backend is meant for your subscription, and the CLI might bill the key instead.
        env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"} | {"DISABLE_AUTOUPDATER": "1"}
        async with self._sem:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self._cwd,
                env=env,
            )
            try:
                out, err = await asyncio.wait_for(proc.communicate(user.encode()), self.timeout)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                raise ClaudeCLIError(f"claude CLI timed out after {self.timeout}s")
        if proc.returncode != 0:
            raise ClaudeCLIError(f"claude CLI exited {proc.returncode}: {err.decode(errors='replace').strip()[:500]}")
        text = out.decode(errors="replace")
        return self._result(text) if images else text

    @staticmethod
    def _result(stream: str) -> str:
        for line in reversed(stream.splitlines()):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict) and d.get("type") == "result":
                if d.get("is_error"):
                    break
                return str(d.get("result") or "")
        raise ClaudeCLIError("claude CLI gave no result")


THINKING_ROOM = 4096  # extra output tokens for models whose thinking we don't switch off


def thinking_options(model: str, max_tokens: int) -> dict:
    """Current models think by default and that counts toward max_tokens, so a 250-token chat line could come back empty.
    Short chat needs no thinking: switch it off where the model allows that, otherwise leave room for it."""
    if model.startswith("claude-sonnet-5-5"):
        return {"max_tokens": max_tokens, "thinking": {"type": "between_tools"}}  # this model's "off"; it rejects "disabled"
    if model.startswith(("claude-haiku-5-5", "claude-sonnet-5")):
        return {"max_tokens": max_tokens, "thinking": {"type": "disabled"}}
    return {"max_tokens": max_tokens + THINKING_ROOM}


class ClaudeLLM:
    def __init__(self, api_key: str | None = None):
        import anthropic  # imported lazily so tests don't need the package

        self.client = anthropic.AsyncAnthropic(api_key=api_key) if api_key else anthropic.AsyncAnthropic()

    async def complete(self, model: str, system: str, user: str, max_tokens: int, images=None) -> str:
        resp = await self.client.messages.create(
            model=model,
            **thinking_options(model, max_tokens),
            system=system,
            messages=[{"role": "user", "content": content_with(images, user) if images else user}],
        )
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        if not text:
            log.warning("%s returned no text (stop reason: %s)", model, resp.stop_reason)
        return text


def make_llm(backend: str, api_key: str | None = None):
    if backend == "claude-cli":
        return ClaudeCLI()
    if backend == "api":
        return ClaudeLLM(api_key)
    raise ValueError(f"LLM_BACKEND must be 'claude-cli' or 'api', got '{backend}'")
