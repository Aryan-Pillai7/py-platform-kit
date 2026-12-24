<div align="center">

# py-platform-kit

**From an empty folder to a running, tested Python service in one command.**

Logging, settings, retries, tracing, scheduled jobs, CI and a hardened container image, built in from the first commit.

[![ci](https://github.com/Aryan-Pillai7/py-platform-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/Aryan-Pillai7/py-platform-kit/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11+-3776AB?logo=python&logoColor=white)
![uv](https://img.shields.io/badge/packaged%20with-uv-DE5FE9?logo=uv&logoColor=white)
![OpenTelemetry](https://img.shields.io/badge/traces-OpenTelemetry-425CC7?logo=opentelemetry&logoColor=white)
![Trivy](https://img.shields.io/badge/scanned%20by-Trivy-1904DA)

[Quick start](#quick-start) · [Architecture](#architecture) · [Commands](#commands) · [Guide](docs/GUIDE.md)

</div>

## Quick start

Needs [uv](https://docs.astral.sh/uv/) and Git. No cloud account.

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

Then write jobs. Everything around them is done:

```python
@service.job(cron="0 6 * * 1-5", attempts=3)
def daily_report():
    log.info("Report written", extra={"rows": 42})
```

## What every service gets

| | |
|---|---|
| **Scheduled jobs** | Interval or cron, with retries, one alert on failure and one on recovery |
| **Tracing** | An OpenTelemetry trace per job run, with its ID in every log line |
| **Settings** | Separate dev, staging and prod files, validated at start-up, with secrets refused in files |
| **Logs** | JSON or readable text, with secrets masked |
| **Container image** | 132 MB, 89% smaller than a plain single-stage build (1,152 MB). Multi-stage, runs as a non-root user, has a health check, and is stopped by Trivy if a critical vulnerability has a fix |
| **CI** | Azure DevOps and GitHub pipelines: lint, test, build, scan, with publishing to a feed on Azure |
| **Dependencies** | A lockfile, and a monthly update pull request that is tested first |

## Architecture

```mermaid
flowchart TB
    subgraph CREATE["1 · Create"]
        direction LR
        new["<b>pykit new</b><br>empty folder"] --> files["Service from templates<br>+ kit wheel"]
        adopt["<b>pykit adopt</b><br>existing project"] --> files
        files --> provision["<b>pykit provision</b><br>locked packages,<br>read-only token"]
    end
    subgraph RUN["2 · Run"]
        direction LR
        config["Settings<br>dev · staging · prod"] --> service["<b>Service</b><br>logs · /healthz"]
        jobs["Your jobs"] --> service
        service --> scheduler["<b>Scheduler</b><br>cron · retries"]
        scheduler -- "a trace per run" --> otel["OpenTelemetry<br>collector"]
        scheduler -- "failed / recovered" --> hook["Alert webhook"]
    end
    subgraph SHIP["3 · Ship"]
        direction LR
        release["<b>pykit release</b><br>version · changelog · tag"] --> check["Lint<br>and test"] --> build["Build<br>wheel"] --> scan["Build and<br>scan image"]
        scan -- "version tag" --> feed[("Package feed")]
        scan -- "critical<br>vulnerability" --> stop["Release<br>blocked"]
    end
    CREATE --> RUN --> SHIP
    classDef cmd fill:#4338ca,stroke:#4338ca,color:#fff
    classDef core fill:#0f766e,stroke:#0f766e,color:#fff
    classDef bad fill:#b91c1c,stroke:#b91c1c,color:#fff
    class new,adopt,provision,release cmd
    class service,scheduler core
    class stop bad
```

`pykit pipeline` runs the whole Ship stage on your computer.

**What happens when a job runs**

```mermaid
sequenceDiagram
    participant S as Scheduler
    participant J as Your job
    participant T as Traces and logs
    participant A as Webhook
    S->>T: start trace
    S->>J: run
    J--xS: error
    S->>T: log the retry
    S->>J: run again after a random wait
    alt works
        S->>T: finished
        S->>A: "recovered", if the last run had failed
    else still failing after all tries
        S->>T: error with full details
        S->>A: "failed", once, with the trace ID
    end
```

**Design choices**

- **The kit travels with the service.** Its wheel is copied into `vendor/`, so every service builds anywhere with no private registry.
- **Azure DevOps on your laptop.** `pykit pipeline` runs `azure-pipelines.yml` step by step against a built-in feed that follows Azure Artifacts: same addresses, token sign-in, and versions that cannot be replaced.
- **Least privilege by default.** Developers can only read from the feed. Each pipeline run gets its own publishing token, removed when the run ends.
- **Same environment every time.** `pykit provision` installs only from the lockfile and prints a fingerprint, so two setups can be compared at a glance.

## Commands

| Command | Does |
|---|---|
| `pykit new NAME` | Creates a service with tests, CI and a container image |
| `pykit adopt PATH --run "python report.py"` | Turns an existing project into a scheduled service |
| `pykit provision` | Sets up the environment from the lockfile |
| `pykit pipeline` | Runs `azure-pipelines.yml` on this computer |
| `pykit release` | Picks the next version from the commits, writes the changelog and tags it |
| `pykit feed` | Serves the local package feed |

## Project layout

```text
src/platform_kit/            the library that services import
├── service.py               ties everything together, serves /healthz
├── jobs.py                  scheduler and cron
├── config.py                settings per environment
├── retry.py · logs.py · telemetry.py · alerts.py
└── tooling/                 the pykit command
    ├── scaffold.py          new and adopt
    ├── pipeline.py · feed.py · provision.py · release.py
    └── templates/           files of a new service
```

## Tests

```bash
uv run pytest                 # 5 system tests
scripts/check_image.sh        # builds, runs and scans a real image, needs Docker
```

Each test runs a whole flow with real processes, HTTP and packages. One goes from commits to a release, through the pipeline into the feed, installs the result, and uses that installed copy to create another service.
