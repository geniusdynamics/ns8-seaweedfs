*** Settings ***
Library    SSHLibrary

*** Keywords ***
Install SeaweedFS
    ${output}  ${rc} =    Execute Command    add-module ${IMAGE_URL} 1
    ...    return_rc=True
    Should Be Equal As Integers    ${rc}  0
    &{output} =    Evaluate    ${output}
    RETURN    ${output.module_id}

Run Action
    [Arguments]    ${module_id}    ${action}    ${data}={}
    ${output}  ${rc} =    Execute Command    api-cli run module/${module_id}/${action} --data '${data}'
    ...    return_rc=True
    Should Be Equal As Integers    ${rc}  0    ${action} on ${module_id} failed
    IF    $output.strip() == '' or $output.strip() == 'null'
        RETURN    ${NONE}
    END
    ${result} =    Evaluate    json.loads($output)    modules=json
    RETURN    ${result}

Action Should Fail
    [Arguments]    ${module_id}    ${action}    ${data}={}
    ${rc} =    Execute Command    api-cli run module/${module_id}/${action} --data '${data}'
    ...    return_rc=True  return_stdout=False
    Should Not Be Equal As Integers    ${rc}  0

Validation Error Should Be
    [Documentation]    The action fails with a validation error carrying this code
    [Arguments]    ${module_id}    ${action}    ${data}    ${error}
    ${output}  ${stderr}  ${rc} =    Execute Command    api-cli run module/${module_id}/${action} --data '${data}'
    ...    return_rc=True  return_stderr=True
    Should Not Be Equal As Integers    ${rc}  0
    Should Contain    ${output}${stderr}    ${error}

Copy Probe
    Put File    ${CURDIR}/s3-probe.py    /tmp/s3-probe.py    mode=0644

Grant Client
    [Documentation]    Run grant-client and keep its output (secret key included) in a
    ...                0600 file of the test node. Returns the output without the secret.
    [Arguments]    ${module_id}    ${data}    ${file}=/root/s3-grant.json
    ${rc} =    Execute Command    umask 077; api-cli run module/${module_id}/grant-client --data '${data}' > ${file}
    ...    return_rc=True  return_stdout=False
    Should Be Equal As Integers    ${rc}  0    grant-client on ${module_id} failed
    ${output} =    Execute Command    python3 -c 'import json,sys; g=json.load(open(sys.argv[1])); g["secret_key_length"]=len(g.pop("secret_key")); print(json.dumps(g))' ${file}
    ${result} =    Evaluate    json.loads($output)    modules=json
    RETURN    ${result}

Probe
    [Documentation]    S3 request as the client of the saved grant
    [Arguments]    ${module_id}    ${op}    ${bucket}=-    ${key}=probe/object.txt    ${file}=/root/s3-grant.json
    ${output}  ${rc} =    Execute Command    runagent -m ${module_id} python3 /tmp/s3-probe.py ${op} ${bucket} ${key} < ${file}
    ...    return_rc=True
    Should Be Equal As Integers    ${rc}  0
    ${result} =    Evaluate    json.loads($output)    modules=json
    RETURN    ${result}

HTTP Status
    [Arguments]    ${url}    ${host}=${EMPTY}
    IF    $host
        ${output} =    Execute Command    curl -s -o /dev/null -w '\%{http_code}' -H 'Host: ${host}' ${url}
    ELSE
        ${output} =    Execute Command    curl -s -o /dev/null -w '\%{http_code}' ${url}
    END
    RETURN    ${output}
