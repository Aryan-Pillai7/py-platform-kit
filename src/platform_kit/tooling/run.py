# Small shared helpers: an error for the user, and running other programs.

import shutil
import subprocess


class ToolError(Exception):
    """Something the user can fix. Printed without a traceback."""


def run(*command, cwd=None, env=None):
    program = shutil.which(command[0])
    if not program:
        raise ToolError(f"{command[0]} is not installed")
    done = subprocess.run(
        [program, *map(str, command[1:])], cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8"
    )
    if done.returncode:
        raise ToolError(f"{' '.join(map(str, command))} failed:\n{(done.stderr or done.stdout).strip()}")
    return done.stdout.strip()
