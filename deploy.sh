#!/bin/bash
# Copy code to the server (DEPLOY_HOST, an ssh alias), build and test it aside, put it in place of the old version,
# restart the app containers once, check they are up.
# Until the database is ready for the new version, a failure leaves the old files and image in place or puts them back:
# a `docker compose up` by hand must not mix the new settings with the old image. The new ones stay where there was no
# old version, and after a migration that was cut off, unless the database says that nothing was moved.
# data/ and media/ are created for the app user, nothing inside them is touched; pgdata/ belongs to its container.
# .env becomes readable by its owner only. Written to it: role passwords and tokens between services, generated where one
# is missing, a placeholder or not 16+ letters and digits (the collector sets the passwords in the db); TG_API_ID and
# TG_API_HASH from data/session.api, once.
# secrets/: the key pair is generated only when neither key file exists, a missing master.pub is made from master.key;
# a missing master.key stops the deploy.
# A database still in the single-owner layout: services stopped, full dump to backups/pre-migration-*.dump, migrate;
# a failed dump or migration, or a connection lost meanwhile, starts the old services again (the database is unchanged)
# and stops the deploy.
# db is recreated only when its compose settings changed (a short restart of the database).
set -euo pipefail
cd "$(dirname "$0")"
FILES="reader mcp tests schema panel Dockerfile docker-compose.yml requirements.lock requirements.txt .dockerignore deploy.sh LICENSE NOTICE pyproject.toml"
COPYFILE_DISABLE=1 tar czf /tmp/tgr-deploy.tgz --exclude __pycache__ --exclude panel/node_modules --exclude panel/dist $FILES
HOST="${DEPLOY_HOST:?set DEPLOY_HOST=<ssh alias>}"; DIR="${DEPLOY_DIR:-/opt/stacks/tg-reader}"
scp -q /tmp/tgr-deploy.tgz "$HOST":/tmp/tgr-deploy.tgz || {
    rm -f /tmp/tgr-deploy.tgz; echo "NOT DEPLOYED: the archive was not copied, nothing was changed" >&2; exit 1; }
rm -f /tmp/tgr-deploy.tgz
ssh "$HOST" DIR="$DIR" bash -s <<'REMOTE'
set -euo pipefail
cd "$DIR"
APP="collector connector mcp notifier indexer admin recognizer courier"
give_up() {   # until the swap below: the files, image and services in use are as they were
    rm -rf .next /tmp/tgr-deploy.tgz
    echo "NOT DEPLOYED: $1; the version in use, if there is one, was not touched and keeps running" >&2
    exit 1
}
trap 'give_up "see the error above"' ERR
value() { grep "^$1=" .env | tail -n 1 | cut -d= -f2- || true; }   # what .env says about the variable

compose="$(docker compose version --short < /dev/null || true)"   # an older one cannot `ps --format` as below
[ "$(printf '2.21\n%s\n' "${compose#v}" | sort -V | head -n 1)" = 2.21 ] \
    || give_up "Docker Compose 2.21 or newer is needed, here it is ${compose:-not found}"
chmod 600 .env
token="$(value MCP_TOKEN)"; token="${token//[\"\' ]/}"   # known to the agent: never generated here
if [ -z "$token" ] || [[ "$token" == generate-with* ]]; then
    give_up "MCP_TOKEN in .env is empty or still the example, anyone could read the chats with it: openssl rand -hex 24"
fi

rm -rf .next; mkdir .next
# tar of macOS leaves attributes GNU tar complains about: its words matter only when it fails
err="$(tar xzf /tmp/tgr-deploy.tgz --no-same-owner -C .next 2>&1)" || { echo "$err" >&2; give_up "the archive is damaged"; }
rm /tmp/tgr-deploy.tgz
find .next -name '._*' -delete
chown -R root:root .next
docker build -q -t local/tg-reader:next .next < /dev/null > /dev/null || give_up "the image was not built"
# the code is checked, not this server: no .env, no network
docker run --rm --network none --read-only --tmpfs /tmp --cap-drop ALL -e PYTHONPATH=/app \
    -v "$PWD/.next/tests:/app/tests:ro" --entrypoint python local/tg-reader:next tests/check.py < /dev/null \
    || give_up "the offline checks failed"
# role passwords the collector sets on start, and the tokens between services: generated when missing or still the
# .env.example placeholder
for v in MCP_DB_PASSWORD INDEXER_DB_PASSWORD AGENT_RO_PASSWORD ADMIN_DB_PASSWORD RECOGNIZER_DB_PASSWORD \
         CONNECTOR_DB_PASSWORD COURIER_DB_PASSWORD CONNECTOR_TOKEN INTERNAL_TOKEN; do
    val="$(value "$v")"
    if ! [[ "$val" =~ ^[A-Za-z0-9]{16,}$ ]] || [[ "${val,,}" == changeme* ]]; then
        sed -i "/^$v=/d" .env
        printf '\n%s=%s\n' "$v" "$(openssl rand -hex 24)" >> .env
    fi
done
# start step (tests/deploy_failure.sh runs this part)
start() {   # what it is, arguments of docker compose up -d; a failure is explained and stops the deploy
    local what="$1" err; shift
    if err="$(docker compose up -d "$@" < /dev/null 2>&1 > /dev/null)"; then return 0; fi
    # only what the daemon says and two lines of compose itself: another one may quote .env
    grep -oE -e 'Error response from daemon: .*' -e '^dependency failed to start: .*' \
        -e '^network [^ ]+ declared as external, but could not be found' <<< "$err" | sed 's/ *$//' | sort -u >&2 || true
    if grep -qi 'address already in use' <<< "$err"; then
        echo "A fixed address of docker-compose.yml (10.250.12.10, .11, .13 or EDGE_*_IP) is taken by another container:" \
             "docker network inspect shows by which. Stop it, deploy again, then start it: it gets another address" >&2
    fi
    echo "NOT DEPLOYED: starting $what failed, some services may be stopped or still old. See: docker compose ps -a" >&2
    exit 1
}
# end of start step
# api id step (tests/deploy_failure.sh runs this part)
# the application of my.telegram.org: `login` left it in data/session.api, the connector reads it from .env. The values
# are never printed, and only shell builtins get them: arguments of a program are visible in ps.
if ! { grep -q '^TG_API_ID=.' .env && grep -q '^TG_API_HASH=.' .env; } && [ -f data/session.api ]; then
    api_id=""; api_hash=""; extra=""
    read -r api_id api_hash extra < data/session.api || true   # the file has no newline at the end
    if [[ "$api_id" =~ ^[0-9]+$ && "$api_hash" =~ ^[A-Za-z0-9]+$ && -z "$extra" ]]; then
        new=""
        trap '[ -z "$new" ] || rm -f "$new"' EXIT   # a copy of the secrets never stays behind
        trap 'exit 1' HUP INT TERM
        new="$(mktemp .env.XXXXXX)"
        cp -p .env "$new"   # owner and permissions
        { grep -v '^TG_API_\(ID\|HASH\)=' .env || true; printf '\nTG_API_ID=%s\nTG_API_HASH=%s\n' "$api_id" "$api_hash"; } > "$new"
        mv -f "$new" .env
        trap - EXIT HUP INT TERM
        echo "TG_API_ID and TG_API_HASH moved from data/session.api to .env"
    else
        echo "WARNING: data/session.api is not readable as an API id and hash: set TG_API_ID and TG_API_HASH in .env" >&2
    fi
    unset api_id api_hash extra
fi
# end of api id step
grep -q '^POSTGRES_PASSWORD=change-me$' .env && echo "WARNING: POSTGRES_PASSWORD is still the example value" >&2
# each command on its own: in a chain of && a failure of all but the last one goes unnoticed
mkdir -p backups; chown 70:70 backups; chmod 700 backups   # pg_dump runs as postgres (uid 70)
find backups \( -name 'reader-*.dump' -o -name 'pre-migration-*.dump' \) -exec chmod 600 {} +   # made before umask 077
mkdir -p data media; chown 10002:10002 data media; chmod 700 data media   # docker would make them for root
# key pair of sealed secrets (docs/security.md): read by the app user (uid 10002), the private key only by the collector
mkdir -p secrets; chown 10002:10002 secrets; chmod 700 secrets
if [ ! -e secrets/master.pub ] && [ ! -d secrets/master.key ]; then
    kept=""
    if [ -f secrets/master.key ]; then kept=yes; chown 10002:10002 secrets/master.key; fi   # keygen has to read it
    lang="$(value AGENT_LANG)"; lang="${lang%%#*}"; lang="${lang//[\"\' ]/}"   # AGENT_LANG="en"  # as compose reads it
    docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges:true \
        -e AGENT_LANG="$lang" -v "$PWD/secrets:/secrets" --entrypoint python local/tg-reader:next -m reader keygen --dir /secrets < /dev/null \
        || give_up "the key pair was not made"
    [ -n "$kept" ] || echo "WARNING: copy secrets/master.key offline" >&2
fi
# a bind mount of a missing file makes docker create a directory in its place: never start with one
for f in master.key master.pub; do
    if [ -d "secrets/$f" ] || [ ! -f "secrets/$f" ]; then
        echo "Put master.key back from the offline copy (an empty directory: rmdir it first), master.pub is made from" \
             "it, see docs/operations.md" >&2
        give_up "secrets/$f is missing or is a directory"
    fi
done
chown 10002:10002 secrets/master.key secrets/master.pub; chmod 600 secrets/master.key; chmod 644 secrets/master.pub

# the swap: the new files and image take their places, the old ones wait in .prev until the database is ready
new_files="$(ls -A .next)"   # names of FILES, no spaces in them
old_image="$(docker image inspect -f '{{.Id}}' local/tg-reader:latest < /dev/null 2>/dev/null || true)"
first=""; [ -e docker-compose.yml ] || first=yes
migrating=""   # set while only the database knows which of the two versions fits it
STOPPED=""; digest_up=""   # what was running and has to run again
layout() {   # what the database is in: 0 the layout of the new version, 3 the single-owner one
    docker compose run --rm -T --no-deps -e DATABASE_URL --entrypoint python mcp -m reader migrate --check < /dev/null
}
put_back() {
    set +e; trap '' HUP INT TERM PIPE   # when the connection is lost, writing to it must not end this half-way
    local stay="" also=""
    if [ -n "$first" ]; then stay="there was no version here before"
    elif [ -n "$migrating" ]; then
        layout > /dev/null 2>&1   # docker dies of such a write whatever is said above: its words go elsewhere first
        # the new version waits in front of a database that was not moved, the old one would spoil one that was
        [ $? = 3 ] || stay="the database is already moved or does not answer"
    fi
    if [ -n "$stay" ]; then
        rm -rf .next .prev
        echo "NOT DEPLOYED: $stay, so the new files and image stay, some services may be stopped. Deploy again" >&2
        return
    fi
    for f in $new_files; do
        [ -e ".next/$f" ] || rm -rf "$f"   # the swap may have stopped halfway
        [ ! -e ".prev/$f" ] || mv ".prev/$f" .
    done
    [ -z "$old_image" ] || docker tag "$old_image" local/tg-reader:latest < /dev/null
    rm -rf .next .prev
    if [ -n "$STOPPED" ]; then   # the stopped containers still have the old image and the database is unchanged
        rm -f "backups/$dump.part"
        for s in $STOPPED; do start_again start "$s"; done   # one of them may have no container
        [ -z "$digest_up" ] || start_again --profile digest start digest
        also=", the old services were started again"
    fi
    echo "NOT DEPLOYED: the files and the image of the old version are in place again$also." \
         "If one of its services is stopped: docker compose up -d" >&2
}
start_again() { local err; err="$(docker compose "$@" < /dev/null 2>&1)" || echo "$err" >&2; }
rm -rf .prev; mkdir .prev
trap - ERR; trap put_back EXIT; trap 'exit 1' HUP INT TERM PIPE
for f in $new_files; do
    [ ! -e "$f" ] || mv "$f" .prev/
    mv ".next/$f" .
done
docker tag local/tg-reader:next local/tg-reader:latest < /dev/null
start "the database" --remove-orphans --wait db   # recreated only if its config changed
# the single-owner database (everything in public) moves into u_1/acc_1 once (reader/migrate.py)
export DATABASE_URL="postgresql://reader:$(value POSTGRES_PASSWORD)@db:5432/reader"
rc=0; layout || rc=$?
# digest is a profile, off by default: only whether it runs right now tells that it is used
digest_up="$(docker compose --profile digest ps -q --status running digest < /dev/null 2>/dev/null || true)"
if [ "$rc" = 3 ]; then
    dump="pre-migration-$(date -u +%Y%m%d-%H%M%S).dump"
    STOPPED="$APP backup"   # backup's daily pg_dump would hold locks the migration waits for
    not_deployed() { echo "NOT DEPLOYED: $1; the database is unchanged. See docs/operations.md" >&2; exit 1; }
    docker compose stop $STOPPED < /dev/null || not_deployed "stopping the services failed"
    if [ -n "$digest_up" ]; then
        docker compose --profile digest stop digest < /dev/null || not_deployed "stopping digest failed"
    fi
    docker compose run --rm -T --no-deps --entrypoint sh backup -c \
        'umask 077; pg_dump -h db -U reader -d reader -Fc -f "/backups/$1.part" && mv "/backups/$1.part" "/backups/$1"' \
        sh "$dump" < /dev/null || not_deployed "the dump before the migration failed"
    test -s "backups/$dump" || not_deployed "the dump before the migration is missing or empty"
    echo "full dump before the migration: backups/$dump"
    migrating=yes   # the exit code may be lost together with the connection: the database is asked then
    docker compose run --rm -T --no-deps -e DATABASE_URL --entrypoint python mcp -m reader migrate < /dev/null \
        || layout > /dev/null 2>&1 || {
            if [ $? = 3 ]; then migrating=""; not_deployed "migration failed"; fi
            exit 1
        }
elif [ "$rc" != 0 ]; then
    echo "NOT DEPLOYED: migrate --check failed (exit $rc)" >&2
    exit 1
fi
trap - EXIT HUP INT TERM PIPE   # from here on only the new version fits the database
rm -rf .next .prev
unset DATABASE_URL
start "the gateway" --no-deps --force-recreate gateway  # re-reads its config template
# mcp uses the image by tag: compose does not notice a rebuild, so the app containers are recreated explicitly
start "the services" --no-deps --force-recreate $APP
start "the backup" --no-deps backup
if [ -n "$digest_up" ]; then   # the old image would not fit the database
    docker compose --profile digest up -d --no-deps --force-recreate digest < /dev/null 2>/dev/null \
        || echo "WARNING: digest did not start: docker compose --profile digest up -d digest" >&2
fi
sleep 20
docker compose ps --format '{{.Service}}: {{.Status}}' < /dev/null
bad=$(docker compose ps --format '{{.Service}} {{.State}}' < /dev/null | grep -v ' running' || true)
if [ -n "$bad" ]; then echo "NOT RUNNING: $bad"; docker compose logs --tail 30 $APP < /dev/null; exit 1; fi
# the whole logs: they begin with this deploy, and a sign-in that failed did so in the first seconds
if docker compose logs $APP < /dev/null 2>&1 | grep -E 'ERROR|Traceback|refused'; then
    echo "The new version is running, but with the errors above" >&2
    exit 1
fi
echo "deploy ok"
REMOTE
