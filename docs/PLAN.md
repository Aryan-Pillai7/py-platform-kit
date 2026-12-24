# Plan

Goal: starting a Python service should take one command, and every service should get logging, settings, retries, tracing, scheduling, CI and a small container image without copying code around.

## Rules

- No cloud account or subscription. Azure DevOps pipelines are real YAML, run locally against a stand-in for Azure Artifacts.
- One package. Services install only the runtime part, and the command line adds one extra dependency.
- Production settings fail at start-up, not at first use.
- Few tests, each covering a whole flow.

## Move 1: repo

Plan, README, repository.

## Move 2: runtime library

| Module | Does |
|---|---|
| `config` | Separate, validated settings for dev, staging and prod |
| `logs` | JSON or text logs with trace IDs and masked secrets |
| `retry` | Retries with backoff, jitter and a time limit |
| `telemetry` | OpenTelemetry tracing |
| `alerts` | Failure and recovery messages to a webhook |
| `jobs` | Interval and cron jobs with retries and alerts |
| `service` | Ties the above together, with a health endpoint |

## Move 3: tooling

| Command | Does |
|---|---|
| `pykit new` | Creates a service with tests, CI and a container image |
| `pykit adopt` | Adds the kit to an existing project |
| `pykit provision` | Sets up an environment from the lockfile, with read-only feed access |
| `pykit pipeline` | Runs an Azure pipeline locally |
| `pykit release` | Picks the next version and writes the changelog |
| `pykit feed` | Serves the stand-in package feed |

Then: Trivy scan, image size measurement and system tests, on every push.
