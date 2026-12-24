# Releases: works out the next semantic version from the commit messages and writes the changelog.
# feat: raises the minor version, fix: and perf: the patch. A breaking change raises the major version,
# or the minor version while it is still 0.

import re
import tomllib
from datetime import date
from pathlib import Path

from .run import ToolError, run

COMMIT = re.compile(r"(?P<kind>\w+)(\([^)]*\))?(?P<breaking>!)?: (?P<text>.+)")
SECTIONS = {"breaking": "Breaking changes", "feat": "Added", "fix": "Fixed", "perf": "Faster"}


def plan(project="."):
    """Returns the current version, the next one (None if there is nothing to release) and the notes."""
    project = Path(project).resolve()
    current = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", current):
        raise ToolError(f"The version must look like 1.2.3, not {current}")
    tagged = bool(run("git", "tag", "--list", f"v{current}", cwd=project))
    if not tagged and run("git", "tag", "--list", "v*", cwd=project):
        raise ToolError(f"There is no tag v{current}, but there are others: the version was changed by hand")
    span = [f"v{current}..HEAD"] if tagged else ["HEAD"]
    changes = {kind: [] for kind in SECTIONS}
    for message in run("git", "log", "--no-merges", "--reverse", "--format=%B%x00", *span, cwd=project).split(
        "\0"
    ):
        match = COMMIT.match(message.strip())
        if not match:
            continue
        breaking = match["breaking"] or "\nBREAKING CHANGE: " in message
        kind = "breaking" if breaking else match["kind"]
        if kind in changes:
            changes[kind].append(match["text"][0].upper() + match["text"][1:])
    if not any(changes.values()):
        return current, None, ""
    notes = "\n\n".join(
        f"### {SECTIONS[kind]}\n\n" + "\n".join(f"- {text}" for text in texts)
        for kind, texts in changes.items()
        if texts
    )
    return current, _next(current, changes) if tagged else current, notes


def _next(current, changes):
    major, minor, patch = map(int, current.split("."))
    if changes["breaking"] and major:
        return f"{major + 1}.0.0"
    if changes["breaking"] or changes["feat"]:
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


# Writes the changelog and version, commits them and adds the tag. Pushing is left to the user.
def release(project="."):
    project = Path(project).resolve()
    # Compares content, because git status also lists files that differ only in line endings on Windows.
    changes = run("git", "diff", "HEAD", "--numstat", cwd=project)
    changes += run("git", "ls-files", "--others", "--exclude-standard", cwd=project)
    if changes:
        raise ToolError(f"There are uncommitted changes:\n{changes}")
    current, version, notes = plan(project)
    if not version:
        raise ToolError(f"Nothing to release since v{current}")
    changelog = project / "CHANGELOG.md"
    old = changelog.read_text(encoding="utf-8").partition("\n\n")[2] if changelog.exists() else ""
    text = f"# Changelog\n\n## {version} ({date.today()})\n\n{notes}\n" + (f"\n{old}" if old else "")
    changelog.write_text(text, encoding="utf-8", newline="\n")
    run("uv", "version", version, "--no-sync", cwd=project)
    run("git", "add", "CHANGELOG.md", "pyproject.toml", "uv.lock", cwd=project)
    run("git", "commit", "-m", f"chore: release {version}", cwd=project)
    run("git", "tag", "-a", f"v{version}", "-m", f"v{version}", cwd=project)
    return version
