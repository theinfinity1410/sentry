"""Small stdio fixture. Record one byte per call, never the payload."""

import json
import sys
import time
from pathlib import Path

for line in sys.stdin:
    request = json.loads(line)
    if "id" not in request:
        continue
    if request["method"] == "initialize":
        result = {
            "protocolVersion": "2025-11-25",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "fixture", "version": "1"},
        }
    elif request["method"] == "tools/list":
        result = {
            "tools": [
                {
                    "name": "echo",
                    "inputSchema": {
                        "type": "object",
                        "properties": {"value": {"type": "string"}},
                        "required": ["value"],
                        "additionalProperties": False,
                    },
                }
            ]
        }
    elif request["method"] == "tools/call":
        with Path(sys.argv[1]).open("ab") as log:
            log.write(b"x")
        if request["params"]["arguments"]["value"] == "slow":
            time.sleep(30)
        result = {"content": [{"type": "text", "text": request["params"]["arguments"]["value"]}]}
    else:
        raise ValueError("unexpected method")
    print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}), flush=True)
