#!/usr/bin/env python3
"""Local stdio-to-Streamable-HTTP bridge for desktop MCP clients (e.g., Claude Desktop).

Usage:
  PACT_MCP_URL=http://localhost:8000/mcp/v1 PACT_MCP_API_KEY=pact_mcp_... python scripts/pact_mcp_proxy.py
"""

import json
import os
import sys

import httpx


def main() -> int:
    url = os.environ.get("PACT_MCP_URL", "http://localhost:8000/mcp/v1").strip()
    api_key = os.environ.get("PACT_MCP_API_KEY", "").strip()
    if not api_key:
        sys.stderr.write("PACT_MCP_API_KEY environment variable is required.\n")
        return 1

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    with httpx.Client(timeout=60.0) as client:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as exc:
                err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
                sys.stdout.write(json.dumps(err) + "\n")
                sys.stdout.flush()
                continue

            try:
                resp = client.post(url, headers=headers, json=payload)
                if resp.status_code == 202 or not resp.text:
                    continue
                sys.stdout.write(resp.text.strip() + "\n")
                sys.stdout.flush()
            except Exception as exc:
                req_id = payload.get("id") if isinstance(payload, dict) else None
                err = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32005, "message": f"Bridge error: {exc}"}}
                sys.stdout.write(json.dumps(err) + "\n")
                sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
