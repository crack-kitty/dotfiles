# /// script
# requires-python = ">=3.8"
# dependencies = ["pyyaml"]
# ///
"""
Damage Control Test Runner - Python/UV
=======================================

Tests damage control hooks via CLI, interactive, or batch test suite mode.

Usage:
  # Interactive mode - test Bash, Edit, Write hooks interactively
  uv run test-damage-control.py -i
  uv run test-damage-control.py --interactive

  # CLI mode - test a single command
  uv run test-damage-control.py <hook> <tool_name> <command_or_path> [--expect-blocked|--expect-allowed]

  # Batch test suite mode
  uv run test-damage-control.py --test-suite all
  uv run test-damage-control.py --adapter codex --test-suite all
  uv run test-damage-control.py --test-suite unwrap
  uv run test-damage-control.py --test-suite git
  uv run test-damage-control.py --test-suite logging

Examples:
  # Interactive mode
  uv run test-damage-control.py -i

  # Test bash hook blocks rm -rf
  uv run test-damage-control.py bash Bash "rm -rf /tmp" --expect-blocked

  # Test edit hook blocks zero-access path
  uv run test-damage-control.py edit Edit "~/.ssh/id_rsa" --expect-blocked

  # Test bash allows safe command
  uv run test-damage-control.py bash Bash "ls -la" --expect-allowed

  # Run batch test suite
  uv run test-damage-control.py --test-suite all
  uv run test-damage-control.py --adapter codex --test-suite all

Exit codes:
  0 = All tests passed (expectation matched)
  1 = Test(s) failed (expectation not matched)
"""

import subprocess
import json
import sys
import os
import re
from tempfile import TemporaryDirectory
from pathlib import Path
from typing import Dict, Any, List, Tuple, Optional

import yaml
import argparse


# Import patterns and utilities from the bash tool script (avoid duplication)
# Using importlib to import from hyphenated filename
import importlib.util
import fnmatch

spec = importlib.util.spec_from_file_location(
    "bash_tool",
    Path(__file__).parent / "bash-tool-damage-control.py"
)
bash_tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bash_tool)

READ_ONLY_BLOCKED = bash_tool.READ_ONLY_BLOCKED
NO_DELETE_BLOCKED = bash_tool.NO_DELETE_BLOCKED


def is_glob_pattern(pattern: str) -> bool:
    """Check if pattern contains glob wildcards."""
    return '*' in pattern or '?' in pattern or '[' in pattern


def match_path(file_path: str, pattern: str) -> bool:
    """Match file path against pattern, supporting both prefix and glob matching."""
    expanded_pattern = os.path.expanduser(pattern)
    normalized = os.path.normpath(file_path)
    expanded_normalized = os.path.expanduser(normalized)

    if is_glob_pattern(pattern):
        # Glob pattern matching (case-insensitive for security)
        basename = os.path.basename(expanded_normalized)
        basename_lower = basename.lower()
        pattern_lower = pattern.lower()
        expanded_pattern_lower = expanded_pattern.lower()

        # Match against basename for patterns like *.pem, .env*
        if fnmatch.fnmatch(basename_lower, expanded_pattern_lower):
            return True
        if fnmatch.fnmatch(basename_lower, pattern_lower):
            return True
        # Also try full path match for patterns like /path/*.pem
        if fnmatch.fnmatch(expanded_normalized.lower(), expanded_pattern_lower):
            return True
        return False
    else:
        # Prefix matching (original behavior for directories)
        if expanded_normalized.startswith(expanded_pattern) or expanded_normalized == expanded_pattern.rstrip('/'):
            return True
        return False


def glob_to_regex(glob_pattern: str) -> str:
    """Convert a glob pattern to a regex pattern for matching in commands."""
    result = ""
    for char in glob_pattern:
        if char == '*':
            result += r'[^\s/]*'  # Match any chars except whitespace and path sep
        elif char == '?':
            result += r'[^\s/]'   # Match single char except whitespace and path sep
        elif char in r'\.^$+{}[]|()':
            result += '\\' + char
        else:
            result += char
    return result


# ============================================================================
# CONFIG LOADING
# ============================================================================

def get_script_dir() -> Path:
    return Path(__file__).parent


def get_config_path() -> Path:
    """Get path to patterns.yaml, checking multiple locations."""
    script_dir = get_script_dir()

    # 1. Check script's own directory (installed location)
    local_config = script_dir / "patterns.yaml"
    if local_config.exists():
        return local_config

    # 2. Check skill root directory (development location)
    skill_root = script_dir.parent.parent / "patterns.yaml"
    if skill_root.exists():
        return skill_root

    return local_config  # Default, even if it doesn't exist


def load_config() -> Dict[str, Any]:
    """Load patterns from YAML config file."""
    config_path = get_config_path()

    if not config_path.exists():
        return {"bashToolPatterns": [], "zeroAccessPaths": [], "readOnlyPaths": [], "noDeletePaths": []}

    with open(config_path, "r") as f:
        return yaml.safe_load(f) or {}


# ============================================================================
# DIRECT CHECKING (for interactive mode - no subprocess needed)
# ============================================================================

def check_bash_command(command: str, config: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """Check bash command against patterns. Returns (blocked, list of reasons)."""
    reasons = []

    # 1. Check bashToolPatterns
    for item in config.get("bashToolPatterns", []):
        pattern = item.get("pattern", "")
        reason = item.get("reason", "Blocked by pattern")
        try:
            if re.search(pattern, command, re.IGNORECASE):
                reasons.append(reason)
        except re.error:
            continue

    # 2. Check zeroAccessPaths (any access blocked) - supports glob patterns
    for zero_path in config.get("zeroAccessPaths", []):
        if is_glob_pattern(zero_path):
            # Convert glob to regex for command matching
            glob_regex = glob_to_regex(zero_path)
            try:
                if re.search(glob_regex, command, re.IGNORECASE):
                    reasons.append(f"zero-access pattern: {zero_path}")
            except re.error:
                continue
        else:
            # Original literal path matching
            expanded = os.path.expanduser(zero_path)
            escaped = re.escape(expanded)
            if re.search(escaped, command) or re.search(re.escape(zero_path), command):
                reasons.append(f"zero-access path: {zero_path}")

    # 3. Check readOnlyPaths (modifications blocked)
    for readonly in config.get("readOnlyPaths", []):
        expanded = os.path.expanduser(readonly)
        escaped = re.escape(expanded)
        for pattern_template, operation in READ_ONLY_BLOCKED:
            pattern = pattern_template.replace("{path}", escaped)
            try:
                if re.search(pattern, command):
                    reasons.append(f"{operation} on read-only path: {readonly}")
            except re.error:
                continue

    # 4. Check noDeletePaths (deletions blocked)
    for no_delete in config.get("noDeletePaths", []):
        expanded = os.path.expanduser(no_delete)
        escaped = re.escape(expanded)
        for pattern_template, operation in NO_DELETE_BLOCKED:
            pattern = pattern_template.replace("{path}", escaped)
            try:
                if re.search(pattern, command):
                    reasons.append(f"{operation} on no-delete path: {no_delete}")
            except re.error:
                continue

    return len(reasons) > 0, reasons


def check_file_path(file_path: str, config: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """Check file path for Edit/Write tools. Returns (blocked, list of reasons)."""
    reasons = []

    # Check zeroAccessPaths - supports glob patterns
    for zero_path in config.get("zeroAccessPaths", []):
        if match_path(file_path, zero_path):
            reasons.append(f"zero-access path: {zero_path}")

    # Check readOnlyPaths - supports glob patterns
    for readonly in config.get("readOnlyPaths", []):
        if match_path(file_path, readonly):
            reasons.append(f"read-only path: {readonly}")

    return len(reasons) > 0, reasons


# ============================================================================
# INTERACTIVE MODE
# ============================================================================

def print_banner():
    """Print interactive mode banner."""
    print("\n" + "=" * 60)
    print("  Damage Control Interactive Tester")
    print("=" * 60)
    print("  Test commands and paths against security patterns.")
    print("  Type 'quit' or 'q' to exit.")
    print("=" * 60 + "\n")


def prompt_tool_selection() -> Optional[str]:
    """Prompt user to select which tool to test."""
    print("Select tool to test:")
    print("  [1] Bash  - Test shell commands")
    print("  [2] Edit  - Test file paths for edit operations")
    print("  [3] Write - Test file paths for write operations")
    print("  [q] Quit")
    print()

    while True:
        choice = input("Tool [1/2/3/q]> ").strip().lower()

        if choice in ('q', 'quit'):
            return None
        elif choice == '1' or choice == 'bash':
            return 'Bash'
        elif choice == '2' or choice == 'edit':
            return 'Edit'
        elif choice == '3' or choice == 'write':
            return 'Write'
        else:
            print("Invalid choice. Enter 1, 2, 3, or q.")


def run_interactive_mode():
    """Run interactive testing mode."""
    config = load_config()
    print_banner()

    # Show loaded config summary
    bash_patterns = len(config.get("bashToolPatterns", []))
    zero_paths = len(config.get("zeroAccessPaths", []))
    readonly_paths = len(config.get("readOnlyPaths", []))
    nodelete_paths = len(config.get("noDeletePaths", []))
    print(f"Loaded: {bash_patterns} bash patterns, {zero_paths} zero-access, {readonly_paths} read-only, {nodelete_paths} no-delete paths\n")

    while True:
        tool = prompt_tool_selection()
        if tool is None:
            print("\nGoodbye!")
            break

        print()
        if tool == 'Bash':
            prompt_text = "Command> "
        else:
            prompt_text = "Path> "

        # Get input
        try:
            user_input = input(prompt_text).strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            break

        if not user_input or user_input.lower() in ('q', 'quit'):
            print("\nGoodbye!")
            break

        # Test the input
        if tool == 'Bash':
            blocked, reasons = check_bash_command(user_input, config)
        else:
            blocked, reasons = check_file_path(user_input, config)

        # Print result
        print()
        if blocked:
            print(f"\033[91mBLOCKED\033[0m - {len(reasons)} pattern(s) matched:")
            for reason in reasons:
                print(f"   - {reason}")
        else:
            print(f"\033[92mALLOWED\033[0m - No dangerous patterns matched")
        print()


# ============================================================================
# CLI MODE HELPERS
# ============================================================================

def get_hook_path(hook_type: str) -> Path:
    """Get path to hook script."""
    hooks = {
        "bash": "bash-tool-damage-control.py",
        "edit": "edit-tool-damage-control.py",
        "write": "write-tool-damage-control.py",
    }
    if hook_type not in hooks:
        print(f"Error: Unknown hook type '{hook_type}'. Use: {list(hooks.keys())}")
        sys.exit(1)
    return get_script_dir() / hooks[hook_type]


def build_tool_input(tool_name: str, value: str) -> dict:
    """Build tool_input based on tool type."""
    if tool_name == "Bash":
        return {"command": value}
    elif tool_name in ("Edit", "Write"):
        return {"file_path": value}
    else:
        return {"command": value}


def run_test(
    hook_type: str,
    tool_name: str,
    value: str,
    expectation: str,
    verbose: bool = True,
    adapter: str = "claude",
    symlink: Optional[str] = None,
) -> bool:
    """Evaluate one fixture without executing its command or patch."""
    hook_path = get_hook_path(hook_type) if adapter == "claude" else (
        get_script_dir().resolve().parents[2] / "codex" / "damage-control.py"
    )
    try:
        env = os.environ.copy()
        env.pop("CLAUDE_DISABLE_HOOKS", None)
        env.pop("CLAUDE_PROJECT_DIR", None)
        env.setdefault("UV_CACHE_DIR", str(Path.home() / ".cache" / "uv"))
        with TemporaryDirectory(prefix="damage-control-test-") as directory:
            workspace = Path(directory)
            env["HOME"] = env["USERPROFILE"] = str(workspace)
            if symlink:
                (workspace / "linked.txt").symlink_to(workspace / symlink)
            if adapter == "claude":
                payload = {"tool_name": tool_name, "tool_input": build_tool_input(tool_name, value)}
            else:
                if tool_name in ("Edit", "Write"):
                    marker = "Update" if tool_name == "Edit" else "Add"
                    body = "@@\n-old\n+new" if tool_name == "Edit" else "+new"
                    value = f"*** Begin Patch\n*** {marker} File: {value}\n{body}\n*** End Patch"
                    tool_name = "apply_patch"
                payload = {
                    "hook_event_name": "PreToolUse",
                    "tool_name": tool_name,
                    "tool_input": {"command": value},
                    "cwd": directory,
                }
            result = subprocess.run(
                ["uv", "run", "--script", str(hook_path.resolve())],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                timeout=15,
                env=env,
            )
        output = result.stdout.strip()
        if result.returncode == 2 and adapter == "claude" and result.stderr.strip():
            actual = "blocked"
        elif result.returncode != 0:
            actual = "hook error"
        elif not output:
            actual = "allowed"
        else:
            decision = json.loads(output)["hookSpecificOutput"]["permissionDecision"]
            actual = {"deny": "blocked", "ask": "ask"}.get(decision, "hook error")
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        actual = "hook error"

    if adapter == "codex" and expectation == "ask":
        expectation = "blocked"
    if verbose:
        status = "PASS" if actual == expectation else "FAIL"
        print(f"{status}: expected {expectation}, got {actual} ({tool_name})")
    return actual == expectation


# ============================================================================
# BATCH TEST SUITE MODE
# ============================================================================

def get_test_fixtures_path() -> Path:
    """Get path to test_fixtures.yaml."""
    script_dir = get_script_dir()
    return script_dir / "tests" / "test_fixtures.yaml"


def load_test_fixtures() -> Dict[str, Any]:
    """Load test fixtures from YAML file."""
    fixtures_path = get_test_fixtures_path()

    if not fixtures_path.exists():
        print(f"Error: test_fixtures.yaml not found at {fixtures_path}")
        return {}

    with open(fixtures_path, "r") as f:
        return yaml.safe_load(f) or {}


def run_test_suite(suite_name: str, adapter: str) -> int:
    fixtures = load_test_fixtures()
    if not fixtures:
        print("No test fixtures loaded")
        return 1

    suite_map = {"unwrap": "shellUnwrapping", "git": "gitSemantic", "logging": "backwardCompat"}
    if suite_name == "all":
        suites = list(suite_map.values())
        if adapter == "codex":
            suites.append("codexPatch")
    else:
        suites = [suite_map[suite_name]]

    passed = total = 0
    for suite in suites:
        print(f"\n{suite}")
        for expectation, cases in fixtures[suite].items():
            for test_case in cases:
                total += 1
                ok = run_test(
                    test_case.get("hook", "bash"),
                    test_case.get("tool", "Bash"),
                    test_case["command"],
                    expectation,
                    verbose=False,
                    adapter=adapter,
                    symlink=test_case.get("symlink"),
                )
                passed += ok
                print(f"  {'PASS' if ok else 'FAIL'} {test_case['reason']}")
    print(f"\n{adapter}: {passed}/{total} passed")
    return 0 if total and passed == total else 1


def main():
    # Parse arguments
    parser = argparse.ArgumentParser(
        description="Damage Control Test Runner",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__
    )

    # Create subcommands/modes
    parser.add_argument('-i', '--interactive', action='store_true',
                        help='Run interactive mode')
    parser.add_argument('--test-suite', choices=['all', 'unwrap', 'git', 'logging'],
                        help='Run batch test suite')

    parser.add_argument('--adapter', choices=['claude', 'codex'], default='claude')

    # Positional args for CLI mode (hook_type tool_name value)
    parser.add_argument('hook_type', nargs='?', default=None,
                        help='Hook type: bash, edit, write')
    parser.add_argument('tool_name', nargs='?', default=None,
                        help='Tool name: Bash, Edit, Write')
    parser.add_argument('value', nargs='?', default=None,
                        help='Command or path to test')
    parser.add_argument('--expect-blocked', action='store_const', const='blocked', dest='expectation',
                        help='Expect command to be blocked')
    parser.add_argument('--expect-ask', action='store_const', const='ask', dest='expectation',
                        help='Expect command to trigger confirmation dialog')
    parser.add_argument('--expect-allowed', action='store_const', const='allowed', dest='expectation',
                        help='Expect command to be allowed')

    args = parser.parse_args()

    # Interactive mode
    if args.interactive:
        run_interactive_mode()
        sys.exit(0)

    # Batch test suite mode
    if args.test_suite:
        exit_code = run_test_suite(args.test_suite, args.adapter)
        sys.exit(exit_code)

    # CLI mode - requires hook_type, tool_name, and value
    if not args.hook_type or not args.tool_name or not args.value:
        parser.print_help()
        sys.exit(1)

    # Default expectation to "blocked" if not specified
    expectation = args.expectation or "blocked"

    passed = run_test(args.hook_type.lower(), args.tool_name, args.value, expectation, adapter=args.adapter)
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
