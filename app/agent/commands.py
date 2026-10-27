"""Pick the gate command and the setup that must run before it.

YAML first. Claude may only name the gate, never a setup step.
"""

import shlex

# The argv must start with one of these. Anything else is refused.
# shell=False, so a YAML line cannot smuggle a second command.
PREFIXES = (
    ("pytest",),
    ("python", "-m", "pytest"),
    ("python3", "-m", "pytest"),
    ("npm", "test"),
    ("npm", "run", "test"),
    ("pnpm", "test"),
    ("yarn", "test"),
    ("go", "test"),
    ("cargo", "test"),
    ("mvn", "test"),
    ("make", "test"),
)

# Dependency installs a workflow runs before its tests. Without them the gate
# fails on a missing venv or package, not on the code Claude changed.
SETUP_PREFIXES = (
    ("make", "build"),
    ("make", "install"),
    ("pip", "install"),
    ("python", "-m", "pip", "install"),
    ("python3", "-m", "pip", "install"),
    ("npm", "ci"),
    ("npm", "install"),
    ("pnpm", "install"),
    ("yarn", "install"),
    ("go", "mod", "download"),
)


def run_scripts(workflow_text: str) -> list[str]:
    """Return each workflow `run:` script. A `|` block becomes one script per line."""
    scripts: list[str] = []
    lines = workflow_text.splitlines()
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if stripped.startswith("- "):
            stripped = stripped[2:].strip()
        if not stripped.startswith("run:"):
            index += 1
            continue
        rest = stripped[len("run:") :].strip().strip("'\"")
        if rest in {"", "|", ">", "|-", ">-"}:
            index += 1
            while index < len(lines) and (lines[index].startswith((" ", "\t")) or lines[index].strip() == ""):
                if lines[index].strip():
                    scripts.append(lines[index].strip())
                index += 1
            continue
        scripts.append(rest)
        index += 1
    return scripts


def match_allowlist(command: str | None, prefixes=PREFIXES) -> list[str] | None:
    if not command:
        return None
    try:
        argv = shlex.split(command)
    except ValueError:
        return None
    for prefix in prefixes:
        if argv[: len(prefix)] == list(prefix):
            return argv
    return None


def named_by_claude(diagnosis: str) -> str | None:
    for line in reversed(diagnosis.splitlines()):
        if line.startswith("VALIDATE:"):
            return line[len("VALIDATE:") :].strip()
    return None


def command_for(workflow_text: str, diagnosis: str) -> list[str] | None:
    return plan_for(workflow_text, diagnosis)[1]


def plan_for(workflow_text: str, diagnosis: str) -> tuple[list[list[str]], list[str] | None]:
    """Return (setup, gate). Setup is every allowlisted install before the YAML gate."""
    setup: list[list[str]] = []
    for script in run_scripts(workflow_text):
        gate = match_allowlist(script)
        if gate:
            return setup, gate
        step = match_allowlist(script, SETUP_PREFIXES)
        if step:
            setup.append(step)
    return setup, match_allowlist(named_by_claude(diagnosis))
