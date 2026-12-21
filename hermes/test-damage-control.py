# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml"]
# ///
"""Test the Hermes adapter with synthetic events, without invoking any tools."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ADAPTER = Path(__file__).with_name("damage-control.py")
REPO = ADAPTER.resolve().parents[1]


class HermesDamageControlTest(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory(prefix="hermes-damage-control-")
        self.addCleanup(fixture.cleanup)
        self.home = Path(fixture.name)

    def hook(self, tool, args, event="pre_tool_call"):
        payload = {"hook_event_name": event, "tool_name": tool, "tool_input": args, "cwd": str(self.home)}
        process = subprocess.run(
            [sys.executable, ADAPTER],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            check=True,
            env={**os.environ, "HOME": str(self.home), "PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.assertEqual(process.stderr, "")
        return json.loads(process.stdout)

    def assertBlocked(self, tool, args):
        result = self.hook(tool, args)
        self.assertEqual(result.get("action"), "block")
        self.assertTrue(result.get("message"))

    def test_shell_decisions(self):
        self.assertBlocked("terminal", {"command": "rm -rf ./fixture"})
        self.assertBlocked("terminal", {"command": "cat ~/.secretstore/fixture"})
        self.assertEqual(self.hook("terminal", {"command": "ls -la"}), {})

    def test_file_decisions(self):
        self.assertBlocked("read_file", {"path": "~/.secretstore/fixture"})
        self.assertBlocked("write_file", {"path": str(self.home / "package-lock.json")})
        self.assertBlocked("read_file", {"path": "relative.txt"})
        self.assertEqual(self.hook("write_file", {"path": str(self.home / "notes.txt")}), {})

    def test_patch_validates_every_target(self):
        normal = self.home / "notes.txt"
        blocked = self.home / "package-lock.json"
        first = f"*** Add File: {normal}\n+note\n"
        second = f"*** Add File: {blocked}\n+package\n"
        patch = f"*** Begin Patch\n{first}{second}*** End Patch"
        self.assertBlocked("patch", {"mode": "patch", "patch": patch})
        self.assertEqual(self.hook("patch", {"mode": "patch", "patch": f"*** Begin Patch\n{first}*** End Patch"}), {})

    def test_search_and_direct_code(self):
        fixture = self.home / "notes.txt"
        fixture.write_text("synthetic text", encoding="utf-8")
        self.assertEqual(self.hook("search_files", {"path": str(fixture)}), {})
        self.assertBlocked("search_files", {"path": str(self.home)})
        self.assertBlocked("execute_code", {"code": "unexecuted fixture"})

    def test_context_reads_canonical_instructions(self):
        result = self.hook(None, None, "pre_llm_call")
        shared = REPO / "agent-instructions" / "shared.md"
        self.assertEqual(result, {"context": shared.read_text(encoding="utf-8")})


if __name__ == "__main__":
    unittest.main()
