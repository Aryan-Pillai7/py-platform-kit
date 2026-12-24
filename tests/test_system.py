# System tests: each one runs a whole flow with real processes, a real package feed and a real webhook.

import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.request
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from platform_kit import Service, ServiceSettings, SettingsError, load
from platform_kit.jobs import Cron
from platform_kit.tooling.cli import main as pykit
from platform_kit.tooling.feed import Feed

PROD = {"APP_ALERT_WEBHOOK": "https://hooks.example.com/x"}


def sh(*command, cwd, env=None, ok=True):
    environment = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV" and not k.startswith("APP_")}
    done = subprocess.run(
        command, cwd=cwd, env=environment | (env or {}), capture_output=True, text=True, encoding="utf-8"
    )
    assert (done.returncode == 0) == ok, done.stdout + done.stderr
    return done.stdout + done.stderr


def commit(project, message):
    sh("git", "add", ".", cwd=project)
    sh(
        "git",
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@t",
        "commit",
        "--allow-empty",
        "-m",
        message,
        cwd=project,
    )


@contextmanager
def receiver():
    """An HTTP server that keeps every request body it gets."""
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", received
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module")
def service(tmp_path_factory):
    parent = tmp_path_factory.mktemp("work")
    assert pykit(["new", "price-alerts", "--in", str(parent)]) == 0
    project = parent / "price-alerts"
    sh("git", "init", "-b", "main", cwd=project)
    for key, value in (("user.name", "t"), ("user.email", "t@t")):
        sh("git", "config", key, value, cwd=project)
    commit(project, "feat: start the service")
    return project


# pykit new -> run it -> production refuses unsafe settings.
def test_new_service_works_and_separates_environments(service):
    lock = (service / "uv.lock").read_text(encoding="utf-8")
    assert service.parent.name not in lock, "the lockfile must not hold paths of this computer"
    assert "{{" not in "".join(
        f.read_text(encoding="utf-8").replace("${{", "")
        for f in service.rglob("*")
        if f.is_file() and f.suffix != ".whl" and ".git" not in f.parts
    )

    output = sh("uv", "run", "--frozen", "price-alerts", "--once", cwd=service)
    assert "Greeting greeting=hello" in output and "span job greet" in output

    run = ("uv", "run", "--frozen", "price-alerts", "--once")
    assert "alert_webhook is needed in prod" in sh(*run, cwd=service, env={"APP_ENV": "prod"}, ok=False)
    for wrong in (
        {"APP_DEBUG": "true"},
        {"APP_OTLP_ENDPOINT": "http://plain.example.com"},
        {"APP_PORT": "x"},
    ):
        output = sh(*run, cwd=service, env={"APP_ENV": "prod"} | PROD | wrong, ok=False)
        assert "not valid" in output and "Traceback" not in output and "hooks.example.com" not in output

    config = service / "config" / "prod.env"
    original = config.read_text(encoding="utf-8")
    try:
        config.write_text(original + "APP_ALERT_WEBHOOK=https://hooks.example.com/x\n", encoding="utf-8")
        with pytest.raises(SettingsError, match="is a secret"):
            load(ServiceSettings, "prod", config.parent)
        config.write_text(original + "APP_PROT=1\n", encoding="utf-8")
        with pytest.raises(SettingsError, match="app_prot"):
            load(ServiceSettings, "prod", config.parent)
    finally:
        config.write_text(original, encoding="utf-8", newline="\n")


# A running service: health over HTTP, retries, one failure alert, one recovery alert, and traces that match.
def test_jobs_run_on_schedule_retry_alert_once_and_recover(caplog):
    with receiver() as (url, received):
        service = Service(
            ServiceSettings(
                env="staging", name="demo", otlp_endpoint=url, alert_webhook=url + "/alerts", port=0
            )
        )
        logging.getLogger().addHandler(caplog.handler)
        failures = [True] * 7

        @service.job(every=0.05, base=0.001)
        def flaky():
            if failures:
                failures.pop()
                raise ConnectionError("down")

        stop = threading.Event()
        runner = threading.Thread(target=service.run, args=(stop,))
        runner.start()
        deadline = time.monotonic() + 20
        while len([r for r in received if r[0] == "/alerts"]) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        port = next(r.port for r in caplog.records if r.message == "Service started")
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz") as reply:
            health = json.load(reply)
        stop.set()
        runner.join(10)
        assert not runner.is_alive()

    alerts = [json.loads(body) for path, body in received if path == "/alerts"]
    # Seven failures: two runs fail all three tries, then the third run works on its second try.
    assert [alert["status"] for alert in alerts] == ["failed", "recovered"]
    assert health["status"] == "ok" and health["jobs"]["flaky"]["runs"] >= 3
    spans = b"".join(body for path, body in received if path == "/v1/traces")
    assert bytes.fromhex(alerts[0]["trace_id"]) in spans and b"job flaky" in spans

    # Schedules: steps, lists, weekdays, Sunday as 7, leap days, and mistakes.
    friday = datetime(2026, 12, 25, 10, 30, tzinfo=UTC)
    expected = {
        "*/20 * * * *": (25, 10, 40),
        "30 10 * * *": (26, 10, 30),
        "0 6 * * 1-5": (28, 6, 0),
        "0 0 31 * 7": (27, 0, 0),
        "15 8,20 * 12 *": (25, 20, 15),
    }
    for schedule, (day, hour, minute) in expected.items():
        assert Cron(schedule).next(friday) == datetime(2026, 12, day, hour, minute, tzinfo=UTC), schedule
    assert Cron("0 0 29 2 *").next(friday).year == 2028
    for wrong in ("* * * *", "60 * * * *", "*/0 * * * *", "a * * * *"):
        with pytest.raises(ValueError):
            Cron(wrong)


# Fresh copies come up identical, and a developer's token cannot publish.
def test_provisioning_is_repeatable_and_gives_least_access(service, tmp_path, capsys):
    copy = tmp_path / "copy"
    sh("git", "clone", "-q", str(service), str(copy), cwd=tmp_path)
    results = []
    for project in (service, copy, copy):
        assert pykit(["provision", str(project)]) == 0
        results.append(capsys.readouterr().out)
    assert results[0] == results[1] == results[2] and "access       read\n" in results[0]

    token = (copy / ".pykit" / "developer.token").read_text(encoding="utf-8")
    with Feed(copy / ".pykit" / "feed").serve() as url:
        wheel = str(next((service / "vendor").glob("*.whl")))
        upload = ("uv", "publish", "--trusted-publishing", "never", "--username", "x", "--publish-url")
        assert "403" in sh(*upload, f"{url}/upload/", "--password", token, wheel, cwd=copy, ok=False)
        assert "401" in sh(*upload, f"{url}/upload/", "--password", "wrong", wheel, cwd=copy, ok=False)

    rules = copy / "environment.toml"
    rules.write_text(rules.read_text().replace('developer = ["read"]', 'developer = ["read", "publish"]'))
    assert pykit(["provision", str(copy)]) == 1
    assert "only the pipeline may publish" in capsys.readouterr().err


# Commits -> version and changelog -> pipeline -> feed -> install -> the installed kit creates a service.
def test_release_goes_through_the_pipeline_to_the_feed_and_installs(service, tmp_path, capsys):
    pipeline = ["pipeline", str(service / "azure-pipelines.yml"), "--skip", "Image", "--ref"]
    settings = service / "config" / "dev.env"
    unix = settings.read_bytes()
    settings.write_bytes(unix + b"APP_PORT=9\n")
    assert pykit(["release", str(service)]) == 1  # uncommitted work is refused
    settings.write_bytes(unix.replace(b"\n", b"\r\n"))  # Windows line endings alone are not a change
    assert pykit(["release", str(service)]) == 0  # the first release keeps 0.1.0
    commit(service, "fix: round prices")
    commit(service, "feat(api)!: rename the price field")
    assert pykit(["release", str(service)]) == 0  # breaking, but still 0.x
    assert "Released 0.2.0" in capsys.readouterr().out
    assert pykit(["release", str(service)]) == 1
    changelog = (service / "CHANGELOG.md").read_text(encoding="utf-8")
    assert changelog.index("## 0.2.0") < changelog.index("- Round prices") < changelog.index("## 0.1.0")

    assert pykit([*pipeline, "refs/heads/main"]) == 0
    assert "Publish: skipped" in capsys.readouterr().out
    assert pykit([*pipeline, "refs/tags/v9.9.9"]) == 1
    assert "tag matches the version failed" in capsys.readouterr().err
    assert pykit([*pipeline, "refs/tags/v0.2.0"]) == 0
    assert pykit([*pipeline, "refs/tags/v0.2.0"]) == 1
    assert "409" in capsys.readouterr().err

    feed = Feed(service / ".pykit" / "feed")
    kit = next((service / "vendor").glob("*.whl"))
    assert feed.add(kit.name, kit.read_bytes())[0] == 200
    token = feed.grant("reader", ["read"])
    with feed.serve() as url:
        index = url.replace("://", f"://azure:{token}@") + "/simple/"
        sh("uv", "venv", "-q", "--python", sys.executable, cwd=tmp_path)
        sh("uv", "pip", "install", "--index", index, "price-alerts==0.2.0", cwd=tmp_path)
    folder = tmp_path / ".venv" / ("Scripts" if os.name == "nt" else "bin")
    assert "Name: price-alerts" in sh("uv", "pip", "show", "price-alerts", cwd=tmp_path)

    # The kit installed from the feed is complete: it can create another service by itself.
    sh(str(folder / "pykit"), "new", "second", cwd=tmp_path)
    assert "Greeting" in sh("uv", "run", "second", "--once", cwd=tmp_path / "second")


# An existing project runs through the kit, keeps its files, and is restored if adoption fails.
def test_adopting_an_existing_project(tmp_path, capsys):
    (tmp_path / "report.py").write_text("print('rows: 42')\n")
    (tmp_path / "Dockerfile").write_text("FROM scratch\n")
    assert pykit(["adopt", str(tmp_path), "--run", "python report.py", "--cron", "0 6 * * *"]) == 0
    assert "left as they were: Dockerfile" in capsys.readouterr().out
    assert (tmp_path / "Dockerfile").read_text() == "FROM scratch\n"
    assert pykit(["pipeline", str(tmp_path / "azure-pipelines.yml"), "--skip", "Image"]) == 0
    assert "rows: 42" in sh("uv", "run", "--group", "service", "python", "service.py", "--once", cwd=tmp_path)
    (tmp_path / "report.py").write_text("raise SystemExit(3)\n")
    assert pykit(["pipeline", str(tmp_path / "azure-pipelines.yml"), "--skip", "Image"]) == 1

    # A project that cannot be locked is left exactly as it was.
    broken = tmp_path / "broken"
    broken.mkdir()
    text = '[project]\nname = "broken"\nversion = "1"\nrequires-python = "==3.9.*"\n'
    (broken / "pyproject.toml").write_text(text)
    assert pykit(["adopt", str(broken), "--run", "python x.py"]) == 1
    assert [f.name for f in broken.rglob("*") if f.is_file()] == ["pyproject.toml"]
    assert (broken / "pyproject.toml").read_text() == text
