#!/bin/bash
# deploy.sh with a stub docker, no server and no network: what a failure of each step leaves behind. Most cases run the
# whole script, ssh starting its remote part here in a folder that stands for the server; two parts are also run alone,
# with odd inputs: the api id step on files, starting services (a failure is explained, secrets are not shown).
# Run: bash tests/deploy_failure.sh (Linux; in Git Bash too, without the checks of file permissions)
set -uo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
APP="$(sed -n 's/^APP="\(.*\)"$/\1/p' "$HERE/deploy.sh")"
[ -n "$APP" ] || { echo "APP not found in deploy.sh"; exit 1; }
export APP HERE
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
export TMPDIR="$WORK"
fails=0
probe="$(mktemp)"; chmod 640 "$probe"
MODES=yes; [ "$(stat -c %a "$probe")" = 640 ] || { MODES=""; echo "note: no POSIX permissions here, they are not checked"; }

# --- the stand-ins; what each case changes in them is in variables of these names ---
scp() { echo "scp" >> "$LOG"; [ -z "${SCP:-}" ] || return 1; cp "$2" "$T/archive.tgz"; }   # scp -q file host:file
ssh() {   # ssh host DIR=... bash -s
    echo "ssh" >> "$LOG"
    head -c "${CUT:-1000000}" "$T/archive.tgz" > "$T/tmp/tgr-deploy.tgz"   # CUT: how much of the archive arrived
    if [ -z "${BREAKS:-}" ]; then env "${@:2}"; return; fi
    # BREAKS: once somebody calls lost(), nobody reads what the remote part writes
    { env "${@:2}" 2>&1; : > "$T/lost"; } | while [ ! -e "$T/lost" ]; do command sleep 0.05; done || true
    return 255
}
lost() { : > "$T/lost"; for _ in $(seq 200); do (echo . >&2) || return 0; command sleep 0.05; done; }
chown() { echo "chown $*" >> "$LOG"; [ "$*" != "${CHOWN:-}" ] || return 1; }   # CHOWN: the one that fails
mv() { [ "$*" != "${MV:-}" ] || return 1; command mv "$@"; }   # MV: the one that fails
sleep() { :; }
openssl() { echo 0123456789abcdef0123456789abcdef0123456789abcdef; }
docker() {
    case "$*" in   # these say what they do before they do it, and docker dies of writing to a connection that is gone
        *"compose stop"*|*"digest stop"*|*" start "*|*"compose run"*) (echo "Container" >&2) || return 141 ;;
    esac
    echo "docker $*" >> "$LOG"
    case "$*" in
        "compose version --short") echo "${COMPOSE:-v2.21.0}" ;;
        "build "*) return "${BUILD:-0}" ;;
        *tests/check.py) return "${OFFLINE:-0}" ;;
        "image inspect "*) echo sha256:old ;;
        *keygen*) [ -z "${KEYGEN:-}" ] || return 1
                  [ -f secrets/master.key ] || echo new > secrets/master.key; echo made > secrets/master.pub ;;
        *"ps -q --status running digest"*) if [ -n "${DIGEST:-}" ]; then echo 3f2a; fi ;;
        *"migrate --check"*) return "$(cat "$T/layout" 2>/dev/null || echo "${NEED:-0}")" ;;   # 3: the old layout
        "compose up "*" db") eval "${DB:-}" ;;
        *"compose stop"*) return "${STOP:-0}" ;;
        *pg_dump*) local d="${*: -1}"
                   : > "backups/$d.part"
                   case "${DUMP:-ok}" in
                       fail) return 1 ;;
                       ok) echo data > "backups/$d"; rm "backups/$d.part" ;;
                       lost) lost; mv "backups/$d.part" "backups/$d"; echo data > "backups/$d" ;;
                       empty) mv "backups/$d.part" "backups/$d" ;; esac ;;
        *"reader migrate"*) eval "${MIGRATE:-says_layout 0}" ;;
        # LOGS: a line of the first seconds, already older than any short --since
        "compose logs "*) [[ "$*" == *--since\ [0-9]*s* ]] || echo "${LOGS:-INFO started}" ;;
        "compose ps --format"*) local s
                                for s in $APP backup gateway db; do
                                    if [ "$s" = "${DEAD:-}" ]; then echo "$s restarting"; else echo "$s running"; fi
                                done ;;
    esac
}
says_layout() { echo "$1" > "$T/layout"; }   # what migrate --check exits with from now on; 0: the database was moved
export -f scp ssh lost chown mv sleep openssl docker says_layout

SECRET=abcdefghijklmnopqrstuvwxyz
files() {   # .next and .prev: of a deploy that was cut off before this one
    (cd "$T/server" && find . -type f ! -path './backups/*' ! -path './.next/*' ! -path './.prev/*' ! -name .env \
        -exec grep -H '' {} + | sort)
}

cases=0
deploy() { cases=$((cases+1)); whole "$@" > "$WORK/case.$((100+cases))" 2>&1 & }   # all at once: slow in Git Bash
whole() {   # name, wanted exit code, commands run in the server's folder before, checks; variables steer the stand-ins
    local name="$1" want="$2" setup="$3" got check why=""; shift 3
    export T LOG
    T="$(mktemp -d)"; LOG="$T/log"; : > "$LOG"
    mkdir -p "$T/repo" "$T/server" "$T/tmp"
    # the repository: every file says "new"; what must not travel is there too
    (cd "$T/repo" && mkdir -p reader mcp tests schema panel/src panel/node_modules/x panel/dist/assets \
        && for f in reader/admin.py mcp/m tests/check.py schema/s panel/src/app.tsx panel/node_modules/x/i.js \
                    panel/dist/index.html Dockerfile docker-compose.yml requirements.lock requirements.txt .dockerignore LICENSE NOTICE pyproject.toml; do
               echo new > "$f"; done; sed "s|/tmp/|$T/tmp/|g" "$HERE/deploy.sh" > deploy.sh)
    # the server: the old version, the owner's files
    (cd "$T/server" && mkdir -p reader/web mcp panel/src data secrets \
        && for f in reader/admin.py reader/web/app.js mcp/m panel/src/old.tsx docker-compose.yml data/session \
                    secrets/master.key secrets/master.pub; do echo old > "$f"; done
     for v in POSTGRES_PASSWORD MCP_DB_PASSWORD INDEXER_DB_PASSWORD AGENT_RO_PASSWORD ADMIN_DB_PASSWORD RECOGNIZER_DB_PASSWORD \
              CONNECTOR_DB_PASSWORD COURIER_DB_PASSWORD CONNECTOR_TOKEN MCP_TOKEN INTERNAL_TOKEN TG_API_ID TG_API_HASH; do
         echo "$v=$SECRET"; done > .env
     eval "$setup")
    before="$(files)"; env_before="$(cat "$T/server/.env")"
    (cd "$T/repo" && DEPLOY_HOST=server DEPLOY_DIR="$T/server" bash deploy.sh > "$T/out" 2> "$T/err")
    got=$?
    after="$(files)"
    [ "$got" = "$want" ] || why="exit $got, wanted $want"
    grep -q "$SECRET" "$T/out" "$T/err" && why="a secret is shown"
    if [ "$got" = 0 ]; then grep -qx "deploy ok" "$T/out" || why="no 'deploy ok'"
    else grep -q "deploy ok" "$T/out" && why="says deploy ok"; fi
    for check in "$@"; do [ -n "$why" ] || eval "$check" || why="$check"; done
    if [ -n "$why" ]; then
        echo "FAIL $name: $why"; echo "--- log"; cat "$LOG"; echo "--- out"; cat "$T/out"; echo "--- err"; cat "$T/err"
        return
    fi
    echo "ok   $name"
}
# what a check may ask
ran() { grep -qx -- "docker $1" "$LOG"; }            # this very command
called() { grep -q -- "$1" "$LOG"; }                 # a command with these words
says() { grep -q -- "$1" "$T/err"; }
new_code() {   # the new version is in place, nothing of the old one or of the panel's build is left, the owner's files are
    local f   # and all that the image is made of has travelled: without one of them it is not built there
    for f in $(awk '/^COPY / && !/--from=/ { for (i = 2; i < NF; i++) print $i }' "$HERE/Dockerfile"); do [ -e "$T/server/${f%%/*}" ] || return 1; done
    [ "$(cd "$T/server" && find reader mcp tests schema panel data -type f | sort | tr '\n' ' ')" \
      = "data/session mcp/m panel/src/app.tsx reader/admin.py schema/s tests/check.py " ] \
        && [ "$(cat "$T/server/docker-compose.yml" "$T/server/reader/admin.py" "$T/server/data/session" | tr '\n' ' ')" = "new new old " ]
}
image_in_use() {   # "": never changed
    sed -n -e 's/^docker tag \(.*\) local\/tg-reader:latest$/\1/p' \
        -e 's/^docker build .*-t local\/tg-reader:latest .*/local\/tg-reader:next/p' "$LOG" | tail -n 1
}
no_leftovers() { [ ! -e "$T/server/.next" ] && [ ! -e "$T/server/.prev" ]; }
# a `docker compose up` by hand after a failure starts the old version, not a mix of the two
old_version() {
    [ "$after" = "$before" ] && [ "$(image_in_use)" != local/tg-reader:next ] && no_leftovers && says '^NOT DEPLOYED'
}
untouched() { old_version && ! called "docker compose [^v]"; }   # and no service was, only the version was asked
new_version() { new_code && [ "$(image_in_use)" = local/tg-reader:next ] && no_leftovers; }
new_stays() { new_version && says '^NOT DEPLOYED' && ! says 'old version' && ! called "compose start"; }   # after a failure
started_again() {   # every stopped service
    local s
    for s in $APP backup; do ran "compose start $s" || return 1; done
    ran "compose stop $APP backup" && ! ls "$T"/server/backups/*.part > /dev/null 2>&1
}
back_up() { started_again && says "^NOT DEPLOYED: .*old services were started again"; }
back_unheard() { started_again && [ "$after" = "$before" ] && [ "$(image_in_use)" = sha256:old ] && no_leftovers; }

deploy "deployed" 0 '' new_version 'called "docker run .*--network none .* tests/check.py$"' \
    '[ "$(cat "$T/server/.env")" = "$env_before" ]' '! called keygen' '! called "compose stop"' '! called "compose start"' \
    '! called "digest up"' 'ran "compose up -d --remove-orphans --wait db"' \
    'ran "compose up -d --no-deps --force-recreate gateway"' 'ran "compose up -d --no-deps --force-recreate $APP"' \
    'ran "compose up -d --no-deps backup"'

# before the new version takes the place of the old one
SCP=1 deploy "the archive is not copied" 1 '' untouched '! called ssh'
CUT=300 deploy "the archive is cut" 1 '' untouched '! called "docker build"'
BUILD=1 deploy "build: failed" 1 '' untouched
OFFLINE=1 deploy "offline checks fail" 1 '' untouched

COMPOSE=2.20.3 deploy "Docker Compose is too old" 1 '' untouched 'says "Docker Compose 2.21"' '! called "docker build"'

# .env: weak and missing passwords are replaced, the others stay; the agent knows its token, so that one is only refused
deploy "passwords: example and missing ones" 0 \
    'sed -i "s/^MCP_DB_PASSWORD=.*/MCP_DB_PASSWORD=changeMeLettersDigitsOnly/; s/^CONNECTOR_TOKEN=.*/CONNECTOR_TOKEN=short/; /^AGENT_RO/d
             s/^INTERNAL_TOKEN=.*/INTERNAL_TOKEN=generate-with-openssl-rand-hex-32/" .env' \
    '[ "$(grep -c "=$(openssl)$" "$T/server/.env")" = 4 ]' '[ "$(grep -c "=$SECRET$" "$T/server/.env")" = 9 ]' \
    '[ "$(grep -c "^MCP_DB_PASSWORD=" "$T/server/.env")" = 1 ]'

for token in generate-with-openssl-rand-hex-32 '"generate-with-openssl-rand-hex-32"' '' '""'; do
    deploy "MCP_TOKEN=$token" 1 "sed -i 's/^MCP_TOKEN=.*/MCP_TOKEN=$token/' .env" untouched \
        'says "MCP_TOKEN"' '! called "docker build"'
done
deploy "no MCP_TOKEN" 1 'sed -i "/^MCP_TOKEN/d" .env' untouched 'says "MCP_TOKEN"' '! called "docker build"'
deploy "MCP_TOKEN: a short one of the owner" 0 \
    'sed -i "s/^MCP_TOKEN=.*/MCP_TOKEN=my-own/" .env' 'grep -qx "MCP_TOKEN=my-own" "$T/server/.env"'
[ -z "$MODES" ] || deploy ".env is closed to other users" 0 'chmod 644 .env' '[ "$(stat -c %a "$T/server/.env")" = 600 ]'

# the folders the app writes to belong to it, docker would make them for root
deploy "folders: none yet" 0 'rm -r data' 'called "chown 10002:10002 data media$"' \
    '[ -d "$T/server/data" ] && [ -d "$T/server/media" ]' \
    '[ -z "$MODES" ] || [ "$(stat -c %a "$T/server/data" "$T/server/media" | uniq)" = 700 ]'

for owner in "70:70 backups" "10002:10002 data media" "10002:10002 secrets" "10002:10002 secrets/master.key secrets/master.pub"; do
    CHOWN="$owner" deploy "chown $owner fails" 1 '' untouched
done

# the key pair: made once; the public one is made again from the private one, never the other way round
deploy "keys: none yet" 0 'rm -r secrets' 'called "reader keygen --dir /secrets"' 'says "WARNING: copy secrets/master.key"' \
    'called "chown 10002:10002 secrets"' 'called "docker run .* -e AGENT_LANG= .* keygen"'
deploy "keys: told in the language of .env" 0 'rm -r secrets; echo "AGENT_LANG=\"en\"  # or uk" >> .env' 'called "docker run .* -e AGENT_LANG=en .* keygen"'
KEYGEN=1 deploy "keys: not made" 1 'rm -r secrets' untouched
deploy "keys: only the private one was kept" 0 'rm secrets/master.pub' '! says WARNING' \
    '[ "$(cat "$T/server/secrets/master.key" "$T/server/secrets/master.pub" | tr "\n" " ")" = "old made " ]' \
    '[ "$(grep -n -m 1 "chown 10002:10002 secrets/master.key" "$LOG" | cut -d: -f1)" -lt "$(grep -n keygen "$LOG" | cut -d: -f1)" ]'
deploy "keys: no private one" 1 'rm secrets/master.key' '! called keygen' 'says "^NOT DEPLOYED: secrets/master.key is missing"' \
    untouched
deploy "keys: directories made by docker" 1 'rm -r secrets/*; mkdir secrets/master.key secrets/master.pub' \
    '! called keygen' untouched
deploy "keys: a directory in place of the private one" 1 'rm secrets/master.key; mkdir secrets/master.key' '! called keygen' \
    'says "^NOT DEPLOYED: secrets/master.key"' untouched

# in its place, but the database is not ready for it
DB='return 1' deploy "the database does not start" 1 '' old_version 'says "starting the database failed"' '! called "force-recreate"'
DB='kill -TERM $$' deploy "killed while the database starts" 1 '' old_version '! called "force-recreate"'
MV="mcp .prev/" deploy "swap: an old folder does not move" 1 '' untouched
MV=".next/reader ." deploy "swap: a new folder does not move" 1 '' untouched
NEED=2 deploy "migrate --check fails" 1 '' old_version 'says "^NOT DEPLOYED: migrate --check failed (exit 2)"' '! called "compose stop"' \
    '! called "reader migrate$"' '! called "force-recreate"'
NEED=3 STOP=1 deploy "stopping fails" 1 '' old_version back_up '! called pg_dump' '! called "reader migrate$"'
NEED=3 DUMP=fail deploy "dump fails" 1 '' old_version back_up '! called "reader migrate$"' '! called "digest [^ ]*$"'
NEED=3 DUMP=empty deploy "dump empty" 1 '' old_version back_up '! called "reader migrate$"'
NEED=3 MIGRATE='return 1' deploy "migrate fails" 1 '' old_version back_up 'called "reader migrate$"' '! called "force-recreate"'
NEED=3 MIGRATE='return 1' DIGEST=1 deploy "migrate fails, digest was running" 1 '' old_version back_up \
    'ran "compose --profile digest stop digest"' 'ran "compose --profile digest start digest"'
# how the migration ended is known to the database only: old files or services must not meet one that was moved
NEED=3 MIGRATE='kill -TERM $$' deploy "killed at the migration, nothing was moved" 1 '' old_version back_up '! called "force-recreate"'
NEED=3 MIGRATE='says_layout 0; kill -TERM $$' deploy "killed at the migration, all was moved" 1 '' new_stays
NEED=3 MIGRATE='says_layout 1; return 1' deploy "the database went away at the migration" 1 '' new_stays
NEED=3 MIGRATE='says_layout 0; return 141' deploy "migrated, but the exit code was lost" 0 '' new_version '! called "compose start"'
# the connection is lost while the services are stopped: they are started again, or the new ones are, with nobody to tell
export BREAKS=1
NEED=3 DUMP=lost deploy "the connection is lost at the dump" 255 '' back_unheard '! called "reader migrate$"'
NEED=3 DUMP=lost DIGEST=1 deploy "the connection is lost at the dump, digest was running" 255 '' back_unheard \
    'ran "compose --profile digest start digest"'
NEED=3 MIGRATE='lost; return 141' deploy "the connection is lost at a migration that fails" 255 '' back_unheard \
    '! called "force-recreate"'
NEED=3 MIGRATE='says_layout 0; lost; return 141' deploy "the connection is lost at the migration" 255 '' new_version \
    '! called "compose start"' 'ran "compose up -d --no-deps --force-recreate $APP"' 'ran "compose up -d --no-deps backup"'
unset BREAKS
NEED=3 deploy "migrated" 0 '' new_version 'called "reader migrate$"' '! called "compose start"' '! called "digest [^ ]*$"'
NEED=3 DIGEST=1 deploy "migrated, digest was running" 0 '' 'ran "compose --profile digest up -d --no-deps --force-recreate digest"'

# a new server: only .env and the owner's folders are there, so there is nothing to go back to
NONE='rm -r reader mcp panel docker-compose.yml'
BUILD=1 deploy "a new server: build fails" 1 "$NONE" untouched '! says "old version"'
DB='return 1' deploy "a new server: the database does not start" 1 "$NONE" new_stays 'says "starting the database failed"'
DB='kill -TERM $$' deploy "a new server: killed while the database starts" 1 "$NONE" new_stays

# what a deploy that was cut off left behind gets neither into the new version nor back into the old one
JUNK='for d in .next .prev; do mkdir -p $d/reader; echo junk > $d/reader/junk.py; done'
deploy "leftovers: deployed" 0 "$JUNK" new_version
DB='return 1' deploy "leftovers: the old version is put back" 1 "$JUNK" old_version

# digest is optional: whether it runs is known only on the server
DIGEST=1 deploy "digest is running" 0 '' 'ran "compose --profile digest up -d --no-deps --force-recreate digest"' '! called "digest stop"'

# after the start
LOGS='collector-1 | ERROR collect: not logged in' deploy "an error at the start" 1 '' new_version 'grep -q "not logged in" "$T/out"' \
    'says "new version is running"' '! says "NOT DEPLOYED"'
DEAD=indexer deploy "a service does not run" 1 '' 'grep -q "NOT RUNNING: indexer restarting" "$T/out"'

wait
cat "$WORK"/case.*
fails=$(cat "$WORK"/case.* | grep -c '^FAIL ')

# every service of the image is recreated by a deploy: a new one must not stay on the old image
services="$(awk '/^services:/ {on = 1; next} /^[a-z]/ {on = 0} !on {next}
    /^  [a-z]+:$/ {name = $1; sub(":", "", name)} /^    image: local\/tg-reader/ {ours[name] = 1} /^    profiles:/ {optional[name] = 1}
    END {for (n in ours) if (!(n in optional)) print n}' "$HERE/docker-compose.yml" | sort)"
if [ "$services" = "$(tr ' ' '\n' <<< "$APP" | sort)" ]; then echo "ok   APP has every service"
else echo "FAIL APP of deploy.sh is not the services of docker-compose.yml:" $services; fails=$((fails+1)); fi

# a stop, which is a part of every deploy, reaches these: python as the first process of a container ignores it
for s in indexer recognizer; do
    if sed -n "/^  $s:$/,/^  [a-z]*:$/{/^    init: true/p}" "$HERE/docker-compose.yml" | grep -q .; then echo "ok   $s is told to stop"
    else echo "FAIL $s has no init: it is killed 10 seconds after it was told to stop"; fails=$((fails+1)); fi
done

# --- the api id step alone ---
API="$(sed -n '/^# api id step/,/^# end of api id step/p' "$HERE/deploy.sh")"
[ -n "$API" ] || { echo "api id step not found in deploy.sh"; exit 1; }
api() {   # name, .env before, data/session.api ("-": none), .env after without blank lines; run twice
    local dir; dir="$(mktemp -d)"; mkdir "$dir/data"
    printf '%s' "$2" > "$dir/.env"; chmod 640 "$dir/.env"
    [ "$3" = - ] || printf '%s' "$3" > "$dir/data/session.api"
    (cd "$dir" && bash -c "set -euo pipefail; $API" > out 2>&1 && cp .env once \
        && bash -c "set -euo pipefail; $API" >> out 2>&1 && cmp once .env >> out) || { echo "FAIL $1: exit"; fails=$((fails+1)); return; }
    if [ "$(grep -v '^$' "$dir/.env")" != "$4" ] || { [ -n "$MODES" ] && [ "$(stat -c %a "$dir/.env")" != 640 ]; } \
        || grep -q "12345\|0a1b2c" "$dir/out" || ls "$dir"/.env.* > /dev/null 2>&1; then
        echo "FAIL $1"; fails=$((fails+1)); return
    fi
    echo "ok   $1"
}
MOVED=$'A=1\nTG_API_ID=12345\nTG_API_HASH=0a1b2c'
api "api id moved" $'A=1' '12345 0a1b2c' "$MOVED"
api "api id: empty lines replaced" $'TG_API_ID=\nA=1\nTG_API_HASH=\n' '12345 0a1b2c' "$MOVED"
api "api id: half of it replaced" $'TG_API_ID=9\nA=1\n' '12345 0a1b2c' "$MOVED"
api "api id: set already" $'TG_API_ID=9\nTG_API_HASH=ff\n' '12345 0a1b2c' $'TG_API_ID=9\nTG_API_HASH=ff'
api "api id: no file" $'A=1\n' - 'A=1'
api "api id: broken file" $'A=1\n' '12345 0a1b2c $(x)' 'A=1'

# interrupted or failed before the new file is in place: .env as it was, no copy of the secrets left
for how in 'return 1' 'kill -TERM $$; command sleep 1' 'kill -HUP $$; command sleep 1'; do
    dir="$(mktemp -d)"; mkdir "$dir/data"; echo A=1 > "$dir/.env"; printf '12345 0a1b2c' > "$dir/data/session.api"
    if (cd "$dir" && bash -c "set -euo pipefail; mv() { $how; }; $API"$'\n'"echo REACHED_END" > out 2>&1) \
        || grep -q REACHED_END "$dir/out" || [ "$(cat "$dir/.env")" != A=1 ] || ls "$dir"/.env.* > /dev/null 2>&1; then
        echo "FAIL api id interrupted: $how"; fails=$((fails+1))
    else echo "ok   api id interrupted: $how"; fi
done

# --- starting services alone ---
UP="$(sed -n '/^# start step/,/^# end of start step/p' "$HERE/deploy.sh")"
[ -n "$UP" ] || { echo "start step not found in deploy.sh"; exit 1; }
if grep -n '^ *docker compose up' "$HERE/deploy.sh"; then echo "FAIL up outside start()"; fails=$((fails+1)); fi
start_case() {   # name, exit code of docker, its stderr, wanted exit code, text the owner must see ("": nothing)
    local dir; dir="$(mktemp -d)"
    printf '%s\n' "$3" > "$dir/stderr"
    (cd "$dir" && RC="$2" bash -c "set -euo pipefail; docker() { echo \"docker \$*\" > log; cat stderr >&2; return \$RC; }
$UP
start 'the app' --no-deps collector; echo REACHED_END" > out 2> err)
    local got=$?
    if [ "$got" != "$4" ] || ! grep -qx 'docker compose up -d --no-deps collector' "$dir/log" || grep -q s3cret "$dir/out" "$dir/err" \
        || { [ -n "$5" ] && ! grep -q "$5" "$dir/err"; } || { [ -z "$5" ] && [ -s "$dir/err" ]; } \
        || { [ "$got" != 0 ] && grep -q REACHED_END "$dir/out"; }; then
        echo "FAIL $1 (exit $got)"; cat "$dir/err"; fails=$((fails+1)); return
    fi
    echo "ok   $1"
}
start_case "up: started" 0 'Container started, s3cret' 0 ''
start_case "up: address taken" 1 $'s3cret\nError response from daemon: Address already in use' 1 'docker network inspect'
start_case "up: other daemon error" 1 $'s3cret\nError response from daemon: no such image' 1 'no such image'
start_case "up: daemon error in the words of compose" 1 \
    $'s3cret\nfailed to create network tg-reader_internal: Error response from daemon: Pool overlaps with other one' 1 'Pool overlaps'
start_case "up: no network of the proxy" 1 $'s3cret\nnetwork tgmcp_edge declared as external, but could not be found' 1 \
    '^network tgmcp_edge declared as external, but could not be found$'
start_case "up: .env quoted next to the words of compose" 1 \
    'failed to read .env: line 3: s3cret network a declared as external, but could not be found' 1 'NOT DEPLOYED: starting the app failed'
start_case "up: .env quoted by compose" 1 'failed to read .env: line 3: unexpected character in "s3cret"' 1 'NOT DEPLOYED: starting the app failed'

# --- the backup service of docker-compose.yml alone: its script, pg_dump and psql that fail the first times ---
BACKUP="$(awk '/^  backup:/ {s = 1} s && /^      - \|$/ {on = 1; next} on && /^    [a-z]/ {exit} on' "$HERE/docker-compose.yml" \
    | sed 's/\$\$/$/g')"
[ -n "$BACKUP" ] || { echo "the script of backup not found in docker-compose.yml"; exit 1; }
backup() {   # name, times pg_dump fails, times psql fails, wanted pauses, wanted files besides pre-migration.dump
    local dir files; dir="$(mktemp -d)"; mkdir "$dir/b"
    touch -d '20 days ago' "$dir/b/reader-old.dump" "$dir/b/reader-old.dump.part" "$dir/b/pre-migration.dump"
    touch -d '10 days ago' "$dir/b/reader-recent.dump"
    (cd "$dir" && KEEP_DAYS=14 sh -c "
        fail() { n=\$(cat \$1 2>/dev/null || echo 0); echo \$((n+1)) > \$1; [ \$n -lt \$2 ]; }
        pg_dump() { for last; do :; done; echo x > \"\$last\"; if fail dumps $2; then return 1; fi; }
        psql() { if fail marks $3; then return 1; fi; }
        sleep() { echo \$1 >> pauses; [ \$(wc -l < pauses) -lt $(wc -w <<< "$4") ] || exit 0; }
        ${BACKUP//\/backups/b}" > out 2>&1)
    files="$(ls "$dir/b" | sed 's/reader-20[0-9-]*\.dump$/new/' | grep -v '^pre-migration.dump$' | sort | tr '\n' ' ')"
    if [ "$(tr '\n' ' ' < "$dir/pauses")" != "$4 " ] || [ "$files" != "$5 " ] || [ ! -e "$dir/b/pre-migration.dump" ]; then
        echo "FAIL $1: pauses $(tr '\n' ' ' < "$dir/pauses"), files $files"; cat "$dir/out"; fails=$((fails+1)); return
    fi
    echo "ok   $1"
}
backup "backup: done, old copies go" 0 0 "600 86400" "new reader-recent.dump"
backup "backup: the database is away for days, nothing goes" 99 0 "600 900 900 900" "reader-old.dump reader-recent.dump"
backup "backup: again soon after a failure" 1 0 "600 900 86400" "new reader-recent.dump"
backup "backup: the mark is written on the second try" 0 1 "600 60 86400" "new reader-recent.dump"
backup "backup: no mark, still one copy a day" 0 99 "600 60 60 60 60 60 86400" "new reader-recent.dump"

# an empty WORK_FOLDERS has to reach the services empty: every saved folder counts as work then
folders="$(sed -n 's/^  WORK_FOLDERS: //p' "$HERE/docker-compose.yml")"
if [ -z "$(WORK_FOLDERS="" bash -c "echo $folders")" ]; then echo "ok   empty WORK_FOLDERS stays empty"
else echo "FAIL empty WORK_FOLDERS is replaced: $folders"; fails=$((fails+1)); fi

if [ "$fails" = 0 ]; then echo "deploy failure checks passed"; else echo "$fails failed"; exit 1; fi
