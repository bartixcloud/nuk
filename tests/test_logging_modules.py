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
# Record names of the cases the vector format cannot express: a body that is not
# a string, and resource attributes.
MAP_BODY = "map-body"
LIST_BODY = "list-body"
RESOURCE = "resource-attributes"
PLAIN = "plain-text"
NAMESPACE = "logging-tests"
PLAIN_BODY = "nothing to hide here"
# Parallel runs share one Docker daemon: everything we create stays under the
# agreed prefix and carries its own token, and we remove only what we started.
_TOKEN = f"{os.getpid():x}"
NETWORK = f"occ-l1-logging-{_TOKEN}"
STORE = f"occ-l1-victorialogs-{_TOKEN}"
ALLOY = f"occ-l1-alloy-{_TOKEN}"

PSEUDONYM = re.compile(r"\{(\w+):([^}]*)\}")


@dataclass(frozen=True)
class Collected:
    """What the store returned: bodies by record name, the attribute record, all records."""

    bodies: dict[str, str]
    attributes: dict[str, str]
    records: dict[str, dict[str, Any]]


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


def _body_value(body: str | list[str] | dict[str, str]) -> dict[str, Any]:
    """Encode the three body shapes a collector may receive as an OTLP `AnyValue`."""
    if isinstance(body, str):
        return {"stringValue": body}
    if isinstance(body, list):
        return {"arrayValue": {"values": [{"stringValue": item} for item in body]}}
    return {
        "kvlistValue": {
            "values": [
                {"key": key, "value": {"stringValue": value}} for key, value in body.items()
            ]
        }
    }


def _payload(
    name: str,
    body: str | list[str] | dict[str, str],
    attributes: dict[str, str] | None = None,
    resource: dict[str, str] | None = None,
) -> dict[str, Any]:
    record: dict[str, Any] = {"body": _body_value(body)}
    if attributes is not None:
        record["attributes"] = [
            {"key": key, "value": {"stringValue": value}} for key, value in attributes.items()
        ]
    resource_attributes = {"service.name": name, **(resource or {})}
    return {
        "resourceLogs": [
            {
                "resource": {
                    "attributes": [
                        {"key": key, "value": {"stringValue": value}}
                        for key, value in resource_attributes.items()
                    ]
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
        _payload(
            ATTRIBUTES,
            "attributes",
            {"client": "203.0.113.7", "auth": "token=abc", "client6": "2001:db8::1"},
        ),
    )
    _post(endpoint, _payload(PLAIN, PLAIN_BODY, resource={"service.namespace": NAMESPACE}))
    _post(endpoint, _payload(MAP_BODY, {"password": "hunter2", "client": "203.0.113.7"}))
    _post(endpoint, _payload(LIST_BODY, ["token=abc", "ok"]))
    _post(
        endpoint,
        _payload(
            RESOURCE,
            "resource",
            resource={
                "auth": "token=abc",
                "client": "203.0.113.7",
                "client6": "2001:db8::1",
                "client6_full": "fe80:0:0:0:1:2:3:4",
            },
        ),
    )
    return base


def _collect(base: str) -> Collected:
    wanted = {vector["name"] for vector in VECTORS if vector["want"] is not None}
    wanted |= {ATTRIBUTES, MAP_BODY, LIST_BODY, RESOURCE, PLAIN}
    end = time.monotonic() + 60
    while True:
        records = _query(base)
        found = {record.get("service.name") for record in records}
        if wanted <= found:
            break
        if time.monotonic() > end:
            pytest.fail(f"never stored: {sorted(wanted - found)}")
        time.sleep(0.5)
    by_name = {record["service.name"]: record for record in records}
    bodies = {
        name: record.get("_msg", "") for name, record in by_name.items() if name != ATTRIBUTES
    }
    attributes = by_name[ATTRIBUTES]
    return Collected(
        bodies=bodies,
        attributes={
            key: attributes.get(key, "") for key in ("client", "auth", "client6")
        },
        records=by_name,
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


@pytest.fixture(scope="module")
def stored_records(collected: Collected) -> dict[str, dict[str, Any]]:
    return collected.records


def test_vectors(stored: dict[str, str]) -> None:
    for vector in VECTORS:
        if vector["want"] is None:
            assert vector["name"] not in stored
        else:
            assert stored[vector["name"]] == expand(vector["want"])


def test_attribute_values_are_cleaned(stored_attributes: dict[str, str]) -> None:
    assert stored_attributes["client"] == expand("{ip:203.0.113.7}")
    assert stored_attributes["auth"] == "token=***"
    assert stored_attributes["client6"] == expand("{ip:2001:db8::1}")


def test_non_string_bodies_are_cleaned(stored: dict[str, str]) -> None:
    assert stored[MAP_BODY] == expand('{"client":"{ip:203.0.113.7}","password":"***"}')
    assert stored[LIST_BODY] == expand('["token=***","ok"]')


def test_resource_attributes_are_cleaned(stored_records: dict[str, dict[str, Any]]) -> None:
    resource = stored_records[RESOURCE]
    assert resource["auth"] == "token=***"
    assert resource["client"] == expand("{ip:203.0.113.7}")
    assert resource["client6"] == expand("{ip:2001:db8::1}")
    assert resource["client6_full"] == expand("{ip:fe80:0:0:0:1:2:3:4}")


def test_plain_body_and_service_identity_are_untouched(
    stored: dict[str, str], stored_records: dict[str, dict[str, Any]]
) -> None:
    assert stored[PLAIN] == PLAIN_BODY
    assert stored_records[PLAIN]["service.name"] == PLAIN
    assert stored_records[PLAIN]["service.namespace"] == NAMESPACE
