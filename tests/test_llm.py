import asyncio
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine.llm import ClaudeCLI, ClaudeCLIError, make_llm  # noqa: E402


def fake_claude(body: str) -> str:
    d = tempfile.mkdtemp()
    p = Path(d) / "claude"
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p)


class CLITests(unittest.TestCase):
    def test_passes_flags_system_and_stdin(self):
        # echo back: the system prompt (arg after --system-prompt), the model, and stdin
        script = 'while [ $# -gt 0 ]; do case $1 in --system-prompt) S=$2;; --model) M=$2;; --tools) T="[$2]";; esac; shift; done\n' \
                 'echo "$M|$S|$T|$(cat)"'
        llm = ClaudeCLI(binary=fake_claude(script))
        out = asyncio.run(llm.complete("claude-haiku-5-5", "You are Nova.", "hello boss", 100))
        self.assertEqual(out.strip(), "claude-haiku-5-5|You are Nova.|[]|hello boss")

    def test_nonzero_exit_raises_with_stderr(self):
        llm = ClaudeCLI(binary=fake_claude('echo "not logged in" >&2; exit 1'))
        with self.assertRaisesRegex(ClaudeCLIError, "not logged in"):
            asyncio.run(llm.complete("m", "s", "u", 10))

    def test_timeout(self):
        llm = ClaudeCLI(binary=fake_claude("sleep 5"), timeout=0.3)
        with self.assertRaisesRegex(ClaudeCLIError, "timed out"):
            asyncio.run(llm.complete("m", "s", "u", 10))

    def test_make_llm(self):
        self.assertIsInstance(make_llm("claude-cli"), ClaudeCLI)
        with self.assertRaises(ValueError):
            make_llm("nope")


if __name__ == "__main__":
    unittest.main()
