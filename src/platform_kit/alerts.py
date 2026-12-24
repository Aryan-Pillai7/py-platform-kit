# Alerts: posts a short JSON message to a webhook. A failed delivery is logged and never stops the service.

import json
import urllib.request

from .logs import get_logger
from .retry import retry

log = get_logger(__name__)


# One per service. Without a webhook, alerts go to the error log instead.
class Alerter:
    def __init__(self, service, env, webhook=None):
        self.service, self.env, self.webhook = service, env, webhook

    def send(self, text, **fields):
        message = {
            "text": f"[{self.env}] {self.service}: {text}",
            "service": self.service,
            "env": self.env,
            **fields,
        }
        if not self.webhook:
            log.error("Alert (no webhook set): %s", message["text"], extra=fields)
            return False
        try:
            self._post(json.dumps(message, default=str).encode())
            return True
        except (OSError, ValueError) as error:
            # Only the type is logged, because the message can contain the webhook address.
            log.error("Alert not delivered: %s", message["text"], extra={"error": type(error).__name__})
            return False

    @retry(attempts=3, base=0.2, on=(OSError,), timeout=15)
    def _post(self, body):
        if not self.webhook.startswith(("http://", "https://")):
            raise ValueError("webhook must be an http address")
        request = urllib.request.Request(  # noqa: S310
            self.webhook, body, {"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=5):  # noqa: S310
            pass
