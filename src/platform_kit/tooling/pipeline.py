# Pipeline runner: runs the script steps of an azure-pipelines.yml on this computer, against the local feed.
# It covers what the kit's own pipelines use, and stops at anything else instead of guessing.

import os
import re
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path

from .feed import Feed
from .provision import read_access
from .run import ToolError

KNOWN = {"script", "displayName", "env", "publish", "download", "artifact", "task", "inputs"}


# Runs stages in order and stops at the first failure. Publishing goes to the local feed.
def run_pipeline(file, ref="refs/heads/main", skip=(), say=print):
    import yaml

    file = Path(file).resolve()
    if not file.is_file():
        raise ToolError(f"No pipeline at {file}")
    project = file.parent
    pipeline = yaml.safe_load(file.read_text(encoding="utf-8"))
    names = [stage["stage"] for stage in pipeline["stages"]]
    if unknown := set(skip) - set(names):
        raise ToolError(f"No stage named {', '.join(sorted(unknown))}: there is {', '.join(names)}")
    feed = Feed(project / ".pykit" / "feed")
    identity = f"pipeline run {secrets.token_hex(4)}"  # each run has its own token, so runs can overlap
    token = feed.grant(identity, read_access(project)["access"]["pipeline"])
    try:
        with feed.serve() as url, tempfile.TemporaryDirectory() as workspace:
            variables = {str(k): str(v) for k, v in pipeline.get("variables", {}).items()} | {
                "FeedUrl": url,
                "Build.SourceBranch": ref,
                "Build.SourceBranchName": ref.rsplit("/", 1)[-1],
                "Build.SourcesDirectory": project.as_posix(),
                "Pipeline.Workspace": Path(workspace).as_posix(),
            }
            for stage in pipeline["stages"]:
                if stage["stage"] in skip:
                    say(f"{stage['stage']}: skipped, as asked")
                elif not _applies(stage.get("condition"), ref):
                    say(f"{stage['stage']}: skipped, not for {ref}")
                else:
                    for job in stage["jobs"]:
                        for step in job["steps"]:
                            _step(step, f"{stage['stage']} / {job['job']}", project, variables, token, say)
    finally:
        feed.revoke(identity)  # the publishing token stops working when the run ends


def _applies(condition, ref):
    if condition is None:
        return True
    pattern = r"and\(succeeded\(\), startsWith\(variables\['Build\.SourceBranch'\], '([^']+)'\)\)"
    match = re.fullmatch(pattern, condition)
    if not match:
        raise ToolError(f"Condition not supported locally: {condition}")
    return ref.startswith(match[1])


def _step(step, place, project, variables, token, say):
    if unknown := step.keys() - KNOWN:
        raise ToolError(f"Step not supported locally: {', '.join(sorted(unknown))}")
    if "publish" in step:
        shutil.copytree(
            project / step["publish"],
            Path(variables["Pipeline.Workspace"]) / step["artifact"],
            dirs_exist_ok=True,
        )
        return
    if "script" not in step:
        return  # artifacts are already in place, and tasks only prepare the Azure machine
    script = _expand(step["script"], variables)
    environment = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    environment |= {k.upper().replace(".", "_"): v for k, v in variables.items()}
    environment |= {
        k: _expand(str(v), variables | {"System.AccessToken": token}) for k, v in step.get("env", {}).items()
    }
    done = subprocess.run(
        [_bash(), "-c", script],
        cwd=project,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    title = step.get("displayName", script)
    if done.returncode:
        raise ToolError(f"{place}: {title} failed\n{done.stdout.strip()}")
    say(f"{place}: {title}: ok")


def _expand(text, variables):
    # As in Azure, a name that is not a variable stays as it is, so $(command) still reaches the shell.
    return re.sub(r"\$\(([\w.]+)\)", lambda match: variables.get(match[1], match[0]), text)


def _bash():
    if os.name == "nt":
        # Plain "bash" on Windows is often WSL, which cannot see the same programs, so use the one from Git.
        git = shutil.which("git")
        for parent in Path(git).resolve().parents if git else []:
            if (parent / "bin" / "bash.exe").is_file():
                return str(parent / "bin" / "bash.exe")
        raise ToolError("Git Bash is needed to run pipelines on Windows")
    return "bash"
