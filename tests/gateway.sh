#!/bin/bash
# The way in from the internet: nginx of docker-compose.yml with mcp/nginx.conf.template lets nobody in without the key
# and shows nothing but /mcp and /upload, and with MCP_ORIGIN the addresses an app connects by. A stand-in is behind it here: it takes
# no key but one. Needs docker. Run: bash tests/gateway.sh
set -uo pipefail
HERE="$(cd "$(dirname "$0")/.." && { pwd -W 2>/dev/null || pwd; })"   # -W: Git Bash on Windows
IMAGE="$(sed -n 's/^ *image: *\(nginx:[^ ]*\).*/\1/p' "$HERE/docker-compose.yml")"
FILTER="$(sed -n 's/^ *NGINX_ENVSUBST_FILTER: *\(.*\)/\1/p' "$HERE/docker-compose.yml")"; FILTER="${FILTER/\$\$/\$}"   # as compose reads it
[ -n "$IMAGE" ] && [ -n "$FILTER" ] || { echo "nginx image or its filter not found in docker-compose.yml"; exit 1; }
NET="tgr-gateway-test-$$"
KEY="test-key-0123456789abcdef"
ORIGIN="https://mcp.example.com"
A43="$(printf 'aB3-_%.0s' 1 2 3 4 5 6 7 8)xyz"
fails=0
export MSYS_NO_PATHCONV=1
trap 'docker rm -f "$NET-mcp" "$NET-off" "$NET-on" >/dev/null 2>&1; docker network rm "$NET" >/dev/null 2>&1' EXIT

docker network create "$NET" >/dev/null || exit 1
docker run -d --name "$NET-mcp" --network "$NET" --network-alias mcp "$IMAGE" sh -c "echo 'server { listen 8080; client_max_body_size 0;
    location = /mcp { add_header WWW-Authenticate Bearer always; if (\$http_authorization = \"Bearer tga_$A43\") { return 401; } return 200 mcp; }
    location / { return 200 \"\$request_method \$uri \$host\"; } }' > /etc/nginx/conf.d/default.conf && exec nginx -g 'daemon off;'" >/dev/null || exit 1
for which in off on; do
    docker run -d --name "$NET-$which" --network "$NET" -e MCP_TOKEN="$KEY" -e NGINX_ENVSUBST_FILTER="$FILTER" \
        -e MCP_ORIGIN="$([ $which = on ] && echo "$ORIGIN")" \
        -v "$HERE/mcp/nginx.conf.template:/etc/nginx/templates/default.conf.template:ro" "$IMAGE" >/dev/null || exit 1
done

ask() {   # path [curl args]: the status
    docker exec "$NET-$which" curl -s -o /dev/null -m 10 -w '%{http_code}' "${@:2}" "http://127.0.0.1:8080$1"
}
same() {   # what, got, wanted
    [ "$2" = "$3" ] || { echo "FAIL with MCP_ORIGIN $which, $1: $2 instead of $3"; fails=$((fails + 1)); }
}
check() { same "$1" "$(ask "${@:3}")" "$2"; }   # what, expected status, path [curl args]
body() { docker exec "$NET-$which" curl -s -m 10 "${@:2}" "http://127.0.0.1:8080$1"; }
challenge() { docker exec "$NET-$which" curl -s -D - -o /dev/null -m 10 "$@" http://127.0.0.1:8080/mcp | tr -d '\r' | sed -n 's/^WWW-Authenticate: //p'; }

for which in mcp off on; do for _ in $(seq 50); do [ "$(ask /healthz)" = 200 ] && break; sleep 0.2; done; done
for which in off on; do
    check "health" 200 /healthz
    check "no key" 401 /mcp
    check "no key, POST" 401 /mcp -X POST -d '{}'
    check "somebody else's key" 401 /mcp -H "Authorization: Bearer wrong"
    check "the key without Bearer" 401 /mcp -H "Authorization: $KEY"
    check "the key and more" 401 /mcp -H "Authorization: Bearer ${KEY}0"
    check "the key in capital letters" 401 /mcp -H "Authorization: Bearer ${KEY^^}"
    check "an empty key" 401 /mcp -H "Authorization: Bearer "
    check "the name of the variable" 401 /mcp -H 'Authorization: Bearer ${MCP_TOKEN}'
    check "the right key" 200 /mcp -H "Authorization: Bearer $KEY"
    check "no key, a file" 401 /upload --data-binary x
    check "somebody else's key, a file" 401 /upload --data-binary x -H "Authorization: Bearer wrong"
    check "the key in capital letters, a file" 401 /upload --data-binary x -H "Authorization: Bearer ${KEY^^}"
    # it is for the static key alone: one of an app that /mcp takes is no key here
    check "the token of an app, a file" 401 /upload --data-binary x -H "Authorization: Bearer tga_${A43/xyz/xyZ}"
    same "a file" "$(body /upload --data-binary x -H "Authorization: Bearer $KEY")" "POST /upload mcp"
    docker exec "$NET-$which" sh -c 'head -c 10485760 /dev/zero >/tmp/most; head -c 10485761 /dev/zero >/tmp/more'
    check "a file of 10 MB" 200 /upload --data-binary @/tmp/most -H "Authorization: Bearer $KEY"
    check "a bigger file" 413 /upload --data-binary @/tmp/more -H "Authorization: Bearer $KEY"
    check "a big file to the tools" 413 /mcp --data-binary @/tmp/most -H "Authorization: Bearer $KEY"
    for path in / /mcp/ /mcp/x /upload/ /upload/x /health /internal /oauth/authorize /.well-known/openid-configuration; do
        check "$path with the right key" 404 "$path" -H "Authorization: Bearer $KEY"
    done
done

which=off   # none of it is there
for path in /oauth/token /oauth/revoke /.well-known/oauth-protected-resource /.well-known/oauth-protected-resource/mcp /.well-known/oauth-authorization-server; do
    check "$path" 404 "$path"
done
check "the token of an app" 401 /mcp -H "Authorization: Bearer tga_$A43"
same "the challenge" "$(challenge)" "Bearer"

which=on
for path in /oauth/token%0A /oauth/revoke%0a /.well-known/oauth-authorization-server%0A; do check "$path: nobody counts it" 404 "$path"; done
for path in /.well-known/oauth-protected-resource /.well-known/oauth-protected-resource/mcp /.well-known/oauth-authorization-server; do
    same "$path" "$(body "$path")" "GET $path mcp"
done
for path in /oauth/token /oauth/revoke; do same "$path" "$(body "$path" -d a=b)" "POST $path mcp"; done
check "the token of an app" 200 /mcp -H "Authorization: Bearer tga_${A43/xyz/xyZ}"
for token in "tga_${A43}0" "tga_${A43%z}" "tgr_$A43" "TGA_$A43" "tga_${A43/xyz/x.z}"; do check "$token" 401 /mcp -H "Authorization: Bearer $token"; done
# both when the gateway refuses and when the server does, one header
there="Bearer resource_metadata=\"$ORIGIN/.well-known/oauth-protected-resource/mcp\""
same "the challenge" "$(challenge)" "$there"
same "the challenge for a dead token" "$(challenge -H "Authorization: Bearer tga_$A43")" "$there"
same "no challenge for who is let in" "$(challenge -H "Authorization: Bearer $KEY")" ""
check "a long form" 413 /oauth/token -d "a=$(printf 'x%.0s' $(seq 9000))"
# a flood of one address stops neither the others nor /mcp
flood="$(docker exec "$NET-on" sh -c 'for i in $(seq 60); do curl -s -o /dev/null -w "%{http_code} " -d a=b http://127.0.0.1:8080/oauth/token & done; wait')"
grep -q 429 <<< "$flood" && grep -q 200 <<< "$flood" || { echo "FAIL a flood: $flood"; fails=$((fails + 1)); }
check "revoking in a flood of tokens" 200 /oauth/revoke -d a=b
check "metadata in a flood of tokens" 200 /.well-known/oauth-authorization-server
check "the right key in a flood of tokens" 200 /mcp -H "Authorization: Bearer $KEY"

[ "$fails" = 0 ] || { docker logs "$NET-on" 2>&1 | grep -v '" 200\|" 4' | tail -20; exit 1; }
echo "gateway checks passed"
