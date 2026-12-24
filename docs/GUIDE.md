# Guide

## Settings

`APP_ENV` picks `config/dev.env` (default), `staging.env` or `prod.env`. Environment variables override the file. The container image uses `prod`.

Add your own in `settings.py`. Use `SecretStr` for secrets: they are then refused in the staging and prod files, and never printed.

```python
class Settings(ServiceSettings):
    page_size: int = 100  # APP_PAGE_SIZE
    api_key: SecretStr  # APP_API_KEY
```

| Setting | Default | Meaning |
|---|---|---|
| `APP_LOG_FORMAT` | `json` | `json` or `text` |
| `APP_LOG_LEVEL` | `INFO` | `DEBUG` is refused outside dev |
| `APP_TRACE_EXPORTER` | `otlp` | `otlp`, `console` or `none`. Only `otlp` outside dev |
| `APP_OTLP_ENDPOINT` | | Address of an OpenTelemetry collector |
| `APP_ALERT_WEBHOOK` | | Gets a JSON message with a `text` field. Needed outside dev |
| `APP_HOST`, `APP_PORT` | `127.0.0.1`, `8080` | Address of `/healthz` |

## Jobs and retries

```python
@service.job(every=300, attempts=5, base=2, timeout=60)
def sync(): ...
```

Give `every` in seconds or `cron` in UTC. The wait before each retry is random, up to `base`, then twice that, and so on. `timeout` limits the total time spent retrying, but does not interrupt a call that hangs. A job never overlaps itself, and times missed during a long run are skipped.

`retry` also works alone, on normal and async functions:

```python
@retry(attempts=4, on=(ConnectionError,))
def fetch(): ...
```

Run `uv run python examples/flaky_report.py --once` to see it.

## Adopting the kit in an existing project

```bash
pykit adopt ../my-project --run "python report.py" --cron "0 6 * * *"
```

This adds `service.py`, settings, pipelines and a Dockerfile, and puts the kit in a dependency group named `service`, so people who install your project do not get it. Files that exist are kept. If the project cannot be locked, everything is undone.

## Releases

Start commit messages with `feat:`, `fix:` or `perf:`, and add `!` for a breaking change.

```bash
pykit release --dry-run
pykit release
git push --follow-tags
```

`feat` raises the minor version and `fix` or `perf` the patch. A breaking change raises the major version, or the minor one while the version is still 0. The tag starts the publish stage.

To try that locally: `pykit pipeline --ref refs/tags/v0.2.0`. Add `--skip Image` without Docker.

## Dependency updates

A workflow upgrades `uv.lock` once a month, runs the tests and opens a pull request. GitHub blocks that until you allow it in Settings > Actions > General > "Allow GitHub Actions to create and approve pull requests".

## Access

`environment.toml` says who may do what on the package feed. `pykit provision` refuses a file that lets anyone but the pipeline publish.

## Moving to a real Azure project

1. Set `FeedUrl` in `azure-pipelines.yml` to your organization, project and feed.
2. Give the project's build service the "Feed Publisher" role, and developers "Feed Reader".
3. Create a pipeline from the file. `System.AccessToken` is provided by Azure.
