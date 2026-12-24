# Settings: one file per environment, overridden by environment variables, checked at start-up.
# Rules for staging and prod are stricter, and secrets are refused in files for those two.

import os
from pathlib import Path
from typing import Literal, TypeVar, get_args

from pydantic import SecretStr, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["dev", "staging", "prod"]
PREFIX = "APP_"


class SettingsError(Exception):
    pass


# Base settings of every service. Subclass it to add your own; each field is read from APP_<NAME>.
class ServiceSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix=PREFIX, extra="forbid", env_file_encoding="utf-8")

    env: Environment
    name: str
    debug: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["json", "text"] = "json"
    trace_exporter: Literal["none", "console", "otlp"] = "otlp"
    otlp_endpoint: str | None = None
    alert_webhook: SecretStr | None = None
    host: str = "127.0.0.1"
    port: int = 8080

    @model_validator(mode="after")
    def check_environment_rules(self):
        problems = []
        if self.trace_exporter == "otlp" and not self.otlp_endpoint:
            problems.append("otlp_endpoint is needed when trace_exporter is otlp")
        if self.env != "dev":
            if self.debug or self.log_level == "DEBUG":
                problems.append(f"debug output is not allowed in {self.env}")
            if self.trace_exporter != "otlp":
                problems.append(f"trace_exporter must be otlp in {self.env}")
            if not self.alert_webhook:
                problems.append(f"alert_webhook is needed in {self.env}: set {PREFIX}ALERT_WEBHOOK")
        if self.env == "prod":
            webhook = self.alert_webhook.get_secret_value() if self.alert_webhook else "https://"
            for name, url in (("otlp_endpoint", self.otlp_endpoint), ("alert_webhook", webhook)):
                if url and not url.startswith("https://"):
                    problems.append(f"{name} must use https in prod")
        if problems:
            raise ValueError("; ".join(problems))
        return self


S = TypeVar("S", bound=ServiceSettings)


# Entry point for settings: picks the file for APP_ENV, applies overrides, and reports every problem at once.
def load(settings: type[S], env: str | None = None, config_dir: str | Path = "config") -> S:
    env = env or os.environ.get(PREFIX + "ENV", "dev")
    if env not in get_args(Environment):
        raise SettingsError(f"Unknown environment {env!r}: use dev, staging or prod")
    file = Path(config_dir) / f"{env}.env"
    if not file.is_file():
        raise SettingsError(f"No settings file at {file}")
    if env != "dev":
        _refuse_secrets(settings, file)
    try:
        return settings(_env_file=file, env=env)
    except ValidationError as error:
        # Values are left out because they may be secrets.
        lines = [f"  {'.'.join(map(str, e['loc'])) or 'settings'}: {e['msg']}" for e in error.errors()]
        raise SettingsError(f"Settings for {env} are not valid:\n" + "\n".join(lines)) from None


def _refuse_secrets(settings, file):
    secret = {
        (PREFIX + name).upper()
        for name, field in settings.model_fields.items()
        if "Secret" in str(field.annotation)
    }
    for line in file.read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key.removeprefix("export ").strip().upper() in secret and value.strip():
            raise SettingsError(
                f"{key.strip()} is a secret: set it as an environment variable, not in {file}"
            )
