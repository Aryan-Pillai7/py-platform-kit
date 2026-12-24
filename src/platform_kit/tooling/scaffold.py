# Scaffolding: writes a new service, or adds the kit to an existing project, from the files in templates/.
# The kit itself is copied in as a wheel, so projects build anywhere without a private feed.

import base64
import hashlib
import json
import re
import shlex
import tempfile
import tomllib
import zipfile
from importlib.metadata import distribution
from pathlib import Path

from ..jobs import Cron
from .run import ToolError, run

TEMPLATES = Path(__file__).parent / "templates"
WHEEL = f"py_platform_kit-{distribution('py-platform-kit').version}-py3-none-any.whl"
NAME = re.compile(r"[a-z][a-z0-9]*(-[a-z0-9]+)*")
SERVICE_CHECK = "uv run --frozen pytest -q"
ADOPT_CHECK = "uv run --frozen --group service python service.py --once"


# Creates a complete service. Used by pykit new.
def new(name, parent="."):
    if not NAME.fullmatch(name):
        raise ToolError("Use lowercase letters, digits and single dashes for the name, such as price-alerts")
    package = name.replace("-", "_")
    if package in {"platform_kit", "test", "tests"}:
        raise ToolError(f"{name} would clash with an existing package")
    target = Path(parent).resolve() / name
    if target.exists():
        raise ToolError(f"{target} already exists")
    # Built beside the target and renamed at the end, so a failure leaves nothing half made.
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".pykit-") as temporary:
        draft = Path(temporary) / name
        values = {"name": name, "package": package, "check": SERVICE_CHECK}
        values["wheel"] = copy_kit(draft / "vendor")
        for file, text in _render(["common", "service"], values).items():
            _write(draft / file, text)
        run("uv", "lock", cwd=draft)
        draft.rename(target)
    return target


# Adds the kit to a project that already exists, keeping its files. Used by pykit adopt.
def adopt(project, command, schedule="0 * * * *"):
    project = Path(project).resolve()
    if not project.is_dir():
        raise ToolError(f"{project} is not a folder")
    words = shlex.split(command)
    if not words:
        raise ToolError("--run needs a command")
    try:
        Cron(schedule)
    except ValueError as error:
        raise ToolError(str(error)) from None

    pyproject = project / "pyproject.toml"
    before = pyproject.read_text(encoding="utf-8") if pyproject.exists() else None
    name, text = _add_kit(before, project.name)
    values = {
        "name": name,
        "package": name.replace("-", "_"),
        "command": json.dumps(words),
        "schedule": schedule,
        "check": ADOPT_CHECK,
    }
    files = _render(["common", "adopt"], values)
    if (project / "service.py").exists():
        raise ToolError("service.py already exists, so there is nowhere to put the job")
    kept = [file for file in files if (project / file).exists()]
    added = sorted(files.keys() - set(kept))
    ignore, wheel = project / ".gitignore", project / "vendor" / WHEEL
    lines = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
    lines += [line for line in (".venv/", ".pykit/", "image.tar") if line not in lines]
    changed = [pyproject, ignore, project / "uv.lock", wheel, *(project / file for file in added)]
    originals = {path: path.read_bytes() if path.exists() else None for path in changed}
    try:
        for file in added:
            _write(project / file, files[file])
        copy_kit(wheel.parent)
        _write(pyproject, text)
        _write(ignore, "\n".join(lines) + "\n")
        run("uv", "lock", cwd=project)
    except BaseException:
        for path, content in originals.items():  # leave the project as it was found
            path.unlink(missing_ok=True) if content is None else path.write_bytes(content)
        raise
    return added, kept


def _add_kit(text, folder):
    """Adds the kit as an optional dependency group, so people who install the project do not get it."""
    if text is None:
        name = re.sub(r"[^a-z0-9]+", "-", folder.lower()).strip("-") or "project"
        text = (
            f'[project]\nname = "{name}"\nversion = "0.1.0"\nrequires-python = ">=3.11"\n'
            "dependencies = []\n\n[tool.uv]\npackage = false\n"
        )
    data = tomllib.loads(text)
    if "name" not in data.get("project", {}):
        raise ToolError("pyproject.toml has no [project] name")
    uv = data.get("tool", {}).get("uv", {})
    if "service" in data.get("dependency-groups", {}) or "py-platform-kit" in uv.get("sources", {}):
        raise ToolError("This project already uses the kit")
    text = text.rstrip() + "\n"
    for header, line in (
        ("[dependency-groups]", 'service = ["py-platform-kit"]'),
        ("[tool.uv.sources]", f'py-platform-kit = {{ path = "vendor/{WHEEL}" }}'),
    ):
        if re.search(rf"^{re.escape(header)}\s*$", text, re.MULTILINE):
            text = re.sub(
                rf"^{re.escape(header)}\s*$", f"{header}\n{line}", text, count=1, flags=re.MULTILINE
            )
        else:
            text += f"\n{header}\n{line}\n"
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ToolError(f"Could not add the kit to pyproject.toml: {error}") from None
    return re.sub(r"[-_.]+", "-", data["project"]["name"]).lower(), text


def _render(folders, values):
    files = {}
    for folder in folders:
        root = TEMPLATES / folder
        for source in sorted(root.rglob("*.tmpl")):
            name = source.relative_to(root).as_posix().removesuffix(".tmpl")
            name = name.replace("dot_", ".").replace("__package__", values["package"])
            text = source.read_text(encoding="utf-8")
            for key, value in values.items():
                text = text.replace("{{" + key + "}}", value)
            files[name] = text
    return files


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def copy_kit(folder):
    """Puts a wheel of the running kit in the folder."""
    folder.mkdir(parents=True, exist_ok=True)
    wheel = folder / WHEEL
    kit = distribution("py-platform-kit")
    files = [f for f in kit.files or [] if f.parts[0] == "platform_kit" and "__pycache__" not in f.parts]
    if not files:  # an editable install: build from the source checkout
        run("uv", "build", "--wheel", "--no-create-gitignore", "--out-dir", folder, Path(__file__).parents[3])
        return WHEEL
    info = f"py_platform_kit-{kit.version}.dist-info"
    files += [
        f for f in kit.files if f.parts[0] == info and f.name in {"METADATA", "WHEEL", "entry_points.txt"}
    ]
    record = ""
    with zipfile.ZipFile(wheel, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(files, key=str):
            content, name = kit.locate_file(file).read_bytes(), file.as_posix()
            digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=").decode()
            record += f"{name},sha256={digest},{len(content)}\n"
            _add(archive, name, content)
        _add(archive, f"{info}/RECORD", f"{record}{info}/RECORD,,\n")
    return WHEEL


def _add(archive, name, content):
    entry = zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0))  # a fixed date gives the same wheel every time
    entry.external_attr = 0o644 << 16
    archive.writestr(entry, content, zipfile.ZIP_DEFLATED)
