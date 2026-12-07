#
# Copyright (C) 2026 Genius Dynamics
# SPDX-License-Identifier: GPL-3.0-or-later
#

"""Test client: S3 requests with the output of grant-client. The grant
(secret key included) comes from stdin, never from argv:

    runagent -m seaweedfs1 python3 /tmp/s3-probe.py put|get|head|list|delete BUCKET [KEY] < grant.json

BUCKET "-" means the bucket of the grant. Prints a JSON object without
secrets: {"ok": bool, "status": int, ...}.
"""

import hashlib
import json
import sys
import seaweedfs_ns8 as sw

op, bucket = sys.argv[1], sys.argv[2]
key = sys.argv[3] if len(sys.argv) > 3 else "probe/object.txt"
grant = json.load(sys.stdin)
bucket = grant["bucket"] if bucket == "-" else bucket
body = ("ns8-seaweedfs probe " + key + "\n").encode()
args = (grant["endpoint"], grant["access_key"], grant["secret_key"])
result = {}
if op == "put":
    status, _ = sw.s3_request(*args, "PUT", f"/{bucket}/{key}", body=body)
elif op == "get":
    status, data = sw.s3_request(*args, "GET", f"/{bucket}/{key}")
    result["content_ok"] = data == body
elif op == "head":
    status, _ = sw.s3_request(*args, "HEAD", f"/{bucket}/{key}")
elif op == "list":
    status, data = sw.s3_request(*args, "GET", f"/{bucket}", query={"list-type": "2"})
    result["has_key"] = f"<Key>{key}</Key>".encode() in data
elif op == "delete":
    status, _ = sw.s3_request(*args, "DELETE", f"/{bucket}/{key}")
else:
    raise SystemExit(f"unknown operation {op}")
result["status"] = status
result["ok"] = 200 <= status < 300 and result.get("content_ok", True)
result["body_sha256"] = hashlib.sha256(body).hexdigest()[:12]
print(json.dumps(result))
