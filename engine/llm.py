"""LLM backends. The rest of the engine only needs
`await complete(model, system, user, max_tokens) -> str`.

- ClaudeCLI: shells out to the `claude` CLI (`claude -p`), so it runs on your Claude
  subscription login instead of an API key.
- ClaudeLLM: the Anthropic API (pay per token, needs ANTHROPIC_API_KEY).
"""
from __future__ import annotations

import asyncio
import logging
import os
import tempfile

log = logging.getLogger("agentco.llm")


class ClaudeCLIError(RuntimeError):
    pass


class ClaudeCLI:
    def __init__(self, concurrency: int = 2, timeout: float = 120, binary: str = "claude"):
        self.binary = binary
        self.timeout = timeout
        self._sem = asyncio.Semaphore(concurrency)
        # Run from an empty directory so no project CLAUDE.md / settings leak into the characters.
        self._cwd = tempfile.mkdtemp(prefix="agentco-cli-")

    async def complete(self, model: str, system: str, user: str, max_tokens: int) -> str:
        # max_tokens is not a CLI option; the 1-3 sentence rule in the prompt keeps replies short.
        cmd = [
            self.binary, "-p",
            "--model", model,
            "--system-prompt", system,
            "--tools", "",  # pure text: no file/shell access
            "--disable-slash-commands",
            "--no-session-persistence",
            "--output-format", "text",
        ]
        async with self._sem:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self._cwd,
                env={**os.environ, "CLAUDE_CODE_DISABLE_AUTOUPDATE": "1"},
            )
            try:
                out, err = await asyncio.wait_for(proc.communicate(user.encode()), self.timeout)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                raise ClaudeCLIError(f"claude CLI timed out after {self.timeout}s")
        if proc.returncode != 0:
            raise ClaudeCLIError(f"claude CLI exited {proc.returncode}: {err.decode(errors='replace').strip()[:500]}")
        return out.decode(errors="replace")


class ClaudeLLM:
    def __init__(self, api_key: str | None = None):
        import anthropic  # imported lazily so tests don't need the package

        self.client = anthropic.AsyncAnthropic(api_key=api_key) if api_key else anthropic.AsyncAnthropic()

    async def complete(self, model: str, system: str, user: str, max_tokens: int) -> str:
        resp = await self.client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")


def make_llm(backend: str, api_key: str | None = None):
    if backend == "claude-cli":
        return ClaudeCLI()
    if backend == "api":
        return ClaudeLLM(api_key)
    raise ValueError(f"LLM_BACKEND must be 'claude-cli' or 'api', got '{backend}'")
