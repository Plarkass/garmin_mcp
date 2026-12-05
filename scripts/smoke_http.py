#!/usr/bin/env python3
"""Smoke-test a running garmin-mcp HTTP server (streamable-http).

Checks, without Garmin credentials:
  - /healthz answers 200 (process up), /readyz answers 200 or 503;
  - /mcp refuses a request without the bearer token (401) and with a wrong one;
  - with the token, MCP initialize succeeds and tools/list returns at least
    --min-tools tools, including a few that must always be there.

Stdlib only, so it runs anywhere Python does. Exit code 0 on success.

    python scripts/smoke_http.py --url http://127.0.0.1:8000 --token "$TOKEN"
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

REQUIRED_TOOLS = ("get_full_name", "get_activities", "get_sleep_data")
ACCEPT = "application/json, text/event-stream"


def request(url, *, method="GET", token=None, body=None, session=None, timeout=10):
    headers = {"Accept": ACCEPT}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if session:
        headers["Mcp-Session-Id"] = session
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, _lower(resp.headers), resp.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, _lower(err.headers), err.read().decode()


def _lower(headers):
    return {key.lower(): value for key, value in headers.items()}


def jsonrpc_payload(text):
    """Return the JSON-RPC message from a JSON or SSE response body."""
    text = text.strip()
    if text.startswith("{"):
        return json.loads(text)
    for line in text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    raise ValueError(f"no JSON-RPC message in response: {text[:200]!r}")


def wait_until_up(base, deadline):
    while True:
        try:
            status, _, _ = request(f"{base}/healthz", timeout=3)
            if status == 200:
                return
        except OSError:
            pass
        if time.monotonic() > deadline:
            raise SystemExit(f"FAIL: {base}/healthz never answered 200")
        time.sleep(1)


def check(condition, message):
    if not condition:
        raise SystemExit(f"FAIL: {message}")
    print(f"ok   {message}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", required=True, help="base URL, e.g. http://127.0.0.1:8000")
    parser.add_argument("--token", required=True, help="GARMIN_MCP_HTTP_TOKEN of the server")
    parser.add_argument("--min-tools", type=int, default=50)
    parser.add_argument("--wait", type=float, default=60, help="seconds to wait for /healthz")
    args = parser.parse_args()
    base = args.url.rstrip("/")
    mcp = f"{base}/mcp"

    wait_until_up(base, time.monotonic() + args.wait)
    print("ok   /healthz answers 200")

    status, _, _ = request(f"{base}/readyz")
    check(status in (200, 503), f"/readyz answers 200/503 without auth (got {status})")

    init = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "smoke-test", "version": "1"},
        },
    }
    status, headers, _ = request(mcp, method="POST", body=init)
    check(status == 401, f"/mcp without token is refused (got {status})")
    check("Bearer" in headers.get("www-authenticate", ""), "401 advertises the Bearer scheme")

    status, _, _ = request(mcp, method="POST", body=init, token=args.token + "x")
    check(status == 401, f"/mcp with a wrong token is refused (got {status})")

    status, headers, text = request(mcp, method="POST", body=init, token=args.token)
    check(status == 200, f"MCP initialize with the token succeeds (got {status}: {text[:200]})")
    reply = jsonrpc_payload(text)
    check("result" in reply, f"initialize returns a result ({str(reply)[:200]})")
    session = headers.get("mcp-session-id")

    request(
        mcp,
        method="POST",
        token=args.token,
        session=session,
        body={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )

    status, _, text = request(
        mcp,
        method="POST",
        token=args.token,
        session=session,
        body={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    )
    check(status == 200, f"tools/list succeeds (got {status}: {text[:200]})")
    tools = [tool["name"] for tool in jsonrpc_payload(text)["result"]["tools"]]
    check(len(tools) >= args.min_tools, f"{len(tools)} tools registered (>= {args.min_tools})")
    missing = [name for name in REQUIRED_TOOLS if name not in tools]
    check(not missing, f"core tools present ({', '.join(REQUIRED_TOOLS)})")

    print("smoke test passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
