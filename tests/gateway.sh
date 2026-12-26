#!/bin/bash
# The way in from the internet: nginx of docker-compose.yml with mcp/nginx.conf.template lets nobody in without the key
# and shows nothing but /mcp. There is no MCP server behind it here: the right key is only not refused. Needs docker.
# Run: bash tests/gateway.sh
set -uo pipefail
HERE="$(cd "$(dirname "$0")/.." && { pwd -W 2>/dev/null || pwd; })"   # -W: Git Bash on Windows
IMAGE="$(sed -n 's/^ *image: *\(nginx:[^ ]*\).*/\1/p' "$HERE/docker-compose.yml")"
[ -n "$IMAGE" ] || { echo "nginx image not found in docker-compose.yml"; exit 1; }
NAME="tgr-gateway-test-$$"
KEY="test-key-0123456789abcdef"
fails=0
export MSYS_NO_PATHCONV=1
trap 'docker rm -f "$NAME" >/dev/null 2>&1' EXIT

docker run -d --name "$NAME" -e MCP_TOKEN="$KEY" -e NGINX_ENVSUBST_FILTER=MCP_TOKEN \
    -v "$HERE/mcp/nginx.conf.template:/etc/nginx/templates/default.conf.template:ro" "$IMAGE" >/dev/null || exit 1

ask() {   # path [curl args]: the status
    docker exec "$NAME" curl -s -o /dev/null -m 10 -w '%{http_code}' "${@:2}" "http://127.0.0.1:8080$1"
}
check() {   # what, expected status, path [curl args]
    local got; got="$(ask "${@:3}")"
    [ "$got" = "$2" ] || { echo "FAIL $1: $got instead of $2"; fails=$((fails + 1)); }
}

for _ in $(seq 50); do [ "$(ask /healthz)" = 200 ] && break; sleep 0.2; done
check "health" 200 /healthz
check "no key" 401 /mcp
check "no key, POST" 401 /mcp -X POST -d '{}'
check "somebody else's key" 401 /mcp -H "Authorization: Bearer wrong"
check "the key without Bearer" 401 /mcp -H "Authorization: $KEY"
check "the key and more" 401 /mcp -H "Authorization: Bearer ${KEY}0"
check "an empty key" 401 /mcp -H "Authorization: Bearer "
check "the name of the variable" 401 /mcp -H 'Authorization: Bearer ${MCP_TOKEN}'
[ "$(ask /mcp -m 2 -H "Authorization: Bearer $KEY")" != 401 ] || { echo "FAIL the right key is refused"; fails=$((fails + 1)); }
for path in / /mcp/ /mcp/x /health /internal; do
    check "$path with the right key" 404 "$path" -H "Authorization: Bearer $KEY"
done
[ "$fails" = 0 ] || { docker logs "$NAME" 2>&1 | tail -20; exit 1; }
echo "gateway checks passed"
