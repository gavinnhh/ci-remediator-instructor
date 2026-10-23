"""Pick the one gate command. YAML first. Claude may only name one."""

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


def match_allowlist(command: str | None) -> list[str] | None:
    if not command:
        return None
    try:
        argv = shlex.split(command)
    except ValueError:
        return None
    for prefix in PREFIXES:
        if argv[: len(prefix)] == list(prefix):
            return argv
    return None


def named_by_claude(diagnosis: str) -> str | None:
    for line in reversed(diagnosis.splitlines()):
        if line.startswith("VALIDATE:"):
            return line[len("VALIDATE:") :].strip()
    return None


def command_for(workflow_text: str, diagnosis: str) -> list[str] | None:
    for script in run_scripts(workflow_text):
        argv = match_allowlist(script)
        if argv:
            return argv
    return match_allowlist(named_by_claude(diagnosis))
