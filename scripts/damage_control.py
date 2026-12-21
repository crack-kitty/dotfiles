"""Shared damage-control evaluation for agent tool adapters."""

from contextlib import redirect_stderr, redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
import os
from pathlib import Path

import yaml


HOOK_DIR = Path(__file__).resolve().parents[1] / "claude" / "hooks" / "damage-control"
POLICY_PATH = HOOK_DIR / "patterns.yaml"
PATH_RULES = ("zeroAccessPaths", "readOnlyPaths", "noDeletePaths")


def load_evaluator(filename):
    spec = spec_from_file_location(filename, HOOK_DIR / filename)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


shell = load_evaluator("bash-tool-damage-control.py")
files = load_evaluator("edit-tool-damage-control.py")


def load_policy():
    """Load and compile the tracked policy, failing if rules are lost."""
    with POLICY_PATH.open(encoding="utf-8") as source:
        policy = yaml.safe_load(source)
    for field in (*PATH_RULES, "identityKeyUseExceptions"):
        paths = policy[field]
        if not isinstance(paths, list) or not paths or any(
            not isinstance(path, str) or not path.strip() for path in paths
        ):
            raise ValueError("invalid path rules")
    if not isinstance(policy["bashToolPatterns"], list) or not policy["bashToolPatterns"]:
        raise ValueError("missing shell rules")
    diagnostics = StringIO()
    with redirect_stdout(diagnostics), redirect_stderr(diagnostics):
        compiled = shell.compile_config(policy)
    if diagnostics.getvalue() or any(
        len(compiled[field + "_compiled"]) != len(policy[field])
        for field in (*PATH_RULES, "bashToolPatterns")
    ):
        raise ValueError("one or more policy rules failed to compile")
    return compiled


def check_shell(command, cwd, policy):
    """Evaluate Bash using the common rules and an exact SSH identity argument."""
    if not isinstance(command, str) or not command.strip() or "\0" in command:
        raise ValueError("invalid shell input")
    if not Path(cwd).is_absolute():
        raise ValueError("invalid tool working directory")
    diagnostics = StringIO()
    with redirect_stdout(diagnostics), redirect_stderr(diagnostics):
        context = shell.detect_context("Bash", {"command": command}, policy)
        blocked, ask, _, rule, _, _ = shell.check_command(
            command, policy, context=context
        )
    if diagnostics.getvalue():
        raise ValueError("shell policy produced unexpected diagnostics")
    if blocked:
        return f"Shared damage-control policy denied the shell command ({rule})."
    if ask:
        return f"Shared damage-control policy requires manual execution ({rule})."
    return None


def check_file(path, cwd, policy, operation):
    """Evaluate a literal path for a read, write, or delete."""
    cwd = Path(cwd)
    if not cwd.is_absolute() or not isinstance(path, str) or not path.strip() or "\0" in path:
        raise ValueError("invalid file target")
    fields = {
        "read": ("zeroAccessPaths",),
        "write": ("zeroAccessPaths", "readOnlyPaths"),
        "delete": PATH_RULES,
    }[operation]
    target = cwd / path
    expanded = cwd / os.path.expanduser(path)
    candidates = {target, expanded, target.resolve(), expanded.resolve()}
    for field in fields:
        for rule in policy[field]:
            if any(files.match_path(str(candidate), rule) for candidate in candidates):
                return f"Shared damage-control policy denied the file {operation} ({field})."
            if rule.startswith(("~", "/")):
                continue
            if rule.endswith("/"):
                # A relative directory rule, such as .git/, covers its children.
                names = (part for target in candidates for part in target.parts)
                relative_rule = rule.rstrip("/")
            else:
                names = (target.name for target in candidates)
                relative_rule = rule
            if any(files.match_path(name, relative_rule) for name in names):
                return f"Shared damage-control policy denied the file {operation} ({field})."
    return None


def patch_targets(patch):
    """Collect local apply_patch target operations without applying the patch."""
    if not isinstance(patch, str):
        raise ValueError("invalid patch")
    lines = patch.strip().replace("\r\n", "\n").split("\n")
    if lines[0].strip() != "*** Begin Patch" or lines[-1].strip() != "*** End Patch":
        raise ValueError("invalid patch boundaries")

    operations = []
    update_source = None
    markers = {
        "*** Add File: ": "write",
        "*** Update File: ": "write",
        "*** Delete File: ": "delete",
    }
    for line in lines[1:-1]:
        header = line.strip()
        marker = next((marker for marker in markers if header.startswith(marker)), None)
        if marker:
            path = header[len(marker):]
            operations.append((path, markers[marker]))
            update_source = path if marker == "*** Update File: " else None
        elif line.rstrip().startswith("*** Move to: ") and update_source is not None:
            operations.append((update_source, "delete"))
            operations.append((line.rstrip()[len("*** Move to: "):], "write"))
            update_source = None
        elif header.startswith("*** Environment ID:") or (
            line.startswith("***") and header != "*** End of File"
        ):
            raise ValueError("unsupported patch metadata")
        else:
            update_source = None
    if not operations:
        raise ValueError("patch has no file operations")
    return operations


def check_patch(patch, cwd, policy):
    """Deny the complete patch if any target violates the common policy."""
    for path, operation in patch_targets(patch):
        reason = check_file(path, cwd, policy, operation)
        if reason:
            return reason
    return None
