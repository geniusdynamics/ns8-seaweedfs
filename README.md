# ns8-seaweedfs

[SeaweedFS](https://github.com/seaweedfs/seaweedfs) S3 object storage for
other NethServer 8 modules and for external tools.

- One `weed server` process (master, volume server, filer and S3 gateway)
  on one node, data in the `seaweedfs-data` volume.
- The S3 port is reachable from the cluster VPN only. A public HTTPS
  endpoint through Traefik is optional.
- Consumer modules get their own S3 key pair, limited to one bucket, from a
  guarded action (`grant-client`, role `s3client`). Secret keys never go
  through the cluster Redis keys or a reader action.
- Optional Iceberg REST catalog (table buckets) and optional SeaweedFS admin
  dashboard behind a single sign-on login (oauth2-proxy with ns8-idp or any
  OIDC provider).
- Optional server-side encryption (SSE-KMS) with a transit key of an
  ns8-openbao instance. Off by default.

## Where it sits

SeaweedFS is the long-term store of the KumoMTA event pipeline. It never
talks to KumoMTA:

```
ns8-kumomta --JetStream--> ns8-nats --bridge--> ns8-kafka --archiver--> ns8-seaweedfs (S3)
            \--------------- SCRAM (direct mode) ---------/   (Redpanda Connect, batched JSONL.zst)
```

- The **archiver** (Redpanda Connect in ns8-kafka) calls `grant-client` on
  this module with `{"bucket": "kumomta-logs", "access": "readwrite"}` and
  writes batches of about 50k records or 5 minutes to
  `<topic>/year=YYYY/month=MM/day=DD/hour=HH/<uuid>.jsonl.zst`, path-style.
- **Querying**: DuckDB, ClickHouse or Spark read the hive-partitioned JSONL
  files straight from S3 with a read-only key (see the examples below).
- **Iceberg**: tools that speak the Iceberg REST catalog (Spark, Trino,
  PyIceberg, DuckDB) can keep tables in table buckets of the same store.

## Install

    add-module ghcr.io/geniusdynamics/seaweedfs:latest 1

Output example:

    {"module_id": "seaweedfs1", "image_name": "seaweedfs", "image_url": "ghcr.io/geniusdynamics/seaweedfs:latest"}

At install time the UI offers to place the `seaweedfs-data` volume on an
additional disk: it holds every object.

## Configure

Every attribute of `configure-module` is optional; a missing one keeps its
current value. `{}` starts the S3 service with the defaults:

```bash
api-cli run configure-module --agent module/seaweedfs1 --data '{}'
```

| Attribute | Default | Meaning |
|---|---|---|
| `s3_host` | `""` | Public S3 host name, routed by Traefik to the gateway. Empty: cluster VPN only |
| `s3_lets_encrypt` | `false` | Let's Encrypt certificate for `s3_host` |
| `s3_http2https` | `true` | Redirect HTTP to HTTPS on `s3_host` |
| `iceberg` | `false` | Iceberg REST catalog on its own port (cluster VPN) |
| `volume_size_limit_mb` | `1024` | Size of each volume file (100-30000 MiB) |
| `min_free_space_percent` | `5` | Volumes become read-only below this free disk space |
| `admin_ui` | `false` | Admin dashboard behind oauth2-proxy; needs `ui_host` and `oidc_provider` |
| `ui_host` | `""` | Dashboard host name (always HTTPS) |
| `ui_lets_encrypt` | `false` | Let's Encrypt certificate for `ui_host` |
| `oidc_provider` | `""` | Module ID of an ns8-idp instance, or `manual` |
| `oidc_domain` | `""` | ns8-idp: user domain (realm) whose accounts can log in |
| `oidc_issuer`, `oidc_client_id`, `oidc_client_secret` | | `manual`: OIDC client; the secret is write-only |
| `oidc_allowed_groups` | `[]` | Only these groups (ID token `groups` claim) can log in |
| `kms_enabled` | `false` | Server-side encryption with an OpenBao transit key, see below |
| `kms_openbao` | `""` | Module ID of the ns8-openbao instance |
| `kms_default_encryption` | `false` | SSE-KMS default encryption on every client bucket |

Replication is fixed to `000`: one volume server holds one copy of each
object. Protect the data with backups.

Example with a public endpoint, the Iceberg catalog and the dashboard:

```bash
api-cli run configure-module --agent module/seaweedfs1 --data - <<EOF
{
  "s3_host": "s3.example.org", "s3_lets_encrypt": true,
  "iceberg": true,
  "admin_ui": true, "ui_host": "seaweedfs.example.org", "ui_lets_encrypt": true,
  "oidc_provider": "idp1", "oidc_domain": "ad.example.org",
  "oidc_allowed_groups": ["storage-admins"]
}
EOF
```

### Admin dashboard

The OSS `weed admin` dashboard has only a local user, and its OIDC login is
an Enterprise feature. This module runs it without a password, bound to the
pod loopback, and publishes it only through oauth2-proxy
(`quay.io/oauth2-proxy/oauth2-proxy`):

- **ns8-idp**: the module binds the chosen user domain and registers its
  OIDC client with `register-client` (authorization `idp@any:clientadm`,
  client ID = module ID, redirect URI `https://<ui_host>/oauth2/callback`).
  It registers again on `service-oidc-changed`.
- **manual**: create a confidential client with that redirect URI in
  Keycloak, authentik, Zitadel... and enter issuer, client ID and secret.

Users are identified by `preferred_username`; unverified e-mails are
accepted. Without `oidc_allowed_groups` every account of the provider gets
full control of the storage. Group filtering needs a `groups` claim in the
ID token (in Keycloak, a "Group Membership" mapper with the full path off).

## Client contract (role `s3client`)

A consumer module declares `seaweedfs@any:s3client` in its
`org.nethserver.authorizations` label.

### Discovery

```python
providers = agent.list_service_providers(rdb, "s3", "tcp")
```

Each instance publishes `module/<module_id>/srv/tcp/s3` (no secrets):

| Field | Example |
|---|---|
| `host`, `port` | node cluster VPN address and S3 port |
| `endpoint` | `http://10.5.4.1:20001` |
| `region` | `us-east-1` |
| `path_style` | `1` (virtual-host addressing is not served) |
| `tls` | `0` |
| `module_id`, `node_id`, `version` | |
| `iceberg_port`, `iceberg_endpoint` | only with the Iceberg catalog on |
| `public_endpoint` | only with `s3_host`: `https://s3.example.org` |

When the record changes (configure, VPN address change, restore on
another node) the module fires `service-s3-changed` with the record fields
plus `key`, `module_id` and `module_uuid`: call `grant-client` again and
use the new endpoint.

### grant-client

```python
response = agent.tasks.run(agent_id="module/seaweedfs1", action="grant-client",
                           data={"bucket": "kumomta-logs", "access": "readwrite"})
```

Input (all optional): `bucket` (S3 name rules, no dots; default derived
from the client ID), `access` `readwrite` (default) or `read`, `iceberg`
(also allow S3 Tables / Iceberg operations on the table bucket with the
same name, experimental), `encryption` (`default`, `kms` or `none`:
bucket default encryption, see
[Server-side encryption](#server-side-encryption-optional)), `client_id`
(cluster administrators only; a module always acts on its own ID).

The bucket is created if missing. Every call rotates the key pair: the
previous key of the client stops working. Output:

```json
{"client_id": "kafka1", "access_key": "NS8...", "secret_key": "...",
 "endpoint": "http://10.5.4.1:20001", "region": "us-east-1",
 "path_style": true, "bucket": "kumomta-logs", "access": "readwrite",
 "iceberg": false, "module_id": "seaweedfs1", "encryption": "none"}
```

plus `public_endpoint` and `iceberg_endpoint` when available. The output
is the only place where the secret key appears: keep it in a 0600 file of
the client module.

Permissions of a client identity (SeaweedFS bucket-scoped actions):
`readwrite` = `Read`, `Write`, `List`, `Tagging` on its bucket; `read` =
`Read`, `List`. Only the module's own `ns8admin` identity has `Admin`.

### revoke-client

`revoke-client` (same role, `{}`) deletes the identity of the caller.
The bucket and its objects are kept. The module also revokes the
identity of a removed module on the `module-removed` event.

### Reader actions

`list-clients` (IDs, buckets, access, access key IDs), `list-buckets`
(size, objects, clients), `get-configuration`, `get-s3-status`
(endpoints, health, disk and volume figures). None returns a secret key.

### External tools

The *Buckets* page creates a key for a named client (for example
`duckdb`) and shows the secret once. From the command line:

```bash
api-cli run grant-client --agent module/seaweedfs1 --data '{"client_id": "duckdb", "bucket": "kumomta-logs", "access": "read"}'
```

## Server-side encryption (optional)

Off by default: with `kms_enabled` false the module makes no OpenBao call,
renders no KMS settings and changes no bucket. Turn it on only if objects
must be encrypted at rest with a key held outside this node.

How it works:

- SeaweedFS (4.56) encrypts each object with a random data key (SSE-KMS)
  and stores the data key wrapped by a **transit key** of OpenBao. The
  transit key never leaves OpenBao; SeaweedFS calls
  `ns8-transit/encrypt/<key>` and `ns8-transit/decrypt/<key>` (and reads
  `keys/<key>` to validate it).
- The module gets that access through the **client provisioning** of
  ns8-openbao (authorization `openbao@any:secretsclient`, the shared
  `openbao_client.py` of ns8-kumomta): it asks for the transit engine, the
  OpenBao administrator approves it, and the module receives a
  response-wrapped token limited to its own key (by default named after
  this module ID, not exportable, never deleted by the modules).
- The token is kept in `state/openbao-client/transit.token` (0600) and
  rendered only into the 0600 `state/s3/s3.json` (its `kms` block), which
  SeaweedFS reads at start and on SIGHUP. It is never in argv, the module
  environment, Redis, a log or a reader action. The hourly
  `seaweedfs-kms.timer` renews it every 8 hours (periodic 24 h token),
  provisions a new one before its 30 days maximum or after a 403, and
  reloads the gateway (SIGHUP) only when the token string changed.
  Turning KMS off restarts the server, because a reload cannot remove a
  KMS provider.

Enable it:

1. On ns8-openbao: enable *Client provisioning* and run
   `openbao-client-provisioner create` once (again after updating
   ns8-openbao to a release with the transit engine).
2. Here: `{"kms_enabled": true, "kms_openbao": "openbao1"}` (optionally
   `"kms_default_encryption": true`). Validation fails when the instance
   does not exist or has client provisioning disabled. The module records
   an access request; *Settings* shows *Waiting for approval*.
3. On ns8-openbao, *Client modules*: approve the module with **Transit
   key**. Within an hour (or with *Request access again*,
   `request-kms-access`) the module takes the token; *Settings* shows
   *Server-side encryption active*.

Which buckets are encrypted:

- `kms_default_encryption: true`: every bucket of a client gets the S3
  bucket default encryption `aws:kms` with the module key, set through the
  module admin identity (PutBucketEncryption). New objects are encrypted;
  existing objects are not rewritten.
- Per bucket: `grant-client` with `"encryption": "kms"` (needs the key to be
  active, error `kms_not_ready` otherwise) or `"none"`; `"default"` or no
  attribute follows the setting. The choice is kept for the bucket.
- A client can also ask for SSE-KMS per object with
  `x-amz-server-side-encryption: aws:kms` and
  `x-amz-server-side-encryption-aws-kms-key-id: <key>`; only the module key
  works. A request without key ID fails: SeaweedFS needs one.
- The module never touches a default encryption it did not set (for
  example `AES256` set by an administrator).

When OpenBao is sealed, stopped or unreachable:

- buckets without default encryption and unencrypted objects keep working:
  no OpenBao call is made for them;
- writing to an encrypted bucket fails (HTTP 500) and reading an encrypted
  object fails, except objects whose data key SeaweedFS decrypted in the
  last hour (decrypted data key cache);
- `get-s3-status` reports `kms.status` `unavailable` and the *Status* page
  shows **KMS unavailable**; the token is kept and renewed when OpenBao is
  back (it expires if OpenBao stays unavailable for more than 24 hours; the
  module then provisions a new one);
- at start and on each reload SeaweedFS checks the provider with a short
  timeout and logs a warning when it does not answer.

When the approval is revoked the token is dropped (`kms.status`
`revoked`); the bucket default encryption is kept, so writes to encrypted
buckets fail instead of silently storing clear data. Turning `kms_enabled`
off removes the default encryption the module set; existing encrypted
objects stay encrypted and can be read again only with the same key.

Backup and restore:

- Encrypted objects can be decrypted only with the OpenBao key. **Restoring
  them needs the ns8-openbao data too**: keep its backups as long as the
  backups of this module.
- `state/kms.json` (backed up, no secret) records the OpenBao instance,
  the transit key and the encrypted buckets. The token is not backed up and
  not copied by a clone (`etc/state-filter-rules.rsync`).
- A restored or cloned module has a new module ID: it asks again for
  access, for **the key recorded in `kms.json`** (the key of the original
  installation, which its objects name). The OpenBao administrator sees the
  requested key and approves it with *Transit key name* set to that key
  (`set-client-access` `"transit_key": "seaweedfs1"`); until then encrypted
  objects cannot be read and writes to encrypted buckets fail.
- Removing the module revokes its tokens; the key is kept by OpenBao (see
  the operator procedure in the ns8-openbao documentation before deleting
  one).

Manual end-to-end test (the QEMU test installs one module and no
ns8-openbao, so it checks the settings validation only):

```bash
add-module ghcr.io/geniusdynamics/openbao:<tag> 1      # openbao1, initialized and unsealed
api-cli run module/openbao1/configure-module --data '{"host": "vault.example.org", "vpn_api": true, "client_provisioning": true}'
runagent -m openbao1 env BAO_TOKEN=<admin token> openbao-client-provisioner create
api-cli run module/seaweedfs1/configure-module --data '{"kms_enabled": true, "kms_openbao": "openbao1"}'
api-cli run module/seaweedfs1/get-configuration | jq .kms_status          # "pending"
api-cli run module/openbao1/set-client-access --data '{"module_id": "seaweedfs1", "allowed": true, "transit_engine": true}'
api-cli run module/seaweedfs1/request-kms-access | jq .kms_status         # "active"
api-cli run module/seaweedfs1/grant-client --data '{"client_id": "kmstest", "bucket": "kms-test", "encryption": "kms"}'
# put an object with the returned key: the response has
# x-amz-server-side-encryption: aws:kms; GET returns the clear content;
# the raw volume file does not contain it
runagent -m openbao1 systemctl --user stop openbao   # or seal it
api-cli run module/seaweedfs1/get-s3-status | jq .kms.status              # "unavailable"
# objects of other buckets: GET/PUT work; kms-test: PUT fails, GET fails
# after the one-hour data key cache; unseal: everything works again
```

## Examples

AWS CLI (path-style is required):

```bash
export AWS_ACCESS_KEY_ID=NS8... AWS_SECRET_ACCESS_KEY=... AWS_DEFAULT_REGION=us-east-1
aws configure set default.s3.addressing_style path
aws --endpoint-url http://10.5.4.1:20001 s3 ls s3://kumomta-logs/
aws --endpoint-url https://s3.example.org s3 cp report.csv s3://kumomta-logs/reports/
```

DuckDB:

```sql
INSTALL httpfs; LOAD httpfs;
CREATE SECRET seaweed (TYPE s3, KEY_ID 'NS8...', SECRET '...',
    ENDPOINT '10.5.4.1:20001', URL_STYLE 'path', USE_SSL false, REGION 'us-east-1');
SELECT type, count(*) FROM read_json_auto(
    's3://kumomta-logs/kumomta.logs/year=2026/month=12/*/*/*.jsonl.zst',
    hive_partitioning = true) GROUP BY type;
```

ClickHouse:

```sql
SELECT count() FROM s3('http://10.5.4.1:20001/kumomta-logs/kumomta.logs/year=2026/**/*.jsonl.zst',
    'NS8...', '...', 'JSONEachRow', 'auto', 'zstd');
```

Iceberg catalog (PyIceberg), with a key granted with `"iceberg": true`:

```python
from pyiceberg.catalog.rest import RestCatalog
catalog = RestCatalog("seaweed", uri="http://10.5.4.1:20002",
    credential="NS8...:secret", warehouse="s3://analytics/")
```

## Backup, restore and clone

The Restic backup holds `state/secrets.env`, `state/clients.json` (client
keys, so client modules keep working after a restore), `state/kms.json`
(server-side encryption record), the `seaweedfs-data` volume (every
object) and the `seaweedfs-admin` volume. Objects encrypted with SSE-KMS
also need the ns8-openbao backup, see
[Server-side encryption](#server-side-encryption-optional).
Size the backup repository for the whole archive; Restic deduplicates the
append-only volume files, so later backups transfer only new data.

Consistency (`bin/module-dump-state`, before Restic):

1. the volume vacuum stops and every volume is marked read-only, so no
   `.dat`/`.idx` pair changes while Restic reads it. Writes go on into new
   volumes; the objects they hold are not in this backup.
2. a snapshot of the filer metadata (`fs.meta.save`) is written to
   `ns8-backup/filer-meta.gz` in the data volume. The live filer database
   (`filerldb2`) is excluded.

`module-cleanup-state` makes the volumes writable again and restarts the
vacuum (also done at the next start if a backup was interrupted). The
backup fails if SeaweedFS is not running: without the metadata snapshot it
could not be restored.

Restore: the files come back, `configure-module` starts the service with
the settings of the backup (never Let's Encrypt), then
`restore-module/60restore_filer` loads the metadata snapshot into the new
filer and makes the volumes writable. Objects written during the backup
window are not restored.

Clone copies the state and volumes with the services stopped, so the
live filer database is consistent and is copied as is.

## Security

- Secrets live in 0600 files only: `state/secrets.env` (module admin
  keys, OIDC client secret, cookie secret), `state/clients.json` (client
  keys; SigV4 needs the clear secret on the server), the OpenBao tokens in
  `state/openbao-client/` and the rendered `state/s3/s3.json` (identities,
  KMS token) and `state/oauth2-proxy.env`. No secret is passed in
  argv, written to the module environment or logged.
- Identities are rendered from the client list into `s3.json` and applied
  with a SIGHUP reload: no restart, no data loss; a removed identity stops
  working at once.
- Ports: S3 and Iceberg are published on the node cluster VPN address and
  loopback (the VPN is in the trusted firewall zone, nothing is opened on
  the public interface); the dashboard port on loopback for Traefik.
  Master, volume server and filer stay inside the pod network.
- Anonymous S3 access is denied; SeaweedFS telemetry is off; the
  embedded IAM API is off.

## Uninstall

    remove-module --no-preserve seaweedfs1

## Testing

Robot Framework tests in `tests/`: install, configure, grant a client,
put/get objects, bucket scope, read-only key, public endpoint, Iceberg
catalog, server-side encryption off by default and its settings
validation, backup freeze, revoke and verify access denied, uninstall.

    ./test-module.sh <NODE_ADDR> ghcr.io/geniusdynamics/seaweedfs:<tag>

The *Test module on QEMU* workflow runs them on a throwaway node.

## UI translation

Only `ui/public/i18n/en/translation.json` is edited here; other languages
come from Weblate.
