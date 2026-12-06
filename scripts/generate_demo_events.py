"""Send a small, repeatable burst of sample errors to the local API."""

import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

API_URL = "http://127.0.0.1:8000/v1/events"
ENV_FILE = Path(__file__).resolve().parent.parent / "api" / ".env"
DEMO_EVENTS = [
    ("database", "Database connection timed out"),
    ("database", "Database connection timed out"),
    ("database", "Database connection timed out"),
    ("payments", "Payment provider returned status 503"),
    ("payments", "Payment provider returned status 502"),
    ("worker", "Job worker failed to process item 1842"),
    ("worker", "Job worker failed to process item 7291"),
]


def main() -> None:
    settings = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                name, value = line.split("=", 1)
                settings[name.strip()] = value.strip().strip('"').strip("'")
    api_key = settings.get("SIGNALDESK_INGESTION_KEY")
    if not api_key:
        print("Add SIGNALDESK_INGESTION_KEY to api/.env before sending events.")
        return
    print("Sending 7 demo errors to SignalDesk…")
    for service, message in DEMO_EVENTS:
        payload = json.dumps({
            "service": service,
            "message": message,
            "environment": "development",
        }).encode("utf-8")
        request = Request(
            API_URL,
            data=payload,
            headers={"Content-Type": "application/json", "X-API-Key": api_key},
            method="POST",
        )
        try:
            with urlopen(request, timeout=5) as response:
                result = json.loads(response.read().decode("utf-8"))
                print(
                    f"✓ {service}: {message} "
                    f"(issue {result['issue_id'][:8]})"
                )
        except HTTPError as error:
            print(f"API returned HTTP {error.code}: {error.read().decode('utf-8')}")
            return
        except URLError as error:
            print(f"Could not reach {API_URL}: {error.reason}")
            print("Make sure the API is running in its PowerShell window.")
            return
    print("Done. Refresh the SignalDesk dashboard to see the new events.")


if __name__ == "__main__":
    main()
