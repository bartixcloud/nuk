"""The shared Alloy modules against a real VictoriaLogs.

`vectors.json` is the contract: every vector is pushed through the same chain
the fleet and AKD will use (scrub -> proben -> pseudonym) and read back from the
store, so what we assert is what a reader would see. Docker is required; the
module skips without a reachable daemon.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

pytestmark = pytest.mark.integration

if TYPE_CHECKING:
    from collections.abc import Iterator

ROOT = Path(__file__).resolve().parents[1]
MODULES = ROOT / "logging" / "alloy"
HARNESS = Path(__file__).resolve().parent / "logging" / "harness.alloy"
VECTORS: list[dict[str, Any]] = json.loads((MODULES / "vectors.json").read_text(encoding="utf-8"))

KEY = "test-key"
ATTRIBUTES = "attributes"
# Parallel runs share one Docker daemon: everything we create stays under the
# agreed prefix and carries its own token, and we remove only what we started.
_TOKEN = f"{os.getpid():x}"
NETWORK = f"occ-l1-logging-{_TOKEN}"
STORE = f"occ-l1-victorialogs-{_TOKEN}"
ALLOY = f"occ-l1-alloy-{_TOKEN}"

PSEUDONYM = re.compile(r"\{(\w+):([^}]*)\}")


@dataclass(frozen=True)
class Collected:
    """What the store returned: bodies by vector name, plus the attribute record."""

    bodies: dict[str, str]
    attributes: dict[str, str]


def expand(want: str) -> str:
    """Replace `{kind:V}` with `kind:` plus the first 12 hex of sha256(key + V)."""

    def substitute(match: re.Match[str]) -> str:
        digest = hashlib.sha256((KEY + match.group(2)).encode()).hexdigest()[:12]
        return f"{match.group(1)}:{digest}"

    return PSEUDONYM.sub(substitute, want)


def _docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args], check=check, capture_output=True, text=True, timeout=120
    )


def _host_port(container: str, port: int) -> int:
    published = _docker("port", container, f"{port}/tcp").stdout.strip().splitlines()[0]
    return int(published.rsplit(":", 1)[1])


def _wait_http(url: str, deadline: float = 60.0) -> None:
    end = time.monotonic() + deadline
    while True:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                response.read()
            return
        except OSError:
            if time.monotonic() > end:
                raise
            time.sleep(0.25)


def _post(endpoint: str, payload: dict[str, Any]) -> None:
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        assert response.status == 200


def _wait_post(endpoint: str, deadline: float = 60.0) -> None:
    """Poll until the OTLP receiver accepts an empty batch."""
    end = time.monotonic() + deadline
    while True:
        try:
            _post(endpoint, {"resourceLogs": []})
            return
        except OSError:
            if time.monotonic() > end:
                raise
            time.sleep(0.25)


def _payload(
    name: str, body: str, attributes: dict[str, str] | None = None
) -> dict[str, Any]:
    record: dict[str, Any] = {"body": {"stringValue": body}}
    if attributes is not None:
        record["attributes"] = [
            {"key": key, "value": {"stringValue": value}} for key, value in attributes.items()
        ]
    return {
        "resourceLogs": [
            {
                "resource": {
                    "attributes": [{"key": "service.name", "value": {"stringValue": name}}]
                },
                "scopeLogs": [{"logRecords": [record]}],
            }
        ]
    }


def _query(base: str) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode({"query": "*", "limit": "1000"})
    with urllib.request.urlopen(f"{base}/select/logsql/query?{params}", timeout=10) as response:
        text = response.read().decode()
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _start() -> str:
    """Bring up store and harness, push every vector, return the store's base URL."""
    _docker("network", "create", NETWORK)
    _docker(
        "run",
        "-d",
        "--name",
        STORE,
        "--network",
        NETWORK,
        "--network-alias",
        "victorialogs",
        "-p",
        "127.0.0.1::9428",
        "victoriametrics/victoria-logs:v1.53.0",
    )
    _docker(
        "run",
        "-d",
        "--name",
        ALLOY,
        "--network",
        NETWORK,
        "-p",
        "127.0.0.1::4318",
        "-e",
        f"LOG_PSEUDO_KEY={KEY}",
        "-v",
        f"{MODULES}:/etc/alloy/module:ro",
        "-v",
        f"{HARNESS}:/etc/alloy/config.alloy:ro",
        "grafana/alloy:v1.21.0",
        "run",
        "--stability.level=public-preview",
        "/etc/alloy/config.alloy",
    )
    base = f"http://127.0.0.1:{_host_port(STORE, 9428)}"
    _wait_http(f"{base}/health")
    endpoint = f"http://127.0.0.1:{_host_port(ALLOY, 4318)}/v1/logs"
    _wait_post(endpoint)
    for vector in VECTORS:
        _post(endpoint, _payload(vector["name"], vector["body"]))
    _post(
        endpoint,
        _payload(ATTRIBUTES, "attributes", {"client": "203.0.113.7", "auth": "token=abc"}),
    )
    return base


def _collect(base: str) -> Collected:
    wanted = {vector["name"] for vector in VECTORS if vector["want"] is not None}
    wanted.add(ATTRIBUTES)
    end = time.monotonic() + 60
    while True:
        records = _query(base)
        found = {record.get("service.name") for record in records}
        if wanted <= found:
            break
        if time.monotonic() > end:
            pytest.fail(f"never stored: {sorted(wanted - found)}")
        time.sleep(0.5)
    bodies = {
        record["service.name"]: record.get("_msg", "")
        for record in records
        if record.get("service.name") != ATTRIBUTES
    }
    attributes = next(record for record in records if record.get("service.name") == ATTRIBUTES)
    return Collected(
        bodies=bodies,
        attributes={"client": attributes.get("client", ""), "auth": attributes.get("auth", "")},
    )


@pytest.fixture(scope="module")
def collected() -> Iterator[Collected]:
    if shutil.which("docker") is None:
        pytest.skip("docker is required")
    if _docker("info", check=False).returncode != 0:
        pytest.skip("docker daemon is not reachable")
    try:
        base = _start()
    except BaseException:
        _docker("rm", "-f", ALLOY, STORE, check=False)
        _docker("network", "rm", NETWORK, check=False)
        raise
    try:
        yield _collect(base)
    finally:
        _docker("rm", "-f", ALLOY, STORE, check=False)
        _docker("network", "rm", NETWORK, check=False)


@pytest.fixture(scope="module")
def stored(collected: Collected) -> dict[str, str]:
    return collected.bodies


@pytest.fixture(scope="module")
def stored_attributes(collected: Collected) -> dict[str, str]:
    return collected.attributes


def test_vectors(stored: dict[str, str]) -> None:
    for vector in VECTORS:
        if vector["want"] is None:
            assert vector["name"] not in stored
        else:
            assert stored[vector["name"]] == expand(vector["want"])


def test_attribute_values_are_cleaned(stored_attributes: dict[str, str]) -> None:
    assert stored_attributes["client"] == expand("{ip:203.0.113.7}")
    assert stored_attributes["auth"] == "token=***"
