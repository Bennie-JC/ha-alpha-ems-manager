"""Onboarding and access-token calls against a running Home Assistant.

Standard library only. The onboarding steps differ per HA version; they live in
``create_owner`` only (written against 2026.12: ``POST /api/onboarding/users``
returns an ``auth_code`` that ``POST /auth/token`` exchanges).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

CLIENT_ID_PATH = "/"
OWNER_NAME = "E2E Owner"
OWNER_USERNAME = "e2e-owner"
TOKEN_FILE = "token.json"


def token_path(workdir: Path) -> Path:
    return workdir / TOKEN_FILE


def _request(url: str, *, data: bytes | None = None, headers: dict | None = None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=15) as response:
        return json.loads(response.read() or b"null")


def create_owner(base_url: str, password: str) -> str:
    """Create the onboarding owner; return the access token."""
    client_id = base_url + CLIENT_ID_PATH
    body = json.dumps(
        {
            "client_id": client_id,
            "name": OWNER_NAME,
            "username": OWNER_USERNAME,
            "password": password,
            "language": "en",
        }
    ).encode()
    created = _request(
        base_url + "/api/onboarding/users",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    form = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "code": created["auth_code"],
            "client_id": client_id,
        }
    ).encode()
    return _request(base_url + "/auth/token", data=form)["access_token"]


#: Onboarding steps left after the owner exists; until all are done the frontend
#: redirects every page to ``onboarding.html``.
REMAINING_STEPS = ("core_config", "analytics", "integration")


def finish_onboarding(base_url: str, token: str) -> list[str]:
    """Complete the remaining onboarding steps; return the steps that were posted."""
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    steps = _request(base_url + "/api/onboarding")
    done = {item["step"] for item in steps if item.get("done")}
    posted = []
    for step in REMAINING_STEPS:
        if step in done:
            continue
        body: dict = {}
        if step == "integration":
            body = {
                "client_id": base_url + CLIENT_ID_PATH,
                "redirect_uri": base_url + "/?auth_callback=1",
            }
        _request(
            f"{base_url}/api/onboarding/{step}",
            data=json.dumps(body).encode(),
            headers=headers,
        )
        posted.append(step)
    return posted


def write_token(workdir: Path, token: str) -> Path:
    """Write the token to the temp dir only, readable by the owner alone."""
    path = token_path(workdir)
    path.write_text(json.dumps({"access_token": token}))
    path.chmod(0o600)
    return path


def api_get(base_url: str, token: str, path: str):
    return _request(base_url + path, headers={"Authorization": f"Bearer {token}"})
