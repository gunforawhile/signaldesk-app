"""Tiny standard-library client used by the SignalDesk integration example."""

import json
from urllib.request import Request, urlopen


class SignalDeskClient:
    def __init__(self, api_url: str, api_key: str, timeout: float = 5.0):
        self.api_url = api_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def _post(self, path: str, payload: dict) -> dict:
        request = Request(
            f"{self.api_url}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-API-Key": self.api_key,
            },
            method="POST",
        )
        with urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def capture_error(
        self,
        service: str,
        message: str,
        environment: str = "development",
        client_event_id: str | None = None,
    ) -> dict:
        """Send an error event. Reuse client_event_id when retrying a request."""
        payload = {
            "service": service,
            "message": message,
            "environment": environment,
        }
        if client_event_id:
            payload["client_event_id"] = client_event_id
        return self._post("/v1/events", payload)

    def record_deployment(self, service: str, version: str, commit_sha: str | None = None) -> dict:
        """Add a release marker before the service starts handling traffic."""
        payload = {"service": service, "version": version}
        if commit_sha:
            payload["commit_sha"] = commit_sha
        return self._post("/v1/deployments", payload)
