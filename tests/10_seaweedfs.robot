*** Settings ***
Documentation    Install, configure, client credentials (put/get, bucket scope,
...              read-only), public endpoint, Iceberg catalog, backup freeze,
...              revocation, removal.
Library    SSHLibrary
Library    String
Resource    seaweedfs.resource

*** Variables ***
${module_id}    ${EMPTY}
# Any resolvable-looking name: the schema demands a dot, nothing resolves it.
${S3_HOST}    s3.ns8-ci.test

*** Test Cases ***
Install seaweedfs
    ${mid} =    Install SeaweedFS
    Set Suite Variable    ${module_id}    ${mid}
    Copy Probe

Grant is refused before configuration
    Action Should Fail    ${module_id}    grant-client    {"client_id": "robot"}

Configure with the defaults
    Run Action    ${module_id}    configure-module    {}
    ${config} =    Run Action    ${module_id}    get-configuration
    Should Be True    ${config}[configured]
    Should Be Equal    ${config}[region]    us-east-1
    Should Be Equal As Integers    ${config}[volume_size_limit_mb]    1024
    Should Be Equal    ${config}[replication]    000
    Should Not Be True    ${config}[admin_ui]
    Should Start With    ${config}[endpoint]    http://
    Set Suite Variable    ${S3_PORT}    ${config}[port]
    Set Suite Variable    ${S3_ADDR}    ${config}[host]

Service record is published without secrets
    ${output} =    Execute Command    redis-cli hgetall module/${module_id}/srv/tcp/s3
    Should Contain    ${output}    endpoint
    Should Contain    ${output}    us-east-1
    Should Contain    ${output}    path_style
    Should Not Contain    ${output}    secret

S3 listens only on the VPN address and loopback
    # Local address column only: the peer column is always 0.0.0.0:*
    ${output} =    Execute Command    ss -Htln 'sport = :${S3_PORT}' | awk '{print $4}' | sort -u
    @{addresses} =    Split To Lines    ${output}
    Should Contain    ${addresses}    127.0.0.1:${S3_PORT}
    Should Contain    ${addresses}    ${S3_ADDR}:${S3_PORT}
    Length Should Be    ${addresses}    2

Master, volume and filer ports are not published
    FOR    ${port}    IN    9333    8080    8888    19333    18080    18888
        ${output} =    Execute Command    ss -Htlnp 'sport = :${port}' | grep -c rootlessport || true
        Should Be Equal As Integers    ${output}    0
    END

Anonymous requests are denied
    ${status} =    HTTP Status    http://127.0.0.1:${S3_PORT}/
    Should Be Equal    ${status}    403

Grant client credentials
    ${grant} =    Grant Client    ${module_id}    {"client_id": "robot", "bucket": "robot-logs", "access": "readwrite"}
    Should Be Equal    ${grant}[client_id]    robot
    Should Be Equal    ${grant}[bucket]    robot-logs
    Should Be Equal    ${grant}[region]    us-east-1
    Should Be True    ${grant}[path_style]
    Should Be Equal As Integers    ${grant}[secret_key_length]    40
    ${clients} =    Run Action    ${module_id}    list-clients
    Should Be Equal    ${clients}[clients][0][client_id]    robot
    Should Be Equal    ${clients}[clients][0][bucket]    robot-logs
    Should Not Contain    ${clients}[clients][0]    secret_key

Secret key is not readable by readers
    ${rc} =    Execute Command    python3 -c 'import json; print(json.load(open("/root/s3-grant.json"))["secret_key"])' > /root/s3-sk && api-cli run module/${module_id}/list-clients | grep -qF -f /root/s3-sk
    ...    return_rc=True  return_stdout=False
    Should Not Be Equal As Integers    ${rc}  0
    ${rc} =    Execute Command    api-cli run module/${module_id}/get-configuration | grep -qF -f /root/s3-sk
    ...    return_rc=True  return_stdout=False
    Should Not Be Equal As Integers    ${rc}  0
    ${rc} =    Execute Command    stat -c %a /home/${module_id}/.config/state/clients.json /home/${module_id}/.config/state/secrets.env /home/${module_id}/.config/state/s3/s3.json | sort -u | grep -qx 600
    ...    return_rc=True  return_stdout=False
    Should Be Equal As Integers    ${rc}  0
    Execute Command    rm -f /root/s3-sk

Client can put, list and get an object
    ${result} =    Probe    ${module_id}    put
    Should Be True    ${result}[ok]    ${result}
    ${result} =    Probe    ${module_id}    list
    Should Be True    ${result}[ok]    ${result}
    Should Be True    ${result}[has_key]    ${result}
    ${result} =    Probe    ${module_id}    get
    Should Be True    ${result}[ok]    ${result}

Client is limited to its bucket
    Grant Client    ${module_id}    {"client_id": "other", "bucket": "other-bucket"}    /root/s3-other.json
    ${result} =    Probe    ${module_id}    put    other-bucket
    Should Not Be True    ${result}[ok]    ${result}
    Should Be Equal As Integers    ${result}[status]    403
    ${result} =    Probe    ${module_id}    get    robot-logs    file=/root/s3-other.json
    Should Be Equal As Integers    ${result}[status]    403

Read-only client cannot write
    Grant Client    ${module_id}    {"client_id": "reader", "bucket": "robot-logs", "access": "read"}    /root/s3-reader.json
    ${result} =    Probe    ${module_id}    get    file=/root/s3-reader.json
    Should Be True    ${result}[ok]    ${result}
    ${result} =    Probe    ${module_id}    put    -    probe/ro.txt    file=/root/s3-reader.json
    Should Be Equal As Integers    ${result}[status]    403

Buckets are listed with their clients
    ${output} =    Run Action    ${module_id}    list-buckets
    Should Be True    ${output}[available]
    ${names} =    Evaluate    [b["name"] for b in $output["buckets"]]
    Should Contain    ${names}    robot-logs
    Should Contain    ${names}    other-bucket
    ${robot} =    Evaluate    [b for b in $output["buckets"] if b["name"] == "robot-logs"][0]
    Should Contain    ${robot}[clients]    robot
    Should Contain    ${robot}[clients]    reader

Status reports a running service
    ${status} =    Run Action    ${module_id}    get-s3-status
    Should Be True    ${status}[running]
    Should Be True    ${status}[s3_ready]
    Should Be Equal As Integers    ${status}[clients_count]    3
    Should Be True    ${status}[storage][disk_total_bytes] > 0

Public endpoint through Traefik
    Run Action    ${module_id}    configure-module    {"s3_host": "${S3_HOST}", "s3_http2https": false, "s3_lets_encrypt": false}
    ${status} =    HTTP Status    http://127.0.0.1/    ${S3_HOST}
    Should Be Equal    ${status}    403
    ${config} =    Run Action    ${module_id}    get-configuration
    Should Be Equal    ${config}[public_endpoint]    https://${S3_HOST}
    # Clients keep working: identities survive configure-module
    ${result} =    Probe    ${module_id}    get
    Should Be True    ${result}[ok]    ${result}

Iceberg catalog
    Run Action    ${module_id}    configure-module    {"iceberg": true}
    ${config} =    Run Action    ${module_id}    get-configuration
    Should Not Be Empty    ${config}[iceberg_endpoint]
    ${output} =    Execute Command    redis-cli hget module/${module_id}/srv/tcp/s3 iceberg_port
    Should Be Equal As Integers    ${output}    ${config}[iceberg_port]
    ${status} =    Wait Until Keyword Succeeds    60s    5s    Iceberg Answers    ${config}[iceberg_port]
    ${result} =    Probe    ${module_id}    get
    Should Be True    ${result}[ok]    ${result}

Admin dashboard needs an OIDC provider
    Action Should Fail    ${module_id}    configure-module    {"admin_ui": true, "ui_host": "admin.ns8-ci.test"}

Server-side encryption is off by default
    ${config} =    Run Action    ${module_id}    get-configuration
    Should Not Be True    ${config}[kms_enabled]
    Should Not Be True    ${config}[kms_default_encryption]
    Should Be Equal    ${config}[kms_status]    disabled
    Should Be Empty    ${config}[kms_buckets]
    ${status} =    Run Action    ${module_id}    get-s3-status
    Should Be Equal    ${status}[kms][status]    disabled
    ${buckets} =    Run Action    ${module_id}    list-buckets
    ${modes} =    Evaluate    sorted({b["encryption"] for b in $buckets["buckets"]})
    Should Be Equal    ${modes}    ${{ ["none"] }}
    ${output} =    Execute Command    runagent -m ${module_id} grep -c '"kms"' s3/s3.json || true
    Should Be Equal As Integers    ${output}    0
    ${rc} =    Execute Command    runagent -m ${module_id} systemctl --user -q is-enabled seaweedfs-kms.timer
    ...    return_rc=True  return_stdout=False
    Should Not Be Equal As Integers    ${rc}  0
    ${rc} =    Execute Command    runagent -m ${module_id} test -e kms.json
    ...    return_rc=True  return_stdout=False
    Should Not Be Equal As Integers    ${rc}  0

Server-side encryption needs an OpenBao instance
    Validation Error Should Be    ${module_id}    configure-module    {"kms_enabled": true}    required
    Validation Error Should Be    ${module_id}    configure-module    {"kms_enabled": true, "kms_openbao": "openbao99"}    openbao_not_found
    ${config} =    Run Action    ${module_id}    get-configuration
    Should Not Be True    ${config}[kms_enabled]
    Should Be Equal    ${config}[kms_status]    disabled

Encrypted bucket needs server-side encryption
    Validation Error Should Be    ${module_id}    grant-client    {"client_id": "other", "bucket": "other-bucket", "encryption": "kms"}    kms_disabled
    ${grant} =    Grant Client    ${module_id}    {"client_id": "other", "bucket": "other-bucket", "encryption": "none"}    /root/s3-other.json
    Should Be Equal    ${grant}[encryption]    none
    # The robot client keeps working
    ${result} =    Probe    ${module_id}    get
    Should Be True    ${result}[ok]    ${result}

Data survives a restart
    Execute Command    runagent -m ${module_id} systemctl --user restart seaweedfs.service seaweedfs-server.service
    ${result} =    Wait Until Keyword Succeeds    120s    5s    Probe Should Succeed    get
    Should Be True    ${result}[ok]    ${result}

Backup freezes the volumes and keeps writes working
    ${rc} =    Execute Command    runagent -m ${module_id} module-dump-state
    ...    return_rc=True  return_stdout=False
    Should Be Equal As Integers    ${rc}  0
    ${status} =    Run Action    ${module_id}    get-s3-status
    Should Be True    ${status}[backup_in_progress]
    ${rc} =    Execute Command    runagent -m ${module_id} podman exec seaweedfs-server test -s /srv/seaweedfs/ns8-backup/filer-meta.gz
    ...    return_rc=True  return_stdout=False
    Should Be Equal As Integers    ${rc}  0
    ${result} =    Probe    ${module_id}    put    -    probe/during-backup.txt
    Should Be True    ${result}[ok]    ${result}
    ${rc} =    Execute Command    runagent -m ${module_id} module-cleanup-state
    ...    return_rc=True  return_stdout=False
    Should Be Equal As Integers    ${rc}  0
    ${status} =    Run Action    ${module_id}    get-s3-status
    Should Not Be True    ${status}[backup_in_progress]
    Should Be Equal As Integers    ${status}[storage][readonly_volumes]    0

Revoke client credentials
    ${result} =    Run Action    ${module_id}    revoke-client    {"client_id": "robot"}
    Should Be True    ${result}[revoked]
    ${result} =    Wait Until Keyword Succeeds    30s    2s    Probe Should Be Denied    get
    ${clients} =    Run Action    ${module_id}    list-clients
    ${ids} =    Evaluate    [c["client_id"] for c in $clients["clients"]]
    Should Not Contain    ${ids}    robot
    # The bucket and its objects are kept: the read-only client still reads them
    ${result} =    Probe    ${module_id}    get    file=/root/s3-reader.json
    Should Be True    ${result}[ok]    ${result}

Remove seaweedfs
    ${rc} =    Execute Command    remove-module --no-preserve ${module_id}
    ...    return_rc=True  return_stdout=False
    Should Be Equal As Integers    ${rc}  0
    Execute Command    rm -f /root/s3-grant.json /root/s3-other.json /root/s3-reader.json /tmp/s3-probe.py

*** Keywords ***
Iceberg Answers
    [Arguments]    ${port}
    ${status} =    HTTP Status    http://127.0.0.1:${port}/v1/config
    Should Not Be Equal    ${status}    000
    RETURN    ${status}

Probe Should Succeed
    [Arguments]    ${op}
    ${result} =    Probe    ${module_id}    ${op}
    Should Be True    ${result}[ok]    ${result}
    RETURN    ${result}

Probe Should Be Denied
    [Arguments]    ${op}
    ${result} =    Probe    ${module_id}    ${op}
    Should Be Equal As Integers    ${result}[status]    403    ${result}
    RETURN    ${result}
