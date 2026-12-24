# py-platform-kit

**One command to start a Python service with logging, settings, retries, tracing, scheduled jobs, CI and a container image.**

> [!NOTE]
> Nothing here needs a cloud account. The Azure DevOps pipelines are complete but have not run on Azure: `pykit pipeline` runs them on your computer, with a local stand-in for the Azure Artifacts feed.

## Quick start

Needs [uv](https://docs.astral.sh/uv/) and Git.

```bash
git clone https://github.com/Aryan-Pillai7/py-platform-kit
uv tool install "./py-platform-kit[cli]"

pykit new price-alerts
cd price-alerts
uv run price-alerts --once
```

```text
19:13:00.360 INFO    Greeting greeting=hello trace=abc58e90
19:13:00.360 INFO    Job finished job=greet attempts=1 trace=abc58e90
span job greet UNSET 0.7ms trace=abc58e90d115394ed487fb6bd1983d66
```

The new service already has tests, a lockfile, settings for three environments, an Azure pipeline, a GitHub workflow and a Dockerfile. A job is a function:

```python
@service.job(cron="0 6 * * 1-5", attempts=3)
def daily_report():
    log.info("Report written", extra={"rows": 42})
```

It is retried when it fails, traced, listed at `/healthz`, and sends one alert when it breaks and one when it recovers.

| Command | Does |
|---|---|
| `pykit new NAME` | Creates a service |
| `pykit adopt PATH --run "python report.py"` | Runs an existing project as a scheduled service |
| `pykit provision` | Sets up the environment from the lockfile, with read-only feed access |
| `pykit pipeline` | Runs `azure-pipelines.yml` on this computer |
| `pykit release` | Picks the next version, writes the changelog and tags it |
| `pykit feed` | Serves the local package feed |

The [guide](docs/GUIDE.md) covers settings, jobs, releases and moving to a real Azure project.

## How it works

```mermaid
flowchart LR
    A[pykit new] --> B[Service] --> C[Lint and test] --> D[Build wheel] --> E[Build and<br>scan image]
    E -- version tag --> F[(Package feed)]
    E -- critical<br>vulnerability --> X[Stop]
```

- **Library.** Services import `platform_kit`. The command line is in the same package but needs one extra dependency, which services do not install.
- **Settings.** One file per environment, checked at start-up. Production refuses debug output, plain HTTP, a missing alert address, unknown names, and secrets written in files.
- **The kit travels with the service.** `pykit new` copies the kit's wheel into `vendor/`, so a service builds anywhere without access to a private feed.
- **Feed.** Published versions cannot be replaced. Developers can read, and only the pipeline can publish, with a token that stops working when the run ends.
- **Same environment every time.** `pykit provision` prints a fingerprint of the Python version, packages and settings. Two fresh copies on the same system give the same one.

## Checks

`uv run pytest` runs 7 system tests with real processes, a real feed over HTTP and a real webhook. For example, one releases a service, publishes it through the pipeline, installs it from the feed, and uses that installed copy to create another service.

`scripts/check_image.sh` needs Docker, and runs on every push. It builds the image of a new service, compares its size with a plain single-stage build, starts it, and scans it with Trivy. It also scans an old image with known critical vulnerabilities, to prove the gate stops it.

## Limits

- `pykit pipeline` supports only the pipeline features the kit uses, and stops at anything else.
- The scan ignores vulnerabilities that have no fix yet.
- Jobs run inside one process. Two copies of a service would both run them.
- Moving a service to a newer kit is manual: replace the wheel in `vendor/`, update its name in `pyproject.toml` and run `uv lock`.
