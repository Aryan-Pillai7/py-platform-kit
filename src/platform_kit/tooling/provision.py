# Provisioning: builds an environment from uv.lock and environment.toml, the same way every time.
# The developer gets a read-only feed token. The fingerprint is equal when two environments are equal.

import hashlib
import os
import tomllib
from pathlib import Path

from .feed import PERMISSIONS, Feed
from .run import ToolError, run

TOKEN = "developer.token"  # noqa: S105


# Reads environment.toml and refuses access rules that are too wide.
def read_access(project):
    file = Path(project) / "environment.toml"
    if not file.is_file():
        raise ToolError(f"No environment.toml in {Path(project).resolve()}")
    try:
        data = tomllib.loads(file.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        raise ToolError(f"environment.toml: {error}") from None
    access = data.get("access", {})
    if not data.get("python") or not {"developer", "pipeline"} <= access.keys():
        raise ToolError("environment.toml needs python, and access for developer and pipeline")
    for identity, permissions in access.items():
        if unknown := set(permissions) - PERMISSIONS:
            raise ToolError(
                f"environment.toml: unknown permission {', '.join(sorted(unknown))} for {identity}"
            )
        if "publish" in permissions and identity != "pipeline":
            raise ToolError(f"environment.toml: only the pipeline may publish, not {identity}")
    return data


# Installs from the lockfile, writes a read-only feed token and returns a summary with the fingerprint.
def provision(project="."):
    project = Path(project).resolve()
    data = read_access(project)
    if not (project / "uv.lock").is_file():
        raise ToolError("No uv.lock: run uv lock first")
    environment = {k: v for k, v in os.environ.items() if k not in {"VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT"}}
    run("uv", "sync", "--frozen", "--all-groups", "--python", data["python"], cwd=project, env=environment)

    private = project / ".pykit"
    private.mkdir(exist_ok=True)
    feed, token = Feed(private / "feed"), private / TOKEN
    wanted = sorted(data["access"]["developer"])
    if not token.exists() or feed.permissions(token.read_text(encoding="utf-8")) != wanted:
        token.unlink(missing_ok=True)
        with os.fdopen(os.open(token, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
            file.write(feed.grant("developer", wanted))

    python = project / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    packages = run(
        "uv", "pip", "freeze", "--exclude-editable", "--python", python, cwd=project, env=environment
    )
    names = sorted(line.split(" @ ")[0] for line in packages.splitlines())
    version = run(python, "--version")
    settings = [f.read_text(encoding="utf-8") for f in sorted((project / "config").glob("*.env"))]
    fingerprint = hashlib.sha256("\n".join([version, *names, *settings]).encode()).hexdigest()[:16]
    return {
        "python": version.split()[-1],
        "packages": len(names),
        "access": wanted,
        "fingerprint": fingerprint,
    }
