#!/usr/bin/env python3
"""Reproduce slow interactive requests on an emulated spinning disk.

Boots the Floppy image against a copy of a real SQLite database inside Docker,
with the disk throttled and the OS page cache dropped, replays the traffic of a
restart (abandoned Home rows, a calendar poll, a game page) and times a
Check-in made in the middle of it.

    python3 scripts/slow_disk_repro.py --db src/db/db.sqlite3 --build --prepare
    python3 scripts/slow_disk_repro.py --runs 3 --label before
    python3 scripts/slow_disk_repro.py --build --runs 3 --label after

The stack runs on an internal Docker network, so a copy of real data (with its
scheduled imports and integrations) cannot reach any outside service. The
source database is read with SQLite's backup API and never written.

Dropping the page cache needs a privileged container and affects the whole
Docker VM, so do not run this beside other benchmarks. Needs about three times
the database size in free disk space.
"""

import argparse
import fcntl
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE_IMAGE = "floppy:slowdisk-base"
IMAGE = "floppy:slowdisk"
NET = "floppy-slowdisk"
APP = "floppy-slowdisk-app"
REDIS = "floppy-slowdisk-redis"
GOLDEN = "floppy-slowdisk-golden"
RUN = "floppy-slowdisk-run"
SECRET = "slow-disk-repro-only"  # pragma: allowlist secret
# Held in the golden volume so a run knows what to request.
FIXTURE = "/floppy/db/slow_disk_fixture.json"

SEED = """
import json
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.backends.db import SessionStore
from app.models import Game
from users.models import HomeScreenRow

user = get_user_model().objects.get(pk=%(user)d)
session = SessionStore()
session["_auth_user_id"] = str(user.pk)
session["_auth_user_backend"] = settings.AUTHENTICATION_BACKENDS[0]
session["_auth_user_hash"] = user.get_session_auth_hash()
session.set_expiry(60 * 60 * 24 * 30)
session.create()
game = Game.objects.filter(user=user, item__source="igdb").order_by("-id")[0]
with open("%(path)s", "w") as handle:
    json.dump({
        "session": session.session_key,
        "cookie": settings.SESSION_COOKIE_NAME,
        "token": user.token,
        "media_id": game.item.media_id,
        "rows": list(HomeScreenRow.objects.filter(user=user, enabled=True)
                     .values_list("id", flat=True)),
    }, handle)
"""

# Cold-cache disk reads of one request, query by query. Run unthrottled: bytes
# read do not depend on disk speed. read_bytes counts memory-mapped faults too.
PROFILE = """
import json, os, time, traceback
from django.db import connection
from django.test import Client

fixture = json.load(open("%(path)s"))
target = %(target)r
client = Client(HTTP_HOST="localhost")
client.cookies[fixture["cookie"]] = fixture["session"]
if target == "checkin":
    # As a person would: the game page first, then the button.
    client.get("/details/igdb/game/%%s/x" %% fixture["media_id"])
    url, data = "/checkin/igdb/game/%%s" %% fixture["media_id"], {"action": "start"}
else:
    url, data = target.replace("{token}", fixture["token"]), None
connection.close()

if %(offline)r:
    # The sandbox has no internet. Answer the one metadata download a feed can
    # make, so the rest of the request can be timed.
    from integrations import anime_mapping
    anime_mapping.resolve_provider_id = lambda *args, **kwargs: None

def read_bytes():
    for line in open("/proc/self/io"):
        if line.startswith("read_bytes"):
            return int(line.split()[1])

def caller():
    frames = [f for f in traceback.extract_stack()[:-2]
              if f.filename.startswith("/floppy/") and "middleware" not in f.filename
              and "db_diagnostics" not in f.filename and "request_timing" not in f.filename]
    return " < ".join("%%s:%%d %%s" %% (f.filename[8:], f.lineno, f.name)
                      for f in reversed(frames[-4:]))

print("READY", flush=True)
while not os.path.exists("/tmp/go"):
    time.sleep(0.2)

queries = []
def record(execute, sql, params, many, context):
    before, started = read_bytes(), time.perf_counter()
    entry = [0, 0, sql, params, caller()]
    queries.append(entry)
    try:
        return execute(sql, params, many, context)
    finally:
        entry[0] = (read_bytes() - before) // 1024
        entry[1] = round((time.perf_counter() - started) * 1000)

# Rows are fetched after execute() returns, so a query is charged everything
# read until the next one starts.
total = read_bytes()
marks = []
def charge(execute, sql, params, many, context):
    marks.append(read_bytes())
    return record(execute, sql, params, many, context)

cpu, wall = time.process_time(), time.perf_counter()
with connection.execute_wrapper(charge):
    response = client.post(url, data, HTTP_HX_REQUEST="true") if data else client.get(url)
marks.append(read_bytes())
print("status", response.status_code, "queries", len(queries),
      "read_kib", (marks[-1] - total) // 1024,
      "cpu_s", round(time.process_time() - cpu, 2),
      "wall_s", round(time.perf_counter() - wall, 2))
charged = [((marks[n + 1] - marks[n]) // 1024, n) for n in range(len(queries))]
for kib, number in sorted(charged, reverse=True)[:%(top)d]:
    _, ms, sql, params, where = queries[number]
    if kib < %(min_kib)d:
        break
    print("#%%d %%d KiB %%d ms params=%%d :: %%s" %% (
        number, kib, ms, len(params or ()), sql[:70]))
    print("      from:", sql[sql.find(" FROM "):][:500])
    print("      at:", where)
    if sql.lstrip().upper().startswith(("SELECT", "DELETE", "UPDATE", "WITH")):
        with connection.cursor() as cursor:
            cursor.execute("EXPLAIN QUERY PLAN " + sql, params)
            for row in cursor.fetchall()[:8]:
                print("      plan:", row[-1])
"""

# Runs inside the internal network; prints one JSON document.
DRIVER = r"""
import json, sys, threading, time, urllib.error, urllib.request

options = json.loads(sys.argv[1])
fixture = json.loads(sys.argv[2])
base = "http://%s:8000" % options["app"]
csrf = "s" * 32
cookie = "%s=%s; csrftoken=%s" % (fixture["cookie"], fixture["session"], csrf)
results = {}
started = time.monotonic()

def call(name, path, data=None, timeout=180):
    headers = {"Cookie": cookie, "Host": "localhost:8000"}
    if data is not None:
        headers.update({"X-CSRFToken": csrf, "HX-Request": "true",
                        "Content-Type": "application/x-www-form-urlencoded"})
    request = urllib.request.Request(base + path, data=data, headers=headers)
    begin = time.monotonic()
    status = None
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read()
            status = response.status
    except urllib.error.HTTPError as error:
        status = error.code
    except Exception as error:
        status = type(error).__name__
    results[name] = {"status": status,
                     "at_s": round(begin - started, 2),
                     "seconds": round(time.monotonic() - begin, 2)}

def spawn(*args, **kwargs):
    thread = threading.Thread(target=call, args=args, kwargs=kwargs)
    thread.start()
    return thread

threads = []
if options["load"]:
    # The browser gives up on Home rows when the user navigates away.
    for row in fixture["rows"][:8]:
        threads.append(spawn("home_row_%s" % row, "/api/v1/home/row/%s/" % row,
                             timeout=options["abandon"]))
    threads.append(spawn("calendar", "/calendar/download/%s" % fixture["token"]))
    time.sleep(options["detail_after"])
    threads.append(spawn("detail", "/details/igdb/game/%s/x" % fixture["media_id"]))
    time.sleep(options["checkin_after"] - options["detail_after"])
path = "/checkin/igdb/game/%s" % fixture["media_id"]
call("checkin_start", path, data=b"action=start")
call("checkin_cancel", path, data=b"action=cancel")
for thread in threads:
    thread.join()
print(json.dumps(results))
"""


def docker(*args, check=True, capture=True, stdin=None):
    """Run a docker command, returning its stdout."""
    result = subprocess.run(
        ["docker", *args],
        input=stdin,
        text=True,
        capture_output=capture,
        check=False,
    )
    if check and result.returncode:
        sys.exit(f"docker {' '.join(args[:3])} failed:\n{(result.stderr or '')[-3000:]}")
    return result.stdout if capture else ""


def environment():
    """Return the container environment shared by every Floppy container."""
    values = {
        "SECRET": SECRET,
        "REDIS_URL": f"redis://{REDIS}:6379",
        "DEBUG": "False",
        "REGISTRATION": "False",
        "PERF_LOG_SLOW_REQUEST_MS": "0",
        "ALLOWED_HOSTS": "localhost,127.0.0.1",
    }
    return [item for key, value in values.items() for item in ("-e", f"{key}={value}")]


def cleanup():
    """Remove the containers of a previous run."""
    docker("rm", "-f", APP, REDIS, check=False)


def start_redis():
    """Start an empty Redis on the internal network."""
    docker("network", "create", "--internal", NET, check=False)
    docker("run", "-d", "--name", REDIS, "--network", NET, "redis:8-alpine")


def wait_ready(timeout=900):
    """Wait until the app answers its health check."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        probe = subprocess.run(
            ["docker", "exec", APP, "wget", "-q", "--spider",
             "http://127.0.0.1:8000/health/"],
            capture_output=True,
            check=False,
        )
        if probe.returncode == 0:
            return
        time.sleep(0.5)
    sys.exit("Floppy did not become ready:\n" + docker("logs", "--tail", "60", APP))


def build():
    """Build the base image once, then lay the current source over it."""
    if not docker("images", "-q", BASE_IMAGE).strip():
        docker("build", "-t", BASE_IMAGE, str(ROOT), capture=False)
    # One COPY per directory: a single COPY of several would flatten them.
    dockerfile = f"FROM {BASE_IMAGE}\n" + "".join(
        f"COPY {name} /floppy/{name}\n"
        for name in ("app", "config", "users", "lists", "events",
                     "integrations", "api", "templates")
    ) + (
        "RUN find /floppy -name '*.pyc' -path '*__pycache__*' -newer /floppy/manage.py "
        "-delete; python -m compileall -q -j 0 -x '^/floppy/(staticfiles|db)/' /floppy\n"
    )
    docker("build", "-t", IMAGE, "-f", "-", str(ROOT / "src"),
           capture=False, stdin=dockerfile)


def prepare(database, user):
    """Copy the database into the golden volume, migrate it and seed a session."""
    cleanup()
    docker("volume", "rm", "-f", GOLDEN, check=False)
    docker("volume", "create", GOLDEN)
    with tempfile.TemporaryDirectory() as scratch:
        snapshot = Path(scratch) / "db.sqlite3"
        source = sqlite3.connect(f"file:{Path(database).resolve()}?mode=ro", uri=True)
        target = sqlite3.connect(snapshot)
        with target:
            source.backup(target)
        target.close()
        source.close()
        helper = docker("create", "-v", f"{GOLDEN}:/floppy/db", IMAGE).strip()
        docker("cp", str(snapshot), f"{helper}:/floppy/db/db.sqlite3")
        docker("rm", helper)
    start_redis()
    docker("run", "-d", "--name", APP, "--network", NET, *environment(),
           "-v", f"{GOLDEN}:/floppy/db", IMAGE)
    wait_ready()
    code = SEED % {"user": user, "path": FIXTURE}
    docker("exec", "-i", "-w", "/floppy", APP, "python", "manage.py", "shell",
           stdin=code)
    docker("stop", "-t", "60", APP)
    cleanup()


def throttle_options(args):
    """Return the docker options that limit the VM disk like a spinning disk."""
    if not args.mbps:
        return []
    options = []
    for kind in ("read", "write"):
        options += [f"--device-{kind}-bps", f"{args.device}:{args.mbps}mb",
                    f"--device-{kind}-iops", f"{args.device}:{args.iops}"]
    return options


def run_once(args):
    """Boot cold from a fresh clone of the golden volume and time one Check-in."""
    cleanup()
    docker("volume", "rm", "-f", RUN, check=False)
    docker("volume", "create", RUN)
    docker("run", "--rm", "-v", f"{GOLDEN}:/from:ro", "-v", f"{RUN}:/to",
           "redis:8-alpine", "sh", "-c", "cp -a /from/. /to/")
    fixture = docker("run", "--rm", "-v", f"{RUN}:/v:ro", "redis:8-alpine",
                     "cat", "/v/slow_disk_fixture.json").strip()
    start_redis()
    docker("run", "--rm", "--privileged", "redis:8-alpine", "sh", "-c",
           "sync; echo 3 > /proc/sys/vm/drop_caches")
    throttle = throttle_options(args)
    docker("run", "-d", "--name", APP, "--network", NET, "--memory", args.memory,
           "--cpus", str(args.cpus), *throttle, *environment(),
           *[item for value in [f"WEB_CONCURRENCY={args.web}", *args.env] for item in ("-e", value)],
           "-v", f"{RUN}:/floppy/db", IMAGE)
    booted = time.monotonic()
    wait_ready()
    boot_seconds = time.monotonic() - booted
    time.sleep(args.settle)
    options = {
        "app": APP,
        "load": not args.quiet,
        "abandon": args.abandon,
        "detail_after": args.detail_after,
        "checkin_after": args.checkin_after,
    }
    output = docker("run", "--rm", "-i", "--network", NET, "--entrypoint", "python",
                    IMAGE, "-", json.dumps(options), fixture, stdin=DRIVER)
    result = json.loads(output.strip().splitlines()[-1])
    result["boot_seconds"] = round(boot_seconds, 1)
    logs = subprocess.run(["docker", "logs", APP], capture_output=True, text=True,
                          check=False)
    log_text = logs.stdout + logs.stderr
    if args.logs:
        path = Path(args.logs) / f"{args.label}-{int(time.time())}.log"
        path.write_text(log_text)
    result["server"] = [
        line.split("] [INFO] ")[-1][:400]
        for line in log_text.splitlines()
        if "slow_request method=POST path=/checkin" in line or "slow_disk" in line
        or "database_warm " in line or "-> gunicorn" in line
    ]
    cleanup()
    return result


def profile(target, min_kib, top, throttle=(), offline=False):
    """Print what each query of one cold request reads from disk."""
    cleanup()
    docker("volume", "rm", "-f", RUN, check=False)
    docker("volume", "create", RUN)
    docker("run", "--rm", "-v", f"{GOLDEN}:/from:ro", "-v", f"{RUN}:/to",
           "redis:8-alpine", "sh", "-c", "cp -a /from/. /to/")
    start_redis()
    code = PROFILE % {"path": FIXTURE, "target": target, "min_kib": min_kib,
                      "top": top, "offline": offline}
    docker("run", "-d", "--name", APP, "--network", NET, *throttle, *environment(),
           "-v", f"{RUN}:/floppy/db", "-w", "/floppy", "--entrypoint", "sh", IMAGE,
           "-c", 'echo "$0" | python manage.py shell', code)
    while "READY" not in docker("logs", APP):
        if not docker("ps", "-q", "--filter", f"name={APP}").strip():
            sys.exit(docker("logs", APP)[-3000:])
        time.sleep(1)
    docker("run", "--rm", "--privileged", "redis:8-alpine", "sh", "-c",
           "sync; echo 3 > /proc/sys/vm/drop_caches")
    docker("exec", APP, "touch", "/tmp/go")
    docker("wait", APP)
    output = docker("logs", APP)
    print(output[output.index("READY") + 6:])
    cleanup()


def main():
    """Parse arguments and run the requested steps."""
    global IMAGE
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--db", default=str(ROOT / "src/db/db.sqlite3"))
    parser.add_argument("--user", type=int, default=1)
    parser.add_argument("--image", default=IMAGE, help="tag to build or measure")
    parser.add_argument("--profile", nargs="?", const="checkin",
                        help="disk reads per query of a Check-in or of a path "
                             "({token} is the feed token)")
    parser.add_argument("--top", type=int, default=8)
    parser.add_argument("--slow", action="store_true",
                        help="profile with the disk throttled")
    parser.add_argument("--offline", action="store_true",
                        help="profile: stub the metadata download a feed can make")
    parser.add_argument("--min-kib", type=int, default=256)
    parser.add_argument("--build", action="store_true", help="rebuild from src/")
    parser.add_argument("--prepare", action="store_true", help="re-copy the database")
    parser.add_argument("--runs", type=int, default=0)
    parser.add_argument("--label", default="run")
    parser.add_argument("--logs", default=os.environ.get("SLOW_DISK_LOGS"))
    parser.add_argument("--device", default="/dev/vda", help="Docker VM disk")
    parser.add_argument("--mbps", type=int, default=100, help="0 disables throttling")
    parser.add_argument("--iops", type=int, default=150)
    parser.add_argument("--memory", default="4g")
    parser.add_argument("--cpus", type=float, default=4)
    parser.add_argument("--settle", type=float, default=5, help="seconds after ready")
    parser.add_argument("--abandon", type=float, default=5)
    parser.add_argument("--detail-after", type=float, default=2)
    parser.add_argument("--checkin-after", type=float, default=6)
    parser.add_argument("--web", type=int, default=2, help="Gunicorn workers")
    parser.add_argument("--env", action="append", default=[], help="extra KEY=VALUE")
    parser.add_argument("--quiet", action="store_true", help="no competing requests")
    args = parser.parse_args()
    IMAGE = args.image

    # Two runs would share container names and one disk: refuse the second.
    lock = (Path(tempfile.gettempdir()) / "floppy-slow-disk-repro.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("Another slow_disk_repro run is in progress.")

    if args.build:
        build()
    if args.prepare:
        prepare(args.db, args.user)
    if args.profile:
        profile(args.profile, args.min_kib, args.top,
                throttle_options(args) if args.slow else (), args.offline)
    results = []
    for number in range(1, args.runs + 1):
        result = run_once(args)
        results.append(result)
        print(json.dumps({"label": args.label, "run": number, **result}), flush=True)
    if results:
        times = sorted(r["checkin_start"]["seconds"] for r in results)
        print(f"{args.label}: check-in median {times[len(times) // 2]}s "
              f"(runs {times})")


if __name__ == "__main__":
    main()
