#
# Copyright (C) 2026 Genius Dynamics
# SPDX-License-Identifier: GPL-3.0-or-later
#

"""Shared helpers of the ns8-seaweedfs actions, events and commands.

Secrets (S3 keys of the module and of its clients, the OIDC client secret
and the oauth2-proxy cookie secret) live in 0600 files under the state
directory. They are never written to the module environment, the cluster
Redis, argv or logs. The S3 gateway needs the clear secret keys to check
SigV4 signatures, so state/clients.json holds them (0600, backed up).

SeaweedFS runs as one "weed server" process (master, volume server,
filer, S3 gateway) in the seaweedfs pod. Only the S3 port (and the
Iceberg catalog port when enabled) is published, on the node cluster VPN
address and loopback; the oauth2-proxy port of the admin dashboard is
published on loopback for Traefik. Master, volume and filer ports stay
inside the pod network namespace.

Optional server-side encryption (SSE-KMS) uses a transit key of an
ns8-openbao instance: the module asks for it with the shared
openbao_client.py (client provisioning, transit engine). The transit token
lives in state/openbao-client/transit.token (0600) and is rendered only
into the 0600 state/s3/s3.json, where SeaweedFS reads its "kms" block.
"""

import datetime
import fcntl
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

SERVICE = "s3"
EVENT_CHANGED = "service-s3-changed"
REGION = "us-east-1"
ADMIN_IDENTITY = "ns8admin"
IDENTITY_PREFIX = "client-"

POD_UNIT = "seaweedfs.service"
SERVER_UNIT = "seaweedfs-server.service"
ADMIN_UNIT = "seaweedfs-admin.service"
OAUTH2_UNIT = "seaweedfs-oauth2-proxy.service"
SERVER_CONTAINER = "seaweedfs-server"

# Paths inside the containers
DATA_DIR = "/srv/seaweedfs"
ADMIN_DATA_DIR = "/srv/admin"
S3_CONFIG_DIR = "/etc/ns8-s3"
BACKUP_DIR = DATA_DIR + "/ns8-backup"
BACKUP_META = BACKUP_DIR + "/filer-meta.gz"

# Ports inside the pod network namespace
INNER = {"master": 9333, "volume": 8080, "filer": 8888, "s3": 8333, "iceberg": 8181,
         "admin": 12535, "oauth2": 4180}

CLIENT_ID_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,62}$")
BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")
ACCESS_MODES = ("readwrite", "read")

DEFAULTS = {
    "SEAWEEDFS_VOLUME_SIZE_LIMIT_MB": "1024",
    "SEAWEEDFS_MIN_FREE_SPACE_PERCENT": "5",
}


def log(*args):
    print(*args, file=sys.stderr)


def _agent():
    import agent
    return agent


def warning(msg):
    log(_agent().SD_WARNING + msg)


def env(name, default=""):
    return os.environ.get(name, default)


def env_bool(name):
    return env(name).lower() in ("1", "true", "yes")


def reload_environment():
    """Load state/environment into os.environ: an action step sees the
    variables written by previous steps of the same action only this way"""
    os.environ.update(_agent().read_envfile(state_path("environment")))


# ---------------------------------------------------------------------------
# State files and secrets
# ---------------------------------------------------------------------------

def state_dir():
    return os.environ.get("AGENT_STATE_DIR") or os.getcwd()


def state_path(*parts):
    return os.path.join(state_dir(), *parts)


SECRETS_FILE = "secrets.env"
CLIENTS_FILE = "clients.json"


def write_private(path, text, mode=0o600):
    """Atomic write of a file that is created with the given mode"""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "w") as fp:
            fp.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def write_if_changed(path, text, mode=0o600):
    """Write the file only when its content differs. Returns True when written"""
    try:
        with open(path) as fp:
            if fp.read() == text:
                os.chmod(path, mode)
                return False
    except FileNotFoundError:
        pass
    write_private(path, text, mode)
    return True


def read_envfile(path):
    values = {}
    try:
        with open(path) as fp:
            for line in fp:
                line = line.rstrip("\n")
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                values[key] = value
    except FileNotFoundError:
        pass
    return values


def envfile_text(values):
    for key, value in values.items():
        if "\n" in str(value):
            raise ValueError(f"newline in the value of {key}")
    return "".join(f"{k}={v}\n" for k, v in values.items())


def read_secrets():
    return read_envfile(state_path(SECRETS_FILE))


def write_secrets(values):
    write_private(state_path(SECRETS_FILE), envfile_text(dict(sorted(values.items()))))


def new_access_key():
    # 20 characters, upper case alphanumeric like AWS access key IDs
    return "NS8" + secrets.token_hex(9)[:17].upper()


def new_secret_key():
    # Hexadecimal: no escaping needed in JSON, env files or URLs
    return secrets.token_hex(20)


def ensure_secrets():
    values = read_secrets()
    changed = False
    generators = {
        "S3_ADMIN_ACCESS_KEY": new_access_key,
        "S3_ADMIN_SECRET_KEY": new_secret_key,
        # 32 ASCII characters: an AES-256 key for oauth2-proxy cookies
        "OAUTH2_PROXY_COOKIE_SECRET": lambda: secrets.token_hex(16),
    }
    for key, gen in generators.items():
        if not values.get(key):
            values[key] = gen()
            changed = True
    if changed:
        write_secrets(values)
    return values


class Lock:
    """Exclusive lock on state/<name>.lock, for read-modify-write of the
    client list by concurrent tasks"""

    def __init__(self, name="clients"):
        self.path = state_path(f".{name}.lock")
        self.fp = None

    def __enter__(self):
        self.fp = open(self.path, "a")
        fcntl.flock(self.fp, fcntl.LOCK_EX)
        return self

    def __exit__(self, *args):
        fcntl.flock(self.fp, fcntl.LOCK_UN)
        self.fp.close()


def load_clients():
    """{client_id: {bucket, access, iceberg, access_key, secret_key, updated}}"""
    try:
        with open(state_path(CLIENTS_FILE)) as fp:
            data = json.load(fp)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}


def save_clients(clients):
    write_private(state_path(CLIENTS_FILE), json.dumps(clients, indent=1, sort_keys=True) + "\n")


def public_client(client_id, entry):
    """Client description without the secret key, for reader actions"""
    return {
        "client_id": client_id,
        "identity": IDENTITY_PREFIX + client_id,
        "bucket": entry.get("bucket", ""),
        "access": entry.get("access", "readwrite"),
        "iceberg": bool(entry.get("iceberg")),
        "access_key": entry.get("access_key", ""),
        "updated": int(entry.get("updated", 0)),
    }


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def configured():
    return env("SEAWEEDFS_CONFIGURED") == "1"


def setting(name):
    return env(name, DEFAULTS.get(name, ""))


def iceberg_enabled():
    return env_bool("SEAWEEDFS_ICEBERG")


def admin_ui_enabled():
    return env_bool("SEAWEEDFS_ADMIN_UI")


def ports():
    """{"s3": port, "iceberg": port, "ui": port} from the module TCP ports"""
    raw = env("TCP_PORTS")
    values = []
    if "-" in raw and "," not in raw:
        a, _, b = raw.partition("-")
        if a.strip().isdigit() and b.strip().isdigit():
            values = list(range(int(a), int(b) + 1))
    else:
        values = [int(p) for p in raw.split(",") if p.strip().isdigit()]
    if not values and env("TCP_PORT").isdigit():
        values = [int(env("TCP_PORT"))]
    while len(values) < 3:
        values.append(0)
    return {"s3": values[0], "iceberg": values[1], "ui": values[2]}


_vpn_cache = {}


def vpn_ip(node_id=None, rdb=None):
    """VPN address of a node (the local one by default), "" if unknown"""
    node_id = str(node_id or env("NODE_ID"))
    if node_id in _vpn_cache:
        return _vpn_cache[node_id]
    value = ""
    try:
        rdb = rdb or _agent().redis_connect(use_replica=True)
        value = rdb.hget(f"node/{node_id}/vpn", "ip_address") or ""
        ipaddress.ip_address(value)
    except Exception as ex:
        if value:
            warning(f"Invalid VPN address of node {node_id}: {ex}")
        value = ""
    _vpn_cache[node_id] = value
    return value


def local_host():
    return vpn_ip() or "127.0.0.1"


def endpoint():
    return f"http://{local_host()}:{ports()['s3']}"


def local_endpoint():
    return f"http://127.0.0.1:{ports()['s3']}"


def public_endpoint():
    host = env("SEAWEEDFS_S3_HOST")
    return f"https://{host}" if host else ""


def iceberg_endpoint():
    return f"http://{local_host()}:{ports()['iceberg']}" if iceberg_enabled() else ""


def admin_ui_url():
    host = env("SEAWEEDFS_UI_HOST")
    return f"https://{host}/" if admin_ui_enabled() and host else ""


def seaweedfs_version():
    image = env("SEAWEEDFS_IMAGE")
    last = image.rsplit("/", 1)[-1]
    return last.rsplit(":", 1)[-1] if ":" in last else ""


def allowed_groups():
    return [g for g in env("SEAWEEDFS_OIDC_ALLOWED_GROUPS").split(",") if g]


# ---------------------------------------------------------------------------
# Rendering of the runtime files
# ---------------------------------------------------------------------------

def client_actions(bucket, access, iceberg=False):
    """Bucket-scoped legacy SeaweedFS actions of a client identity"""
    if access == "read":
        actions = [f"Read:{bucket}", f"List:{bucket}"]
        if iceberg:
            actions += [f"s3tables:Get*:{bucket}", f"s3tables:List*:{bucket}"]
    else:
        actions = [f"Read:{bucket}", f"Write:{bucket}", f"List:{bucket}", f"Tagging:{bucket}"]
        if iceberg:
            actions.append(f"s3tables:*:{bucket}")
    return actions


def s3_config_text(values=None, clients=None):
    """S3 identities: the module admin and one identity per client, plus
    the "kms" block when server-side encryption is active"""
    values = values or ensure_secrets()
    clients = load_clients() if clients is None else clients
    identities = [{
        "name": ADMIN_IDENTITY,
        "credentials": [{"accessKey": values["S3_ADMIN_ACCESS_KEY"],
                         "secretKey": values["S3_ADMIN_SECRET_KEY"]}],
        "actions": ["Admin", "Read", "Write", "List", "Tagging"],
    }]
    for client_id in sorted(clients):
        entry = clients[client_id]
        if not entry.get("access_key") or not entry.get("secret_key") or not entry.get("bucket"):
            continue
        identities.append({
            "name": IDENTITY_PREFIX + client_id,
            "credentials": [{"accessKey": entry["access_key"], "secretKey": entry["secret_key"]}],
            "actions": client_actions(entry["bucket"], entry.get("access", "readwrite"),
                                      bool(entry.get("iceberg"))),
        })
    config = {"identities": identities}
    block = kms_block()
    if block:
        config["kms"] = block
    return json.dumps(config, indent=1) + "\n"


FILER_TOML = f"""# Generated by ns8-seaweedfs: changes are overwritten
[leveldb2]
enabled = true
dir = "{DATA_DIR}/filerldb2"
"""


def weed_args():
    """Arguments of "weed server": no secret ever goes here"""
    size = setting("SEAWEEDFS_VOLUME_SIZE_LIMIT_MB")
    free = setting("SEAWEEDFS_MIN_FREE_SPACE_PERCENT")
    args = [
        # filer.toml of the module first: the one of the image points to /data
        "-logtostderr=true", f"-config_dir={S3_CONFIG_DIR}", "server",
        "-ip=127.0.0.1", "-ip.bind=127.0.0.1",
        f"-dir={DATA_DIR}",
        "-volume.max=0",
        f"-volume.minFreeSpace={int(free) if free.isdigit() else 5}",
        f"-master.volumeSizeLimitMB={int(size) if size.isdigit() else 1024}",
        # One volume server: no replica can be placed
        "-master.defaultReplication=000",
        "-master.telemetry=false",
        "-filer=true",
        "-s3=true",
        f"-s3.port={INNER['s3']}",
        "-s3.ip.bind=0.0.0.0",
        f"-s3.config={S3_CONFIG_DIR}/s3.json",
        f"-s3.port.iceberg={INNER['iceberg'] if iceberg_enabled() else 0}",
        "-s3.port.lance=0",
        # Identities come from the module client list only
        "-s3.iam=false",
        "-s3.autoCreateBucket=false",
    ]
    return " ".join(args)


def admin_args():
    args = [
        "-logtostderr=true", "admin",
        f"-port={INNER['admin']}",
        # No local password: loopback only, reachable through oauth2-proxy
        "-ip=127.0.0.1",
        "-port.legacy=0",
        f"-master=127.0.0.1:{INNER['master']}",
        f"-dataDir={ADMIN_DATA_DIR}",
        f"-iceberg.port={INNER['iceberg'] if iceberg_enabled() else 0}",
        "-lance.port=0",
    ]
    return " ".join(args)


def pod_publish():
    p = ports()
    addrs = list(dict.fromkeys(["127.0.0.1"] + ([vpn_ip()] if vpn_ip() else [])))
    items = []
    for addr in addrs:
        if p["s3"]:
            items.append(f"--publish={addr}:{p['s3']}:{INNER['s3']}")
        if p["iceberg"]:
            items.append(f"--publish={addr}:{p['iceberg']}:{INNER['iceberg']}")
    if p["ui"]:
        items.append(f"--publish=127.0.0.1:{p['ui']}:{INNER['oauth2']}")
    return " ".join(items)


def oauth2_env(values=None):
    values = values or ensure_secrets()
    host = env("SEAWEEDFS_UI_HOST")
    result = {
        "OAUTH2_PROXY_HTTP_ADDRESS": f"0.0.0.0:{INNER['oauth2']}",
        "OAUTH2_PROXY_UPSTREAMS": f"http://127.0.0.1:{INNER['admin']}/",
        "OAUTH2_PROXY_PROVIDER": "oidc",
        "OAUTH2_PROXY_PROVIDER_DISPLAY_NAME": "Single sign-on",
        "OAUTH2_PROXY_OIDC_ISSUER_URL": env("SEAWEEDFS_OIDC_ISSUER"),
        "OAUTH2_PROXY_CLIENT_ID": env("SEAWEEDFS_OIDC_CLIENT_ID"),
        "OAUTH2_PROXY_CLIENT_SECRET": values.get("OIDC_CLIENT_SECRET", ""),
        "OAUTH2_PROXY_COOKIE_SECRET": values["OAUTH2_PROXY_COOKIE_SECRET"],
        "OAUTH2_PROXY_COOKIE_NAME": f"_ns8_{env('MODULE_ID')}",
        "OAUTH2_PROXY_COOKIE_SECURE": "true",
        "OAUTH2_PROXY_REDIRECT_URL": f"https://{host}/oauth2/callback",
        "OAUTH2_PROXY_SCOPE": "openid email profile",
        "OAUTH2_PROXY_EMAIL_DOMAINS": "*",
        # Directory accounts often have no verified e-mail: identify users
        # by their login name
        "OAUTH2_PROXY_OIDC_EMAIL_CLAIM": "preferred_username",
        "OAUTH2_PROXY_INSECURE_OIDC_ALLOW_UNVERIFIED_EMAIL": "true",
        "OAUTH2_PROXY_CODE_CHALLENGE_METHOD": "S256",
        "OAUTH2_PROXY_REVERSE_PROXY": "true",
        "OAUTH2_PROXY_SKIP_PROVIDER_BUTTON": "true",
        "OAUTH2_PROXY_SILENCE_PING_LOGGING": "true",
    }
    groups = allowed_groups()
    if groups:
        result["OAUTH2_PROXY_ALLOWED_GROUPS"] = ",".join(groups)
    return result


def render():
    """Write the runtime files. Returns the set of the changed ones among
    "pod", "server", "admin", "oauth2", "s3". Every file is regenerated
    from the environment, secrets.env and clients.json, so none of them is
    backed up."""
    values = ensure_secrets()
    changed = set()
    s3dir = state_path("s3")
    os.makedirs(s3dir, mode=0o700, exist_ok=True)
    os.chmod(s3dir, 0o700)
    s3_json = os.path.join(s3dir, "s3.json")
    had_kms = _file_has_kms(s3_json)
    text = s3_config_text(values)
    if write_if_changed(s3_json, text):
        changed.add("s3")
        if had_kms and '"kms"' not in text:
            # A SIGHUP reload replaces KMS providers but never removes one
            changed.add("kms_removed")
    if write_if_changed(os.path.join(s3dir, "filer.toml"), FILER_TOML, 0o644):
        changed.add("server")
    if write_if_changed(state_path("network.env"), envfile_text({"POD_PUBLISH": pod_publish()}), 0o644):
        changed.add("pod")
    if write_if_changed(state_path("server.env"), envfile_text({"WEED_ARGS": weed_args()}), 0o644):
        changed.add("server")
    if write_if_changed(state_path("admin.env"), envfile_text({"ADMIN_ARGS": admin_args()}), 0o644):
        changed.add("admin")
    if write_if_changed(state_path("oauth2-proxy.env"), envfile_text(oauth2_env(values))):
        changed.add("oauth2")
    return changed


def _file_has_kms(path):
    try:
        with open(path) as fp:
            return "kms" in json.load(fp)
    except (FileNotFoundError, ValueError):
        return False


# ---------------------------------------------------------------------------
# Processes
# ---------------------------------------------------------------------------

def unit_active(unit):
    return subprocess.run(["systemctl", "--user", "-q", "is-active", unit]).returncode == 0


def reload_s3():
    """Ask the S3 gateway to read s3.json again (SIGHUP): identities that
    left the file are dropped, new ones are added, no restart"""
    if not unit_active(SERVER_UNIT):
        return False
    proc = subprocess.run(["podman", "kill", "--signal=HUP", SERVER_CONTAINER],
                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        warning(f"Cannot signal {SERVER_CONTAINER}: {proc.stderr.strip()}")
        return False
    return True


def apply_changes(changed):
    """Apply what render() changed to a running server: a restart when the
    server arguments changed or the KMS block was removed, otherwise a
    SIGHUP reload for identities and KMS token changes"""
    if not unit_active(SERVER_UNIT):
        return
    if "server" in changed or "kms_removed" in changed:
        subprocess.run(["systemctl", "--user", "restart", SERVER_UNIT], check=False)
    elif "s3" in changed:
        reload_s3()


def weed_shell(commands, timeout=600):
    """Run "weed shell" commands in the server container. Returns
    (returncode, stdout, stderr). The commands carry no secrets."""
    script = "\n".join(commands) + "\n"
    try:
        proc = subprocess.run(
            ["podman", "exec", "-i", SERVER_CONTAINER, "weed", "shell",
             f"-master=127.0.0.1:{INNER['master']}"],
            input=script, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    return proc.returncode, proc.stdout, proc.stderr


def container_exec(*args, timeout=60):
    try:
        proc = subprocess.run(["podman", "exec", SERVER_CONTAINER, *args],
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    return proc.returncode, proc.stdout, proc.stderr


def internal_json(port, path, timeout=10):
    """GET a JSON document from an internal HTTP port of the pod"""
    rc, out, _ = container_exec("curl", "-sf", "--max-time", str(timeout),
                                f"http://127.0.0.1:{port}{path}", timeout=timeout + 5)
    if rc != 0:
        return None
    try:
        return json.loads(out)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Minimal S3 client (AWS Signature Version 4, path-style, stdlib only)
# ---------------------------------------------------------------------------

def _sign(key, msg):
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def s3_request(base_url, access_key, secret_key, method="GET", path="/", query=None,
               body=b"", region=REGION, timeout=15, extra_headers=None):
    """Signed S3 request. Returns (status, body bytes); status 0 when the
    endpoint does not answer"""
    url = urllib.parse.urlsplit(base_url)
    host = url.netloc
    now = datetime.datetime.now(datetime.timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date = amz_date[:8]
    payload_hash = hashlib.sha256(body).hexdigest()
    canonical_uri = urllib.parse.quote(path, safe="/-_.~")
    query = query or {}
    canonical_query = "&".join(
        f"{urllib.parse.quote(k, safe='-_.~')}={urllib.parse.quote(str(v), safe='-_.~')}"
        for k, v in sorted(query.items()))
    headers = {"host": host, "x-amz-content-sha256": payload_hash, "x-amz-date": amz_date}
    headers.update({k.lower(): v for k, v in (extra_headers or {}).items()})
    signed = ";".join(sorted(headers))
    canonical_headers = "".join(f"{k}:{headers[k]}\n" for k in sorted(headers))
    canonical_request = "\n".join([method, canonical_uri, canonical_query, canonical_headers,
                                   signed, payload_hash])
    scope = f"{date}/{region}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope,
                         hashlib.sha256(canonical_request.encode()).hexdigest()])
    key = _sign(_sign(_sign(_sign(("AWS4" + secret_key).encode(), date), region), "s3"), "aws4_request")
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    headers["authorization"] = (f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
                                f"SignedHeaders={signed}, Signature={signature}")
    target = canonical_uri + (f"?{canonical_query}" if canonical_query else "")
    conn = http.client.HTTPConnection(url.hostname, url.port or 80, timeout=timeout)
    try:
        conn.request(method, target, body=body or None, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read()
    except (OSError, http.client.HTTPException):
        return 0, b""
    finally:
        conn.close()


def admin_request(method="GET", path="/", **kwargs):
    values = read_secrets()
    return s3_request(local_endpoint(), values.get("S3_ADMIN_ACCESS_KEY", ""),
                      values.get("S3_ADMIN_SECRET_KEY", ""), method=method, path=path, **kwargs)


def cluster_ready():
    """True when the master is the raft leader and the volume server has
    registered with it: before that, object reads and writes hang while
    ListBuckets (filer only) already answers"""
    rc, _, _ = container_exec("curl", "-sf", "-o", "/dev/null", "--max-time", "5",
                              f"http://127.0.0.1:{INNER['master']}/readyz", timeout=10)
    if rc != 0:
        return False
    data = internal_json(INNER["master"], "/dir/status", timeout=5)
    if not data:
        return False
    nodes = [n for dc in (data.get("Topology") or {}).get("DataCenters") or []
             for rack in dc.get("Racks") or [] for n in rack.get("DataNodes") or []]
    return len(nodes) > 0


def wait_s3_ready(timeout=180):
    """True when the master has a leader with the volume server registered
    and the S3 gateway answers an authenticated ListBuckets"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cluster_ready():
            status, _ = admin_request("GET", "/", timeout=5)
            if status == 200:
                return True
        time.sleep(2)
    return False


def wait_key_active(access_key, secret_key, bucket, timeout=30):
    """True when the S3 gateway accepts a new key (after the SIGHUP reload)"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        status, _ = s3_request(local_endpoint(), access_key, secret_key, "GET", f"/{bucket}",
                               query={"list-type": "2", "max-keys": "1"}, timeout=5)
        if status == 200:
            return True
        time.sleep(1)
    return False


# ---------------------------------------------------------------------------
# Buckets
# ---------------------------------------------------------------------------

def list_buckets():
    """[{name, size, logical_size, objects, quota}] from "s3.bucket.list".
    Raises RuntimeError when the server does not answer."""
    rc, out, err = weed_shell(["s3.bucket.list"], timeout=120)
    if rc != 0:
        raise RuntimeError(err.strip().splitlines()[-1] if err.strip() else f"exit code {rc}")
    result = []
    for line in out.splitlines():
        fields = line.strip().split("\t")
        if not fields or not fields[0] or ":" in fields[0] or fields[0].startswith(">"):
            continue
        name = fields[0].strip()
        if not BUCKET_RE.match(name) and not re.match(r"^[a-z0-9][a-z0-9.\-_]*$", name):
            continue
        item = {"name": name, "size": 0, "logical_size": 0, "objects": 0, "quota": 0}
        for field in fields[1:]:
            key, _, value = field.partition(":")
            try:
                number = int(float(value.rstrip("%")))
            except ValueError:
                continue
            if key == "size":
                item["size"] = number
            elif key == "logical":
                item["logical_size"] = number
            elif key == "chunk":
                item["objects"] = number
            elif key == "quota":
                item["quota"] = number
        result.append(item)
    return sorted(result, key=lambda b: b["name"])


def ensure_bucket(name):
    """Create the bucket if missing (owned by the module admin). The data
    of a bucket is never deleted by the module."""
    if any(b["name"] == name for b in list_buckets()):
        return False
    rc, _, err = weed_shell([f"s3.bucket.create -name {name}"], timeout=120)
    if rc != 0 and "exist" not in err.lower():
        raise RuntimeError(err.strip().splitlines()[-1] if err.strip() else f"exit code {rc}")
    return True


def storage_status():
    """Disk and volume figures of the volume server, None if unavailable"""
    data = internal_json(INNER["volume"], "/status")
    if not data:
        return None
    disks = data.get("DiskStatuses") or []
    volumes = data.get("Volumes") or []
    total = sum(int(d.get("all", 0)) for d in disks)
    used = sum(int(d.get("used", 0)) for d in disks)
    free = sum(int(d.get("free", 0)) for d in disks)
    return {
        "disk_total_bytes": total,
        "disk_used_bytes": used,
        "disk_free_bytes": free,
        "volumes": len(volumes),
        "readonly_volumes": sum(1 for v in volumes if v.get("ReadOnly")),
        "volumes_size_bytes": sum(int(v.get("Size", 0)) for v in volumes),
        "files": sum(int(v.get("FileCount", 0)) - int(v.get("DeleteCount", 0)) for v in volumes),
    }


# ---------------------------------------------------------------------------
# Backup helpers: volumes become read-only and vacuum stops while Restic
# reads the volume files, so no .dat/.idx pair changes under its feet
# ---------------------------------------------------------------------------

BACKUP_MARKER = ".backup-freeze"


def freeze_volumes():
    write_private(state_path(BACKUP_MARKER), f"{int(time.time())}\n", 0o644)
    rc, out, err = weed_shell(["lock", "volume.vacuum.disable",
                               "volume.mark -collection * -readonly", "unlock"])
    if rc != 0 and "no volumes match" not in err:
        raise RuntimeError(err.strip() or out.strip() or f"exit code {rc}")


def thaw_volumes():
    """Undo freeze_volumes(). Safe to call more than once."""
    rc, out, err = weed_shell(["lock", "volume.mark -collection * -writable",
                               "volume.vacuum.enable", "unlock"])
    if rc != 0 and "no volumes match" not in err:
        raise RuntimeError(err.strip() or out.strip() or f"exit code {rc}")
    try:
        os.unlink(state_path(BACKUP_MARKER))
    except FileNotFoundError:
        pass


def frozen():
    return os.path.exists(state_path(BACKUP_MARKER))


# ---------------------------------------------------------------------------
# Service record
# ---------------------------------------------------------------------------

def record_key(module_id=None):
    return f"module/{module_id or env('MODULE_ID')}/srv/tcp/{SERVICE}"


def service_record():
    p = ports()
    host = local_host()
    record = {
        "host": host,
        "port": str(p["s3"]),
        "endpoint": f"http://{host}:{p['s3']}",
        "region": REGION,
        "path_style": "1",
        "tls": "0",
        "module_id": env("MODULE_ID"),
        "node_id": str(env("NODE_ID")),
        "version": seaweedfs_version(),
    }
    if iceberg_enabled():
        record["iceberg_port"] = str(p["iceberg"])
        record["iceberg_endpoint"] = f"http://{host}:{p['iceberg']}"
    if public_endpoint():
        record["public_endpoint"] = public_endpoint()
    return record


def publish_record(rdb=None, fire_event=True):
    """Publish (or remove, when not configured) the s3 service record.
    Fires service-s3-changed when it changed. Returns True on change."""
    rdb = rdb or _agent().redis_connect(privileged=True)
    key = record_key()
    current = rdb.hgetall(key)
    record = service_record() if configured() else {}
    if current == record:
        return False
    trx = rdb.pipeline()
    trx.delete(key)
    if record:
        trx.hset(key, mapping=record)
    trx.execute()
    if fire_event:
        rdb.publish(f"{env('AGENT_ID')}/event/{EVENT_CHANGED}", json.dumps({
            "key": key,
            "module_id": env("MODULE_ID"),
            "module_uuid": env("MODULE_UUID"),
            **record,
        }))
    return True


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------

def validation_error(field, value, error, exit_code=3):
    _agent().set_status("validation-failed")
    json.dump([{"field": field, "parameter": field, "value": value, "error": error}], fp=sys.stdout)
    sys.exit(exit_code)


def caller_module():
    """Module ID of the caller, "" for administrators"""
    user = env("AGENT_TASK_USER")
    return user.removeprefix("module/") if user.startswith("module/") else ""


def resolve_client_id(data):
    caller = caller_module()
    requested = (data.get("client_id") or "").strip()
    if caller:
        if requested and requested != caller:
            validation_error("client_id", requested, "client_id_mismatch")
        return caller
    if not requested:
        validation_error("client_id", "", "required")
    if not CLIENT_ID_RE.match(requested):
        validation_error("client_id", requested, "invalid")
    return requested


def default_bucket(client_id):
    name = re.sub(r"[^a-z0-9-]", "-", client_id.lower()).strip("-")
    if len(name) < 3:
        name = (name + "-bucket").strip("-")
    return name[:63].strip("-")


def revoke(client_id):
    """Remove the identity of a client and reload the gateway. Returns
    True when the client existed."""
    with Lock():
        clients = load_clients()
        existed = clients.pop(client_id, None) is not None
        if existed:
            save_clients(clients)
    if existed and configured():
        render()
        reload_s3()
    return existed


# ---------------------------------------------------------------------------
# configure-module settings: input attribute -> (environment variable, kind)
# ---------------------------------------------------------------------------

SETTINGS = {
    "s3_host": ("SEAWEEDFS_S3_HOST", "str", ""),
    "s3_lets_encrypt": ("SEAWEEDFS_S3_LETS_ENCRYPT", "bool", False),
    "s3_http2https": ("SEAWEEDFS_S3_HTTP2HTTPS", "bool", True),
    "iceberg": ("SEAWEEDFS_ICEBERG", "bool", False),
    "volume_size_limit_mb": ("SEAWEEDFS_VOLUME_SIZE_LIMIT_MB", "int", 1024),
    "min_free_space_percent": ("SEAWEEDFS_MIN_FREE_SPACE_PERCENT", "int", 5),
    "admin_ui": ("SEAWEEDFS_ADMIN_UI", "bool", False),
    "ui_host": ("SEAWEEDFS_UI_HOST", "str", ""),
    "ui_lets_encrypt": ("SEAWEEDFS_UI_LETS_ENCRYPT", "bool", False),
    "oidc_provider": ("SEAWEEDFS_OIDC_PROVIDER", "str", ""),
    "oidc_domain": ("SEAWEEDFS_OIDC_DOMAIN", "str", ""),
    "oidc_issuer": ("SEAWEEDFS_OIDC_MANUAL_ISSUER", "str", ""),
    "oidc_client_id": ("SEAWEEDFS_OIDC_MANUAL_CLIENT_ID", "str", ""),
    "oidc_allowed_groups": ("SEAWEEDFS_OIDC_ALLOWED_GROUPS", "list", []),
    "kms_enabled": ("SEAWEEDFS_KMS_ENABLED", "bool", False),
    "kms_openbao": ("SEAWEEDFS_KMS_OPENBAO", "str", ""),
    "kms_default_encryption": ("SEAWEEDFS_KMS_DEFAULT_ENCRYPTION", "bool", False),
}


def _from_env(name, kind, default):
    if name not in os.environ:
        return default
    raw = os.environ[name]
    if kind == "bool":
        return raw.lower() in ("1", "true", "yes")
    if kind == "int":
        return int(raw) if raw.isdigit() else default
    if kind == "list":
        return [v for v in raw.split(",") if v]
    return raw


def _to_env(kind, value):
    if kind == "bool":
        return "1" if value else "0"
    if kind == "list":
        return ",".join(value)
    return str(value)


def current_settings():
    return {key: _from_env(name, kind, default) for key, (name, kind, default) in SETTINGS.items()}


def merged_settings(data):
    """Settings after applying the configure-module input: missing
    attributes keep their current value"""
    result = current_settings()
    for key in SETTINGS:
        if key in data:
            value = data[key]
            result[key] = value.strip() if isinstance(value, str) else value
    result["s3_host"] = result["s3_host"].lower()
    result["ui_host"] = result["ui_host"].lower()
    return result


def settings_env(settings):
    return {SETTINGS[key][0]: _to_env(SETTINGS[key][1], value) for key, value in settings.items()
            if key in SETTINGS}


def oidc_providers(rdb=None):
    """[{module_id, host, ui_name}] of the ns8-idp instances (service oidc)"""
    rdb = rdb or _agent().redis_connect(use_replica=True)
    result = []
    for rec in _agent().list_service_providers(rdb, "oidc", "http"):
        if rec.get("module_id"):
            result.append({"module_id": rec["module_id"], "host": rec.get("host", ""),
                           "ui_name": rec.get("ui_name") or ""})
    return sorted(result, key=lambda r: r["module_id"])


def user_domains():
    try:
        from agent.ldapproxy import Ldapproxy
        return sorted(Ldapproxy().get_domains_list())
    except Exception as ex:
        warning(f"Cannot list the user domains: {ex}")
        return []


def callback_url(host):
    return f"https://{host}/oauth2/callback"


def register_idp_client(provider, domain, host):
    """Register the oauth2-proxy client in the ns8-idp realm of a user
    domain. Returns {client_id, client_secret, realm, issuer}. The output
    holds a secret: it is never logged."""
    import agent
    import agent.tasks
    if not agent.bind_user_domains([domain]):
        raise RuntimeError(f"cannot bind the user domain {domain}")
    ret = agent.tasks.run(agent_id=f"module/{provider}", action="register-client", data={
        "domain": domain,
        "redirect_uris": [callback_url(host)],
        "post_logout_redirect_uris": [f"https://{host}/"],
    }, extra={"isNotificationHidden": True})
    if ret["exit_code"] != 0:
        raise RuntimeError(f"register-client on {provider} failed (exit code {ret['exit_code']})")
    return ret["output"]


# ---------------------------------------------------------------------------
# Server-side encryption with an OpenBao transit key (optional, off by
# default). Verified against SeaweedFS 4.56:
# - the S3 gateway reads the "kms" block of the -s3.config file
#   (weed/s3api/auth_credentials.go, loadS3ApiConfigurationFromFile) at
#   start and on every SIGHUP; a reload replaces a provider with the same
#   name (weed/kms/config.go, AddKMSProvider) but never removes one;
# - the "openbao" provider (weed/kms/openbao/openbao_kms.go) calls
#   <transit_path>/encrypt/<key> to wrap a locally generated data key,
#   <transit_path>/decrypt/<key> to unwrap it, <transit_path>/keys/<key>
#   to validate a key and keys/health-check-dummy-key as health check. It
#   never renews a static token: maintain() of openbao_client does;
# - SSE-KMS uses the default provider (kms.GetGlobalKMS); a bucket default
#   encryption without KMSMasterKeyID resolves to "alias/aws/s3", so the
#   module always sets the key ID (weed/s3api/s3api_object_handlers_put.go).
# ---------------------------------------------------------------------------

KMS_STATE_FILE = "kms.json"      # no secrets, backed up: key, OpenBao module, buckets
KMS_PROVIDER = "ns8-openbao"
# Seconds per OpenBao request. SeaweedFS checks the provider at start and
# on every reload (10 s and 30 s bounds): a short timeout keeps a reload
# with an unreachable OpenBao under half a minute
KMS_REQUEST_TIMEOUT = 5
KMS_CACHE_TTL = "1h"
ENCRYPTION_MODES = ("default", "kms", "none")


def kms_enabled():
    return env_bool("SEAWEEDFS_KMS_ENABLED") and bool(env("SEAWEEDFS_KMS_OPENBAO"))


def kms_default_encryption():
    return env_bool("SEAWEEDFS_KMS_DEFAULT_ENCRYPTION")


def _client():
    import openbao_client
    return openbao_client


def load_kms_state():
    try:
        with open(state_path(KMS_STATE_FILE)) as fp:
            data = json.load(fp)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def save_kms_state(data):
    write_private(state_path(KMS_STATE_FILE), json.dumps(data, indent=1, sort_keys=True) + "\n")


def kms_key_requested(kstate=None):
    """Transit key to ask for: the key recorded in the module state (the key
    of the original installation after a restore or a clone, whose objects
    name it), else the module ID"""
    kstate = load_kms_state() if kstate is None else kstate
    return kstate.get("key") or env("MODULE_ID")


def kms_transit():
    """{transit_mount, transit_key, address} when a transit token is stored
    for the configured OpenBao instance, else None"""
    if not kms_enabled():
        return None
    client = _client()
    transit = client.transit_active(state_dir())
    if not transit:
        return None
    cstate = client.load_state(state_dir())
    if cstate.get("openbao_module_id") != env("SEAWEEDFS_KMS_OPENBAO"):
        return None
    return dict(transit, address=cstate["address"])


def kms_block():
    """The "kms" block of s3.json (holds the transit token), or None"""
    transit = kms_transit()
    if not transit:
        return None
    token = _client().read_transit_token(state_dir())
    if not token:
        return None
    return {
        "default_provider": KMS_PROVIDER,
        "providers": {
            KMS_PROVIDER: {
                "type": "openbao",
                "address": transit["address"],
                "token": token,
                "transit_path": transit["transit_mount"],
                "request_timeout": KMS_REQUEST_TIMEOUT,
                "cache_enabled": True,
                "cache_ttl": KMS_CACHE_TTL,
            }
        },
    }


def kms_key():
    transit = kms_transit()
    return transit["transit_key"] if transit else ""


def openbao_servers(rdb=None):
    """OpenBao instances of the cluster: [{module_id, ui_name, node,
    published}]. "published": the instance publishes the openbao service
    record (cluster network API); the others answer through their public
    host name."""
    result = {}
    try:
        rdb = rdb or _agent().redis_connect(use_replica=True)
        for rec in _agent().list_service_providers(rdb, "openbao", "http"):
            if rec.get("module_id"):
                result[rec["module_id"]] = {"module_id": rec["module_id"], "ui_name": rec.get("ui_name") or "",
                                            "node": str(rec.get("node", "")), "published": True}
        for module_id, node_id in sorted((rdb.hgetall("cluster/module_node") or {}).items()):
            if module_id in result:
                continue
            image_url = rdb.hget(f"module/{module_id}/environment", "IMAGE_URL") or ""
            name = image_url.rsplit("/", 1)[-1].split(":", 1)[0].split("@", 1)[0]
            if name == "openbao":
                result[module_id] = {"module_id": module_id, "ui_name": rdb.get(f"module/{module_id}/ui_name") or "",
                                     "node": str(node_id), "published": False}
    except Exception as ex:
        warning(f"Cannot list the OpenBao instances: {ex}")
    return sorted(result.values(), key=lambda r: r["module_id"])


# -- bucket default encryption ------------------------------------------------

S3_NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"


def get_bucket_encryption(bucket):
    """(algorithm, key id) of the bucket default encryption, ("", "") when
    none; raises RuntimeError when the gateway does not answer"""
    status, body = admin_request("GET", f"/{bucket}", query={"encryption": ""}, timeout=10)
    if status == 404:
        return "", ""
    if status != 200:
        raise RuntimeError(f"GetBucketEncryption {bucket}: HTTP {status}")
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return "", ""
    algo, key = "", ""
    for elem in root.iter():
        tag = elem.tag.replace(S3_NS, "")
        if tag == "SSEAlgorithm":
            algo = (elem.text or "").strip()
        elif tag == "KMSMasterKeyID":
            key = (elem.text or "").strip()
    return algo, key


def put_bucket_kms_encryption(bucket, key):
    body = ("<ServerSideEncryptionConfiguration xmlns=\"http://s3.amazonaws.com/doc/2006-03-01/\"><Rule>"
            "<ApplyServerSideEncryptionByDefault><SSEAlgorithm>aws:kms</SSEAlgorithm>"
            f"<KMSMasterKeyID>{key}</KMSMasterKeyID></ApplyServerSideEncryptionByDefault>"
            "<BucketKeyEnabled>false</BucketKeyEnabled></Rule></ServerSideEncryptionConfiguration>").encode()
    import base64
    md5 = base64.b64encode(hashlib.md5(body).digest()).decode()
    status, _ = admin_request("PUT", f"/{bucket}", query={"encryption": ""}, body=body, timeout=10,
                              extra_headers={"content-md5": md5, "content-type": "application/xml"})
    if status not in (200, 204):
        raise RuntimeError(f"PutBucketEncryption {bucket}: HTTP {status}")


def delete_bucket_encryption(bucket):
    status, _ = admin_request("DELETE", f"/{bucket}", query={"encryption": ""}, timeout=10)
    if status not in (200, 204, 404):
        raise RuntimeError(f"DeleteBucketEncryption {bucket}: HTTP {status}")


def managed_buckets(clients=None, kstate=None):
    """Buckets whose default encryption the module manages: the buckets of
    the clients and those with an explicit choice"""
    clients = load_clients() if clients is None else clients
    kstate = load_kms_state() if kstate is None else kstate
    names = {e.get("bucket") for e in clients.values() if e.get("bucket")}
    names |= set((kstate.get("bucket_modes") or {}).keys())
    return sorted(n for n in names if n)


def wanted_encryption(bucket, kstate=None):
    """Returns "kms" or "none": the explicit choice for the bucket (grant-client
    "encryption"), else the kms_default_encryption setting"""
    kstate = load_kms_state() if kstate is None else kstate
    mode = (kstate.get("bucket_modes") or {}).get(bucket, "default")
    if mode == "default":
        return "kms" if kms_enabled() and kms_default_encryption() else "none"
    return mode if kms_enabled() else "none"


def sync_bucket_encryption(only=None):
    """Make the default encryption of the managed buckets match the
    settings. Sets SSE-KMS with the module transit key only while the key
    is usable; removes only a configuration the module set (aws:kms with
    one of its keys), never one set by somebody else. Returns a list of
    errors (bucket names), empty on success."""
    errors = []
    if not configured() or not unit_active(SERVER_UNIT):
        return errors
    with Lock("kms"):
        kstate = load_kms_state()
        key = kms_key()
        own_keys = set(kstate.get("keys_used") or []) | ({key} if key else set())
        applied = dict(kstate.get("buckets") or {})
        existing = None
        for bucket in (only or managed_buckets(kstate=kstate)):
            want = wanted_encryption(bucket, kstate)
            try:
                if existing is None:
                    existing = {b["name"] for b in list_buckets()}
                if bucket not in existing:
                    applied.pop(bucket, None)
                    continue
                algo, current = get_bucket_encryption(bucket)
                if want == "kms":
                    if not key:
                        # Not usable yet (pending approval): writes keep working
                        # unencrypted until the key is provisioned
                        continue
                    if algo != "aws:kms" or current != key:
                        if algo and not (algo == "aws:kms" and current in own_keys):
                            warning(f"Bucket {bucket} has a default encryption set outside the module: kept")
                            continue
                        put_bucket_kms_encryption(bucket, key)
                        log(f"Bucket {bucket}: SSE-KMS default encryption with key {key}")
                    applied[bucket] = {"algorithm": "aws:kms", "key": key}
                else:
                    if algo == "aws:kms" and current in own_keys:
                        delete_bucket_encryption(bucket)
                        log(f"Bucket {bucket}: default encryption removed")
                    applied.pop(bucket, None)
            except Exception as ex:
                warning(f"Cannot apply the default encryption of bucket {bucket}: {ex}")
                errors.append(bucket)
        kstate = load_kms_state()
        kstate["buckets"] = applied
        if key:
            kstate["keys_used"] = sorted(own_keys)
        save_kms_state(kstate)
    return errors


def set_bucket_mode(bucket, mode):
    """Record the explicit encryption choice of a bucket ("default" clears it)"""
    with Lock("kms"):
        kstate = load_kms_state()
        modes = dict(kstate.get("bucket_modes") or {})
        if mode == "default":
            modes.pop(bucket, None)
        else:
            modes[bucket] = mode
        kstate["bucket_modes"] = modes
        save_kms_state(kstate)


def bucket_encryption(bucket, kstate=None):
    """Returns "kms" when the module applied SSE-KMS to the bucket, else "none"."""
    kstate = load_kms_state() if kstate is None else kstate
    return "kms" if bucket in (kstate.get("buckets") or {}) else "none"


# -- access request and token maintenance ------------------------------------

def kms_request_access():
    """request-client-access (transit engine) on the configured OpenBao
    instance. Returns the status dict; raises openbao_client.ClientError"""
    return _client().request_access(env("SEAWEEDFS_KMS_OPENBAO"), transit_engine=True,
                                    transit_key=kms_key_requested())


def kms_step(request=False):
    """Provision, renew or drop the transit token, render s3.json, reload
    or restart the server when the token or the KMS block changed, and
    apply the bucket default encryption. Never raises on OpenBao errors.
    Returns the KMS status recorded in kms.json."""
    client = _client()
    provider = env("SEAWEEDFS_KMS_OPENBAO")
    wanted = kms_enabled()
    error = ""
    if not wanted and not load_kms_state().get("buckets") and not client.load_state(state_dir()):
        return "disabled"   # off and nothing to undo: no OpenBao call, no change
    with Lock("kms-client"):
        if wanted and request:
            try:
                kms_request_access()
            except client.ClientError as ex:
                error = ex.code
                warning(f"OpenBao access request not recorded: {ex.code}")
        result = client.maintain(provider, state_dir=state_dir(), wanted=wanted, transit_engine=True)
    if result == "pending" and not error and not request:
        # provision-client recorded the request; ask for the transit key
        # explicitly, so a restored module asks for its original key
        try:
            kms_request_access()
        except client.ClientError as ex:
            error = ex.code
    changed = render() if configured() else set()
    apply_changes(changed)
    transit = kms_transit()
    if not wanted:
        status = "disabled"
    elif transit:
        status = "active"
    elif result == "retry":
        status = "unavailable"
    elif result == "dropped":
        status = "revoked"
    elif client.active(state_dir()):
        status = "transit_pending"   # approved without the transit key
    else:
        status = "pending"
    with Lock("kms"):
        kstate = load_kms_state()
        kstate.update({
            "status": status,
            "last_result": result,
            "error": error,
            "checked_at": int(time.time()),
            "openbao_module_id": provider if wanted else kstate.get("openbao_module_id", ""),
        })
        if transit:
            kstate.update({"key": transit["transit_key"], "transit_mount": transit["transit_mount"],
                           "openbao_module_id": provider})
        elif wanted and not kstate.get("key"):
            kstate["key"] = kms_key_requested(kstate)
        save_kms_state(kstate)
    if configured():
        sync_bucket_encryption()
    log(f"KMS: {status} ({result}{', ' + error if error else ''})")
    return status


def kms_live_status(timeout=4):
    """Returns "disabled", "pending", "transit_pending", "revoked", "active" (the
    transit key answers) or "unavailable" (OpenBao sealed or unreachable,
    or the token was refused). Reads the key metadata with the transit
    token; never returns or logs the token."""
    kstate = load_kms_state()
    if not kms_enabled():
        return "disabled"
    transit = kms_transit()
    if not transit:
        return kstate.get("status") if kstate.get("status") in ("pending", "transit_pending", "revoked") \
            else "pending"
    token = _client().read_transit_token(state_dir())
    url = f"{transit['address'].rstrip('/')}/v1/{transit['transit_mount']}/keys/{transit['transit_key']}"
    req = urllib.request.Request(url, headers={"X-Vault-Token": token})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return "active" if resp.status == 200 else "unavailable"
    except (urllib.error.URLError, OSError, ValueError):
        return "unavailable"


def kms_public_state():
    """KMS settings and state without secrets, for reader actions"""
    kstate = load_kms_state()
    return {
        "kms_enabled": kms_enabled(),
        "kms_openbao": env("SEAWEEDFS_KMS_OPENBAO"),
        "kms_default_encryption": kms_default_encryption(),
        "kms_status": kstate.get("status", "disabled") if kms_enabled() else "disabled",
        "kms_error": kstate.get("error", "") if kms_enabled() else "",
        "kms_key": kstate.get("key", ""),
        "kms_key_requested": kms_key_requested(kstate) if kms_enabled() else "",
        "kms_transit_mount": kstate.get("transit_mount", ""),
        "kms_checked_at": int(kstate.get("checked_at") or 0),
        "kms_buckets": sorted((kstate.get("buckets") or {}).keys()),
    }
