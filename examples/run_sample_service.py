"""Simulate a service release followed by a reportable application error."""

import os
from pathlib import Path

from signaldesk_client import SignalDeskClient


def read_local_settings() -> dict[str, str]:
    """Read example credentials from api/.env without printing them."""
    settings_path = Path(__file__).resolve().parents[1] / "api" / ".env"
    values: dict[str, str] = {}
    if settings_path.exists():
        for line in settings_path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                name, value = line.split("=", 1)
                values[name.strip()] = value.strip().strip('"').strip("'")
    return values


settings = read_local_settings()
api_url = os.getenv("SIGNALDESK_API_URL", "http://127.0.0.1:8000")
api_key = settings.get("SIGNALDESK_DEMO_PROJECT_KEY")
if not api_key:
    raise SystemExit(
        "Add your project-scoped key as SIGNALDESK_DEMO_PROJECT_KEY in api/.env."
    )

client = SignalDeskClient(api_url, api_key)
release = client.record_deployment("sample-service", "2.3.0", "demo-commit")
print(f"Recorded release {release['version']} for {release['service']}.")

result = client.capture_error(
    service="sample-service",
    message="Example worker could not reach its database",
    environment="development",
)
print(f"Sent event {result['event_id']} to issue {result['issue_id']}.")
