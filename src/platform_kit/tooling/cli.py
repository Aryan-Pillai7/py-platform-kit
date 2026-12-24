# Command line: pykit new, adopt, provision, pipeline, release and feed.

import argparse
import sys
import threading

from .run import ToolError


# Entry point of pykit. Each command loads only the module it needs.
def main(argv=None):
    parser = argparse.ArgumentParser(prog="pykit", description="Start, set up and release Python services.")
    commands = parser.add_subparsers(dest="command", required=True)

    new = commands.add_parser("new", help="create a service with tests, CI and a container image")
    new.add_argument("name")
    new.add_argument("--in", dest="parent", default=".", help="folder to create it in")

    adopt = commands.add_parser("adopt", help="run an existing project as a scheduled service")
    adopt.add_argument("project")
    adopt.add_argument("--run", required=True, help='command to schedule, such as "python report.py"')
    adopt.add_argument("--cron", default="0 * * * *", help="schedule in UTC (default: every hour)")

    provision = commands.add_parser(
        "provision", help="set up the environment from uv.lock and environment.toml"
    )
    provision.add_argument("project", nargs="?", default=".")

    pipeline = commands.add_parser("pipeline", help="run azure-pipelines.yml on this computer")
    pipeline.add_argument("file", nargs="?", default="azure-pipelines.yml")
    pipeline.add_argument("--ref", default="refs/heads/main", help="such as refs/tags/v1.2.0")
    pipeline.add_argument(
        "--skip", action="append", default=[], help="stage to skip, such as Image without Docker"
    )

    release = commands.add_parser("release", help="set the next version, write the changelog and tag")
    release.add_argument("project", nargs="?", default=".")
    release.add_argument("--dry-run", action="store_true", help="only show what would be released")

    feed = commands.add_parser("feed", help="serve the local package feed")
    feed.add_argument("project", nargs="?", default=".")
    feed.add_argument("--port", type=int, default=8081)

    options = parser.parse_args(argv)
    try:
        return ACTIONS[options.command](options) or 0
    except ToolError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


def _new(options):
    from .scaffold import new

    print(f"Created {new(options.name, options.parent)}")
    print(f"Next: cd into it, then run  uv run {options.name} --once")


def _adopt(options):
    from .scaffold import adopt

    added, kept = adopt(options.project, options.run, options.cron)
    print("Added: " + ", ".join(added))
    if kept:
        print("Already there, left as they were: " + ", ".join(kept))
    print("Next: uv run --group service python service.py --once")


def _provision(options):
    from .provision import provision

    for key, value in provision(options.project).items():
        print(f"{key:<12} {', '.join(value) if isinstance(value, list) else value}")


def _pipeline(options):
    try:
        import yaml  # noqa: F401
    except ImportError:
        raise ToolError("pipelines need the cli extra: pip install 'py-platform-kit[cli]'") from None
    from .pipeline import run_pipeline

    run_pipeline(options.file, options.ref, options.skip)


def _release(options):
    from .release import plan, release

    if options.dry_run:
        current, version, notes = plan(options.project)
        print(f"{current} -> {version}\n\n{notes}" if version else f"Nothing to release since v{current}")
    else:
        print(f"Released {release(options.project)}. Publish it with: git push --follow-tags")


def _feed(options):
    from pathlib import Path

    from .feed import Feed

    with Feed(Path(options.project) / ".pykit" / "feed").serve(options.port) as url:
        print(f"Feed at {url}/simple/ - sign in with the token in .pykit/developer.token. Ctrl+C stops it.")
        try:
            while not threading.Event().wait(0.5):
                pass
        except KeyboardInterrupt:
            pass


ACTIONS = {
    "new": _new,
    "adopt": _adopt,
    "provision": _provision,
    "pipeline": _pipeline,
    "release": _release,
    "feed": _feed,
}


if __name__ == "__main__":
    sys.exit(main())
