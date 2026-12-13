#!/bin/sh

set -e

# A stray environment override (an orchestrator's persisted .env, a leftover
# manual "docker run -e", etc.) can shadow the image's own VERSION/COMMIT_SHA
# and make every VERSION/COMMIT_SHA reader in this container -- this script,
# Django's own settings, the startup-status sidecar -- silently misreport
# which build is actually running. This file is baked into the image and
# cannot be shadowed that way, so it is authoritative here whenever present;
# exporting it early means every later reader, including child processes,
# sees the corrected value.
if [ -f /etc/floppy-build-info ]; then
    . /etc/floppy-build-info
    export VERSION COMMIT_SHA
fi

# The packaged runtime wrapper passes the already-resolved public listener.
# Direct entrypoint use can omit it; the recovery server then uses the same
# local resolver itself if database recovery is needed.
RUNTIME_SERVER_PORT=${1:-}

# Keep the application virtual environment first even if an orchestrator
# restores a stale PATH. A matching entry later in PATH is not sufficient,
# because an earlier system Python would still be selected (issue #762).
if [ -d "/opt/venv/bin" ]; then
    VIRTUAL_ENV="/opt/venv"
elif [ -d "/floppy/.venv/bin" ]; then
    VIRTUAL_ENV="/floppy/.venv"
elif [ -n "$VIRTUAL_ENV" ] && [ -d "$VIRTUAL_ENV/bin" ] && [ "$VIRTUAL_ENV" != "$PWD/.venv" ]; then
    VIRTUAL_ENV="$VIRTUAL_ENV"
else
    VIRTUAL_ENV=""
fi

if [ -n "$VIRTUAL_ENV" ]; then
    case "$PATH" in
        "$VIRTUAL_ENV/bin"|"$VIRTUAL_ENV/bin:"*) ;;
        *) PATH="$VIRTUAL_ENV/bin${PATH:+:$PATH}" ;;
    esac
    export VIRTUAL_ENV PATH
fi

# Point the operator at the diagnostic at the moment it is needed, which is the
# only moment they are reading these lines. The two forms are not
# interchangeable: "docker exec" needs a running container, so it works while
# startup is parked and fails with "Container is restarting" once a path exits
# and a restart policy takes over. Each failure below prints the form that works
# for it.
# HOSTNAME is the Docker container ID, which is stable for the life of one
# container but changes on every recreation, so a command captured from an
# earlier log becomes unusable. HOST_CONTAINERNAME (set by the orchestrator,
# e.g. Unraid) or the Compose service name survive recreation and stay valid.
PREFLIGHT_HINT_EXEC="For a full diagnosis run: docker exec ${HOST_CONTAINERNAME:-floppy} python manage.py floppy_preflight"
PREFLIGHT_HINT_RUN="For a full diagnosis run: docker compose run --rm floppy python manage.py floppy_preflight"

reject_unsafe_managed_directory() {
    managed_name=$1
    managed_dir=$2
    case "$managed_dir" in
        /|/bin|/boot|/dev|/etc|/home|/lib|/lib32|/lib64|/libx32|/media|/mnt|/opt|/proc|/root|/run|/sbin|/srv|/sys|/tmp|/usr|/var|/usr/bin|/usr/include|/usr/lib|/usr/lib32|/usr/lib64|/usr/libx32|/usr/local|/usr/sbin|/usr/share|/usr/src|/var/backups|/var/cache|/var/lib|/var/local|/var/lock|/var/log|/var/mail|/var/opt|/var/spool|/var/tmp)
            echo "[entrypoint] ${managed_name} must resolve to a dedicated directory, not system directory ${managed_dir}." >&2
            exit 1
            ;;
    esac
}

DATA_DIR_INPUT=${FLOPPY_DATA_DIR:-/floppy/db}
DATA_DIR=$(python -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve())' "$DATA_DIR_INPUT")
LOG_DIR_INPUT=${LOG_DIR:-${DATA_DIR}/logs}
LOG_DIR_PATH=$(python -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve())' "$LOG_DIR_INPUT")
BACKUP_DIR_INPUT=${BACKUP_DIR:-/floppy/backups}
BACKUP_DIR_PATH=$(python -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve())' "$BACKUP_DIR_INPUT")

reject_unsafe_managed_directory FLOPPY_DATA_DIR "$DATA_DIR"
reject_unsafe_managed_directory LOG_DIR "$LOG_DIR_PATH"
reject_unsafe_managed_directory BACKUP_DIR "$BACKUP_DIR_PATH"

# Check the mounts with the shell, before anything imports Django.
#
# A read-only or wrongly owned mount is the most common reason a container will
# not start, and it is the one failure floppy_preflight cannot report: Django
# opens its log file while it loads settings, so the process dies with a
# traceback before the command runs. Test it here, where a clear message is
# still possible, and say which directory and which fix.
# Name an unwritable directory before Django loads.
#
# This reports and never stops. The gates that follow already stop: the
# ownership step exits when it cannot chown the data directory, and Django
# raises when it cannot create the generated secret. What neither of them gives
# is a readable line for the log directory, because Django opens its log file
# while it loads settings, so the process dies with a logging traceback before
# any of Floppy's own messages appear. This is that line.
#
# Reporting rather than exiting also keeps the check harmless: a pre-check that
# can fail a start which would otherwise have worked is worse than no check.
warn_when_not_writable() {
    name=$1
    directory=$2
    if [ ! -d "$directory" ]; then
        # Absent is normal on a first start. Django creates both of these.
        return 0
    fi
    probe="${directory}/.floppy-write-probe.$$"
    if ! (: > "$probe") 2>/dev/null; then
        echo "[entrypoint] WARNING: ${name} ${directory} is not writable." >&2
        echo "[entrypoint] The mount is read-only, or it belongs to another user. Give it to PUID=${PUID:-1000} PGID=${PGID:-1000} on the host. Startup will fail until then." >&2
        return 0
    fi
    rm -f "$probe"
    return 0
}

warn_when_not_writable FLOPPY_DATA_DIR "$DATA_DIR"
warn_when_not_writable LOG_DIR "$LOG_DIR_PATH"
warn_when_not_writable BACKUP_DIR "$BACKUP_DIR_PATH"

RUNNING_AS_ROOT=false
if [ "$(id -u)" = 0 ]; then
    RUNNING_AS_ROOT=true
else
    # These are persistent mounts; never attempt ownership repair without root.
    for directory in "$DATA_DIR" "$LOG_DIR_PATH" "$BACKUP_DIR_PATH"; do
        if ! mkdir -p -- "$directory" 2>/dev/null || [ ! -w "$directory" ]; then
            echo "[entrypoint] ${directory} must be writable by container UID $(id -u) and GID $(id -g). Fix the mount permissions." >&2
            exit 1
        fi
    done
fi

# Safe identifiers only, so this line can be pasted into a bug report without
# redaction. Correlates a log against the image that produced it, and against
# a specific container instance when HOSTNAME/HOST_CONTAINERNAME diverge.
echo "[entrypoint] Floppy runtime: version=${VERSION:-unknown} commit=${COMMIT_SHA:-unknown} hostname=${HOSTNAME:-unknown} container_name=${HOST_CONTAINERNAME:-floppy}" >&2

# Hold the public port with a fast 503 while the database is prepared. The
# snapshot and migrations below can take minutes on a release that migrates, and
# Nginx does not exist until they finish, so a proxy in front would otherwise
# time out (Cloudflare 522) instead of getting an answer it can retry. Only the
# packaged launcher supplies the port; a direct entrypoint run skips this.
STARTING_SERVER_PID=
start_starting_server() {
    if [ -n "$RUNTIME_SERVER_PORT" ]; then
        python -m config.startup_server "$RUNTIME_SERVER_PORT" &
        STARTING_SERVER_PID=$!
    fi
}
# Release the port for the recovery page or Nginx. Waits so the socket is closed
# before the next listener binds.
stop_starting_server() {
    if [ -n "$STARTING_SERVER_PID" ]; then
        kill "$STARTING_SERVER_PID" 2>/dev/null || :
        wait "$STARTING_SERVER_PID" 2>/dev/null || :
        STARTING_SERVER_PID=
    fi
}
start_starting_server

# Floppy (Bundled) image only: bring up the embedded PostgreSQL and Valkey and
# point DB_*/REDIS_URL at them before anything reads those settings.
if [ "${FLOPPY_BUNDLED:-false}" = true ]; then
    . /bundled-services.sh
    bundled_start
fi

SKIP_SQLITE_MIGRATIONS=false
if [ -z "$DB_HOST" ]; then
    SQLITE_ADMISSION_TIMEOUT=${FLOPPY_SQLITE_ADMISSION_TIMEOUT:-120}
    case "$SQLITE_ADMISSION_TIMEOUT" in
        ''|*[!0-9]*)
            echo "[entrypoint] FLOPPY_SQLITE_ADMISSION_TIMEOUT must be a positive whole number of seconds; got '${SQLITE_ADMISSION_TIMEOUT}'." >&2
            exit 1
            ;;
    esac
    case "$SQLITE_ADMISSION_TIMEOUT" in
        *[1-9]*) ;;
        *)
            echo "[entrypoint] FLOPPY_SQLITE_ADMISSION_TIMEOUT must be greater than zero; got '${SQLITE_ADMISSION_TIMEOUT}'." >&2
            exit 1
            ;;
    esac

    DB_FILE_INPUT=${FLOPPY_DB_PATH:-"${DATA_DIR_INPUT}/db.sqlite3"}
    DB_FILE=$(python -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve())' "$DB_FILE_INPUT")
    DB_PARENT=$(python -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).parent)' "$DB_FILE")

    reject_unsafe_managed_directory FLOPPY_DB_PATH "$DB_PARENT"
    if [ "$RUNNING_AS_ROOT" = false ] && \
       { ! mkdir -p -- "$DB_PARENT" 2>/dev/null || [ ! -w "$DB_PARENT" ]; }; then
        echo "[entrypoint] SQLite directory ${DB_PARENT} must be writable by container UID $(id -u) and GID $(id -g). Fix the mount permissions." >&2
        exit 1
    fi

    run_sqlite_admission() {
        admission_attempt=1
        while :; do
            echo "[entrypoint] Checking SQLite startup admission for ${DB_FILE} (${SQLITE_ADMISSION_TIMEOUT}s deadline; attempt ${admission_attempt}/2)" >&2
            integrity_status=0
            timeout -k 5 "$SQLITE_ADMISSION_TIMEOUT" python manage.py sqlite_startup &
            integrity_pid=$!
            wait "$integrity_pid" || integrity_status=$?
            case "$integrity_status" in
                124|143)
                    if [ "$admission_attempt" -eq 1 ]; then
                        echo "[entrypoint] SQLite admission timed out after ${SQLITE_ADMISSION_TIMEOUT}s (exit ${integrity_status}); retrying once." >&2
                        admission_attempt=2
                        continue
                    fi
                    ;;
            esac
            return "$integrity_status"
        done
    }

    # Admit ordinary restarts using bounded schema/history/incident reads.
    # Pending migrations require explicit snapshot-based preparation. Repairs
    # remain an offline, incident-scoped maintenance action.
    if [ -f "$DB_FILE" ]; then
        while :; do
            integrity_status=0
            integrity_pid=
            # Admission reads only schema/history and incident sidecars. Full
            # verification is separate maintenance, never this startup child.
            trap 'kill "$integrity_pid" 2>/dev/null || :; wait "$integrity_pid" 2>/dev/null || :; exit 0' TERM INT
            if [ -f "$DB_FILE.integrity.decision" ] || [ -n "$FLOPPY_SQLITE_CONFLICT_ACTION" ]; then
                echo "[entrypoint] Applying requested offline SQLite recovery (one-hour deadline); services remain stopped" >&2
                python manage.py sqlite_startup --recover &
                integrity_pid=$!
                wait "$integrity_pid" || integrity_status=$?
            fi
            if [ "$integrity_status" -eq 0 ]; then
                run_sqlite_admission || integrity_status=$?
            fi
            if [ "$integrity_status" -eq 11 ]; then
                # Migrations pending and no snapshot: take one now (services are
                # not running yet), structural check only; the relational scan
                # runs after startup. FLOPPY_SQLITE_AUTO_SNAPSHOT=false keeps
                # the manual --prepare-migrations requirement.
                integrity_status=11
                if [ "${FLOPPY_SQLITE_AUTO_SNAPSHOT:-true}" != "false" ]; then
                    echo "[entrypoint] Taking a recovery snapshot before migrations" >&2
                    integrity_status=0
                    python manage.py sqlite_startup --prepare-migrations --fast --timeout 3600 &
                    integrity_pid=$!
                    wait "$integrity_pid" || integrity_status=$?
                    if [ "$integrity_status" -eq 0 ]; then
                        run_sqlite_admission || integrity_status=$?
                    fi
                fi
            fi
            trap - TERM INT
            if [ "$integrity_status" -eq 10 ]; then
                SKIP_SQLITE_MIGRATIONS=true
                break
            fi
            if [ "$integrity_status" -eq 0 ]; then
                break
            fi
            case "$integrity_status" in
                124|143)
                    echo "[entrypoint] SQLite admission exceeded ${SQLITE_ADMISSION_TIMEOUT}s after two attempts (last exit ${integrity_status}); inspect storage/locks, or raise FLOPPY_SQLITE_ADMISSION_TIMEOUT if this host is slow. Startup is paused before migrations and services." >&2
                    ;;
                *)
                    echo "[entrypoint] SQLite startup is paused because the integrity check failed; migrations and services were not started. The container will remain unhealthy and idle." >&2
                    ;;
            esac
            # The container stays up while it is parked, so "exec" can attach.
            echo "[entrypoint] ${PREFLIGHT_HINT_EXEC}" >&2
            echo "[entrypoint] To fix: https://github.com/dannyvfilms/Floppy/blob/latest/docs/sqlite-startup-recovery.md (docker exec <container> python manage.py sqlite_startup --prepare-migrations)" >&2
            decision_file="${DB_FILE}.integrity.decision"
            # The check above consumes a choice it can act on. Anything left is
            # stale, and a stale file would defeat the parking guard below and
            # spin this loop without a bound. Clear it before serving the page,
            # so only a choice made in this pass can resume startup.
            rm -f "$decision_file"
            parking_pid=
            trap 'kill "$parking_pid" 2>/dev/null || :; wait "$parking_pid" 2>/dev/null || :; exit 0' TERM INT
            # Show the recovery page. It writes a copy beside the database, then
            # serves it. If a choice is submitted, the server exits cleanly so
            # the loop can apply the decision before migrations run.
            stop_starting_server
            if [ -n "$RUNTIME_SERVER_PORT" ]; then
                python -m config.sqlite_recovery_server "$DB_FILE" "$RUNTIME_SERVER_PORT" &
            else
                python -m config.sqlite_recovery_server "$DB_FILE" &
            fi
            parking_pid=$!
            wait "$parking_pid" || :
            if [ ! -f "$decision_file" ]; then
                while :; do
                    sleep 86400 &
                    parking_pid=$!
                    wait "$parking_pid" || :
                done
            fi
            trap - TERM INT
        done
    fi
fi

# PostgreSQL keeps its bounded retry policy. SQLite migrations require offline
# preparation and stop on a stall instead of killing useful index-build work.
# Unbuffered verbosity 2 identifies the migration/handler currently running.
run_migrations() {
    if [ -z "$DB_HOST" ]; then
        # Index construction may make useful progress beyond 900s. Stop on
        # stalled I/O/CPU instead; retain the watchdog's absolute 4h ceiling.
        PYTHONUNBUFFERED=1 DB_POOL_ENABLED=false python -m config.sqlite_startup_watchdog "$DB_FILE" python manage.py migrate --noinput -v 2
    else
        PYTHONUNBUFFERED=1 DB_POOL_ENABLED=false PGOPTIONS="-c lock_timeout=120s" timeout 900 python manage.py migrate --noinput -v 2
    fi
}
if [ "$SKIP_SQLITE_MIGRATIONS" != true ]; then
    migrate_attempts=0
    until echo "[entrypoint] Applying database migrations (attempt $((migrate_attempts + 1)))" >&2 && \
          run_migrations; do
        migrate_status=$?
        migrate_attempts=$((migrate_attempts + 1))
        if [ -z "$DB_HOST" ]; then
            echo "[entrypoint] SQLite migration exited with status ${migrate_status}; inspect the last named operation and database I/O. No automatic retry: stop writers and prepare migration recovery again." >&2
            exit 1
        fi
        if [ "$migrate_status" -eq 124 ]; then
            echo "[entrypoint] Migration attempt reached the 900s timeout. This does not establish whether it was stalled or still progressing; inspect the last migration/handler phase and database I/O." >&2
        else
            echo "[entrypoint] Migration command exited with status ${migrate_status}; see the error above." >&2
        fi
        if [ "$migrate_attempts" -ge 5 ]; then
            echo "[entrypoint] Migrations failed after ${migrate_attempts} attempts, exiting" >&2
            # This path exits, so a restart policy puts the container into a restart
            # loop. "exec" cannot attach to a restarting container, so name the
            # one-off form here instead.
            echo "[entrypoint] ${PREFLIGHT_HINT_RUN}" >&2
            exit 1
        fi
        echo "[entrypoint] Migrations blocked or failed (attempt ${migrate_attempts}), retrying in 15s" >&2
        sleep 15
    done
else
    echo "[entrypoint] SQLite schema is current; skipping migrate and its handlers" >&2
fi

# An unchanged image already contains the complete collection. The lightweight
# check also verifies ownership for the image's default IDs. Any changed input,
# missing file, runtime app change (including DEBUG's toolbar), or absent build
# record keeps the ordinary collectstatic and ownership-repair paths (#1224).
echo "[entrypoint] Preparing static files" >&2
static_from_image=false
if python config/static_collection.py; then
    static_from_image=true
    echo "[entrypoint] Reusing image static files" >&2
else
    echo "[entrypoint] Collecting static files" >&2
    if [ "$RUNNING_AS_ROOT" = false ] && [ ! -w /floppy/staticfiles ]; then
        echo "[entrypoint] Image static files do not match the current configuration and /floppy/staticfiles is not writable. Provide a writable staticfiles mount or use the image's production configuration." >&2
        exit 1
    fi
    python manage.py collectstatic --noinput
fi

PUID=${PUID:-1000}
PGID=${PGID:-1000}

if [ "$RUNNING_AS_ROOT" = true ]; then
echo "[entrypoint] Fixing file ownership (PUID=${PUID} PGID=${PGID})" >&2

groupmod -o -g "$PGID" abc
usermod -o -u "$PUID" abc

chown abc:abc -- /floppy

if [ -e "$DATA_DIR" ] && ! timeout 600 chown abc:abc -- "$DATA_DIR"; then
    echo "[entrypoint] Cannot set ownership for FLOPPY_DATA_DIR ${DATA_DIR} with PUID=${PUID} and PGID=${PGID}. Fix the mount permissions or the IDs." >&2
    exit 1
fi

generated_secret_file="${DATA_DIR}/secret_key"
if { [ -e "$generated_secret_file" ] || [ -L "$generated_secret_file" ]; } && \
   ! timeout 600 chown -h abc:abc -- "$generated_secret_file"; then
    echo "[entrypoint] Cannot set ownership for generated secret ${generated_secret_file} with PUID=${PUID} and PGID=${PGID}. Fix the mount permissions or the IDs." >&2
    exit 1
fi

if [ -z "$DB_HOST" ]; then
    if [ -e "$DB_PARENT" ] && ! timeout 600 chown abc:abc -- "$DB_PARENT"; then
        echo "[entrypoint] Cannot set ownership for FLOPPY_DB_PATH parent ${DB_PARENT} with PUID=${PUID} and PGID=${PGID}. Fix the mount permissions or the IDs." >&2
        exit 1
    fi
    # The sidecars are published by the root-run startup verification and
    # migration permit steps above, so they are root-owned (and recreated on
    # every boot) unless repaired here (#1901).
    for path in "$DB_FILE" "$DB_FILE-wal" "$DB_FILE-shm" "$DB_FILE.verification.lock" \
        "$DB_FILE.verification.json" "$DB_FILE.migration-ready.json" \
        "$DB_FILE.integrity.status.json" "$DB_FILE.integrity.verified.json"; do
        if { [ -e "$path" ] || [ -L "$path" ]; } && \
           ! timeout 600 chown -h abc:abc -- "$path"; then
            echo "[entrypoint] Cannot set ownership for SQLite file ${path} with PUID=${PUID} and PGID=${PGID}. Fix the mount permissions or the IDs." >&2
            exit 1
        fi
    done
fi

# "logs" holds the rotating file handler every process configures at import time
# (settings.LOG_FILE). settings.py creates the directory, so whichever process
# imports settings first as root leaves it root-owned and every abc-owned
# process then dies with "Unable to configure handler 'file'" -- taking gunicorn
# with it, so the container serves 502s while reporting healthy.
#
# The log directory can be an operator-selected mount. Change only that
# directory entry and Floppy's current log file, never unrelated content.
mkdir -p -- "$LOG_DIR_PATH" 2>/dev/null || true
export LOG_DIR="$LOG_DIR_PATH"
if [ -e "$LOG_DIR_PATH" ] && ! timeout 600 chown abc:abc -- "$LOG_DIR_PATH"; then
    echo "[entrypoint] WARNING: chown of ${LOG_DIR_PATH} failed or timed out (stalled mount?); continuing" >&2
fi
log_file_path="${LOG_DIR_PATH}/floppy.log"
if { [ -e "$log_file_path" ] || [ -L "$log_file_path" ]; } && \
   ! timeout 600 chown -h abc:abc -- "$log_file_path"; then
    echo "[entrypoint] WARNING: chown of ${log_file_path} failed or timed out (stalled mount?); continuing" >&2
fi

# "backups" holds scheduled CSV exports (settings.BACKUP_DIR). It can be an
# operator-selected bind mount too, and a fresh one is root-owned like any
# other new bind mount, so give it the same non-fatal chown as LOG_DIR rather
# than leaving abc-owned processes unable to write scheduled exports.
if [ -e "$BACKUP_DIR_PATH" ] && ! timeout 600 chown abc:abc -- "$BACKUP_DIR_PATH"; then
    echo "[entrypoint] WARNING: chown of ${BACKUP_DIR_PATH} failed or timed out (stalled mount?); continuing" >&2
fi
# Older images or root-run maintenance commands can leave the snapshot
# directories root-owned. The startup snapshot before pending migrations runs
# before the identity switch, so its files are written as root; repairing only
# the directory left those files unreadable to PUID on the host (#1850). Repair
# these two managed directories and their contents, never a symlink or the
# whole backup tree, so the unprivileged worker can publish snapshots.
for snapshot_dir in "${BACKUP_DIR_PATH}/database" "${BACKUP_DIR_PATH}/verification"; do
    if [ -L "$snapshot_dir" ]; then
        echo "[entrypoint] WARNING: snapshot directory ${snapshot_dir} is a symlink; refusing ownership repair" >&2
    elif [ -d "$snapshot_dir" ] && ! timeout 600 chown -R -h abc:abc -- "$snapshot_dir"; then
        echo "[entrypoint] WARNING: chown of ${snapshot_dir} failed or timed out (stalled mount?); continuing" >&2
    fi
done

# Bound recursive ownership fixes for the image-managed service directories: a
# stalled bind mount must degrade to a warning instead of hanging boot (#341).
for dir in /floppy/staticfiles /var/log/nginx /var/lib/nginx; do
    if [ "$dir" = /floppy/staticfiles ] && [ "$static_from_image" = true ] && \
       [ "$PUID" = 1000 ] && [ "$PGID" = 1000 ]; then
        echo "[entrypoint] Reusing image static ownership" >&2
        continue
    fi
    echo "[entrypoint] Chowning ${dir}" >&2
    timeout 600 chown -R abc:abc -- "$dir" || \
        echo "[entrypoint] WARNING: chown of ${dir} failed or timed out (stalled mount?); continuing" >&2
done
else
    echo "[entrypoint] Running as UID $(id -u) GID $(id -g); PUID/PGID and ownership repair are skipped." >&2
fi
export LOG_DIR="$LOG_DIR_PATH"

# Probe the host once, here, and export the sizing decision for supervisord to
# expand into each program's command line. Doing it per-process would let the
# six supervised processes disagree about the tier if the host's free memory
# moved between their startups (issue #521). Values already set by the user are
# echoed back untouched, so an explicit WEB_CONCURRENCY always wins.
if resource_env=$(python -c 'from config.runtime_profile import emit_env; emit_env()'); then
    eval "$resource_env"
else
    echo "[entrypoint] WARNING: resource detection failed; using built-in defaults" >&2
fi
export FLOPPY_RESOURCE_TIER="${FLOPPY_RESOURCE_TIER:-standard}"
export FLOPPY_CELERY_QUEUES="${FLOPPY_CELERY_QUEUES:-celery}"
export FLOPPY_CELERY_ROLE="${FLOPPY_CELERY_ROLE:-background}"
export FLOPPY_START_INTERACTIVE_WORKER="${FLOPPY_START_INTERACTIVE_WORKER:-true}"
export FLOPPY_START_DISCOVER_WORKER="${FLOPPY_START_DISCOVER_WORKER:-true}"
case "${FLOPPY_MCP_HTTP_ENABLED:-false}" in
    true|TRUE|True|1|yes|YES) FLOPPY_MCP_HTTP_ENABLED=true ;;
    *) FLOPPY_MCP_HTTP_ENABLED=false ;;
esac
export FLOPPY_MCP_HTTP_ENABLED

# Record what this boot decided. A later `docker exec ... floppy_preflight`
# does not inherit the exports above, so without this it would re-probe the
# host and report a tier the running processes were never started with.
python -c 'import json, sys; from config.runtime_profile import sizing_report; sys.stdout.write(json.dumps(sizing_report()))' \
    >/tmp/floppy-boot-sizing.json 2>/dev/null || rm -f /tmp/floppy-boot-sizing.json

if [ "$FLOPPY_START_INTERACTIVE_WORKER" = "true" ]; then
    interactive_topology="on(interactive)"
else
    interactive_topology="off(combined)"
fi
if [ "$FLOPPY_START_DISCOVER_WORKER" = "true" ]; then
    discover_topology="on(discover)"
else
    discover_topology="off(merged)"
fi
echo "[entrypoint] celery workers background=on(${FLOPPY_CELERY_QUEUES}) interactive=${interactive_topology} discover=${discover_topology}" >&2

# Docker 25+ and recent containerd give a container an effectively unlimited
# RLIMIT_NOFILE, so SC_OPEN_MAX inside it reads as 2147483584. Celery's
# embedded beat calls billiard's close_open_fds() during startup, which closes
# every descriptor up to that number one at a time: the process pins a core for
# hours before "beat: Starting..." appears, and no scheduled task runs until it
# does (celery/celery#8306, still open). Lower the soft limit here, once, so
# every supervised child inherits it. The hard limit is untouched, so an
# operator who needs more can raise FLOPPY_NOFILE_LIMIT or the soft limit again.
NOFILE_SOFT=${FLOPPY_NOFILE_LIMIT:-65536}
current_nofile=$(ulimit -n 2>/dev/null || echo unlimited)
if [ "$current_nofile" = "unlimited" ] || [ "$current_nofile" -gt "$NOFILE_SOFT" ] 2>/dev/null; then
    if ulimit -n "$NOFILE_SOFT" 2>/dev/null; then
        echo "[entrypoint] Open-file soft limit lowered from ${current_nofile} to ${NOFILE_SOFT} (celery/celery#8306)" >&2
    else
        echo "[entrypoint] WARNING: open-file soft limit is ${current_nofile} and could not be lowered; celery beat may take hours to start" >&2
    fi
fi

# supervisord reports every process exit and restart ("exited: gunicorn
# (terminated by SIGKILL; not expected)"), which is the first thing needed when
# the container keeps dying. Keep it on the log volume as well as in stdout.
FLOPPY_SUPERVISORD_LOG=AUTO
if [ -d "$LOG_DIR_PATH" ] && [ -w "$LOG_DIR_PATH" ]; then
    FLOPPY_SUPERVISORD_LOG="${LOG_DIR_PATH}/supervisord.log"
fi
export FLOPPY_SUPERVISORD_LOG

if [ "${FLOPPY_BUNDLED:-false}" = true ]; then
    bundled_handoff
fi

stop_starting_server
echo "[entrypoint] Starting services" >&2
SUPERVISOR_CONFIG=/etc/supervisord.conf
if [ "$RUNNING_AS_ROOT" = false ]; then
    # Supervisor cannot switch users without root, and numeric Docker users
    # need not exist in /etc/passwd. All children inherit the current identity.
    SUPERVISOR_CONFIG=/tmp/floppy-runtime/supervisord.conf
    sed '/^user=/d' /etc/supervisord.conf > "$SUPERVISOR_CONFIG"
fi
exec supervisord -c "$SUPERVISOR_CONFIG"
