#!/usr/bin/env python3
"""Restore a trusted, offline Floppy SQLite snapshot into local Docker."""

import argparse
import fcntl
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import time
from http.client import OK, HTTPConnection, HTTPException
from pathlib import Path

logger = logging.getLogger(__name__)
ROOT = Path.home() / ".local/share/floppy-replica"
DOCKER = ["docker", "--context", "orbstack"]
URL = "http://127.0.0.1:18000"
PROXY = """events {}
http {
  server {
    listen 8080;
    client_max_body_size 0;
    location / {
      proxy_set_header Host $http_host;
      proxy_set_header X-Forwarded-Proto http;
      proxy_pass http://app:8000;
    }
  }
}
"""


def docker(*args, check=True):
    """Run Docker only against the local OrbStack context."""
    return subprocess.run(  # noqa: S603 - argument list, fixed Docker context
        [*DOCKER, *args], check=check, stdout=subprocess.PIPE, text=True
    ).stdout.strip()


def verify(snapshot):
    """Check each required file exactly once before loading any image."""
    required = {"data.tar.gz", "images.txt", "env.json"}
    if (snapshot / "images.tar.gz").exists():
        required.add("images.tar.gz")
    for line in (snapshot / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split("  ")
        if name not in required:
            message = "Unexpected snapshot entry"
            raise ValueError(message)
        h = hashlib.sha256()
        with (snapshot / name).open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                h.update(block)
        if h.hexdigest() != digest:
            message = f"Checksum mismatch for {name}"
            raise ValueError(message)
        required.remove(name)
    if required:
        message = "Incomplete snapshot"
        raise ValueError(message)


def restore(snapshot, work):
    """Unpack regular files into a new private directory and validate SQLite."""
    verify(snapshot)
    app, redis = (snapshot / "images.txt").read_text().splitlines()
    if not all(re.fullmatch(r"sha256:[0-9a-f]{64}", i) for i in (app, redis)):
        message = "Expected immutable Docker image IDs"
        raise ValueError(message)
    env = dict(
        item.split("=", 1) for item in json.loads((snapshot / "env.json").read_text())
    )
    if env.get("DB_HOST") or env.get("FLOPPY_BUNDLED", "").lower() == "true":
        message = "Only standalone SQLite snapshots are supported"
        raise ValueError(message)
    with tarfile.open(snapshot / "data.tar.gz", "r|gz") as archive:
        for member in archive:
            path = Path(member.name)
            if (
                not path.parts
                or path.parts[0] not in {"db", "backups", "secret"}
                or ".." in path.parts
            ):
                message = "Unsafe archive path"
                raise ValueError(message)
            target = work / path
            if member.isdir():
                target.mkdir(exist_ok=True, parents=True)
            elif member.isfile():
                target.parent.mkdir(exist_ok=True, parents=True)
                with archive.extractfile(member) as src, target.open("xb") as dest:
                    shutil.copyfileobj(src, dest)
            else:
                message = "Unexpected archive link or device"
                raise ValueError(message)
    db = work / "db/db.sqlite3"
    with sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True) as conn:
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            message = "SQLite integrity check failed"
            raise ValueError(message)
        logger.info(
            "Snapshot migrations: %s",
            conn.execute("SELECT count(*) FROM django_migrations").fetchone()[0],
        )
    conn.close()
    if not (work / "secret").read_bytes().strip():
        message = "Missing signing secret"
        raise ValueError(message)
    return app, redis, env


DEV_PROXY = """
    include /etc/nginx/mime.types;
    add_header Cache-Control "no-store" always;
    location = /__replica/version { alias /assets/version; }
    location = /__replica/reload.js { alias /assets/reload.js; }
    location = /static/css/main.css { alias /assets/main.css; }
    location /static/ui/ { alias /assets/ui/; }
    location = /serviceworker.js {
      default_type application/javascript;
      return 200 'self.addEventListener("install", () => self.skipWaiting()); self.addEventListener("activate", e => e.waitUntil(self.registration.unregister()));';
    }
    location / {
      proxy_hide_header Cache-Control;
      proxy_set_header Accept-Encoding "";
      sub_filter '</body>' '<script src="/__replica/reload.js"></script></body>';
"""


def start_watcher(source, work):
    """Build web assets outside the source tree using the locked Node dependencies."""
    deps = hashlib.sha256((source / "package-lock.json").read_bytes()).hexdigest()[:12]
    volume = f"floppy-replica-node-{deps}"
    node = "node:24-alpine"
    # A failed npm ci can leave an empty Docker volume. Only reuse completed installs.
    if (
        docker(
            "run",
            "--rm",
            "--network",
            "none",
            "-v",
            f"{volume}:/deps:ro",
            node,
            "sh",
            "-c",
            "test -f /deps/.floppy-ready && echo ready",
            check=False,
        )
        != "ready"
    ):
        docker(
            "run",
            "--rm",
            "-w",
            "/devapp",
            "-v",
            f"{source}/package.json:/devapp/package.json:ro",
            "-v",
            f"{source}/package-lock.json:/devapp/package-lock.json:ro",
            "-v",
            f"{volume}:/devapp/node_modules",
            node,
            "sh",
            "-ec",
            "npm ci --ignore-scripts --no-audit --no-fund && touch node_modules/.floppy-ready",
        )
    assets = work / "assets"
    (assets / "ui").mkdir(parents=True)
    assets.chmod(0o755)
    (assets / "ui").chmod(0o755)
    shutil.copy(Path(__file__).with_name("replica_reload.js"), assets / "reload.js")
    (assets / "reload.js").chmod(0o644)
    watcher = Path(__file__).resolve().with_name("replica_watch.mjs")
    docker(
        "run",
        "-d",
        "--name",
        work.name + "-watch",
        "--restart=unless-stopped",
        "--network",
        "none",
        "-w",
        "/devapp",
        "-v",
        f"{source}/frontend:/devapp/frontend:ro",
        "-v",
        f"{source}/src:/devapp/src:ro",
        "-v",
        f"{source}/scripts:/devapp/scripts:ro",
        "-v",
        f"{volume}:/devapp/node_modules:ro",
        "-v",
        f"{assets}:/assets",
        "-v",
        f"{assets}/ui:/devapp/src/static/ui",
        "-v",
        f"{watcher}:/watch.mjs:ro",
        node,
        "node",
        "/watch.mjs",
    )
    for _ in range(60):
        if (assets / "version").is_file():
            return
        time.sleep(1)
    message = f"Check docker logs {work.name}-watch"
    raise TimeoutError(message)


def launch(snapshot, work, port, source):
    """Prepare a separate stack with no external route for the app or cache."""
    app, redis, env = restore(snapshot, work)
    if (snapshot / "images.tar.gz").exists():
        logger.info("%s", docker("image", "load", "-i", snapshot / "images.tar.gz"))
    for image in (app, redis):
        docker("image", "inspect", "-f", "{{.Id}}", image)
    name = work.name
    net = name + "-private"
    docker("network", "create", "--internal", net)
    restart = ["--restart=unless-stopped"] if source else []
    common = [
        *restart,
        "--network",
        net,
        "--pull=never",
        "--label",
        "dev.orbstack.domains=false",
    ]
    docker(
        "run",
        "-d",
        *common,
        "--name",
        name + "-redis",
        "--network-alias",
        "cache",
        redis,
        "redis-server",
        "--save",
        "",
        "--appendonly",
        "no",
    )
    if not source:
        # Keep the image entrypoint but prevent workers and Beat consuming copied schedules.
        supervisor = docker(
            "run",
            "--rm",
            "--network",
            "none",
            "--entrypoint",
            "cat",
            app,
            "/etc/supervisord.conf",
        )
        if (
            "[program:celery]" not in supervisor
            or "[program:gunicorn]" not in supervisor
        ):
            message = "Unsupported supervisor layout"
            raise ValueError(message)
        supervisor = re.sub(
            r"^autostart=%\(ENV_FLOPPY_START_(INTERACTIVE|DISCOVER)_WORKER\)s$",
            "autostart=false",
            supervisor,
            flags=re.MULTILINE,
        )
        supervisor = supervisor.replace(
            "[program:celery]", "[program:celery]\nautostart=false"
        )
        (work / "supervisord.conf").write_text(supervisor + "\n")
    (work / "backups").mkdir(exist_ok=True)
    binds = []
    for local_path, dest in [
        ("db", "/floppy/db"),
        ("backups", "/floppy/backups"),
        ("secret", "/run/secrets/floppy:ro"),
    ]:
        binds.extend(["-v", f"{work / local_path}:{dest}"])
    settings = {
        k: env[k]
        for k in (
            "TZ",
            "ADMIN_ENABLED",
            "LANGUAGE_CODE",
            "REGISTRATION",
            "WEB_CONCURRENCY",
        )
        if k in env
    }
    settings.update(
        REDIS_URL="redis://cache:6379",
        SECRET_FILE="/run/secrets/floppy",  # noqa: S106 - mount path
        ALLOWED_HOSTS="localhost,127.0.0.1",
        DEMO_ACCOUNT_ENABLED="False",
        FLOPPY_START_INTERACTIVE_WORKER="false",
        FLOPPY_START_DISCOVER_WORKER="false",
    )
    command = []
    proxy = PROXY
    web_mounts = []
    if source:
        start_watcher(source, work)
        (work / "source").write_text(str(source))
        settings.update(FLOPPY_DATA_DIR="/floppy/db", BACKUP_DIR="/floppy/backups")
        binds.extend(
            [
                "-v",
                f"{source}/src:/workspace/src:ro",
                "-w",
                "/workspace/src",
                "--health-cmd",
                "wget -qO /dev/null http://127.0.0.1:8000/health/",
            ]
        )
        command = ["python", "manage.py", "runserver", "0.0.0.0:8000", "--insecure"]
        proxy = PROXY.replace("    location / {", DEV_PROXY)
        web_mounts = ["-v", f"{work}/assets:/assets:ro"]
    else:
        binds.extend(["-v", f"{work}/supervisord.conf:/etc/supervisord.conf:ro"])
    args = [arg for k, v in settings.items() for arg in ("-e", k + "=" + v)]
    docker(
        "run",
        "-d",
        *common,
        "--name",
        name + "-app",
        "--network-alias",
        "app",
        *binds,
        *args,
        app,
        *command,
    )
    (work / "nginx.conf").write_text(proxy)
    docker(
        "create",
        "--no-healthcheck",
        *restart,
        *web_mounts,
        "--name",
        name + "-web",
        "--label",
        "dev.orbstack.domains=false",
        "-p",
        f"127.0.0.1:{port}:8080",
        "-v",
        f"{work}/nginx.conf:/tmp/proxy.conf:ro",
        "--entrypoint",
        "nginx",
        app,
        "-c",
        "/tmp/proxy.conf",  # noqa: S108 - container mount
        "-g",
        "daemon off;",
    )
    docker("network", "connect", net, name + "-web")
    for _ in range(180):
        if docker("inspect", "-f", "{{.State.Running}}", name + "-app") != "true":
            message = f"Check docker logs {name}-app"
            raise RuntimeError(message)
        if (
            docker(
                "exec",
                name + "-app",
                "sh",
                "-c",
                "wget -qO /dev/null http://127.0.0.1:8000/health/ 2>/dev/null && echo ready",
                check=False,
            )
            == "ready"
        ):
            return
        time.sleep(2)
    message = "Replica health check timed out"
    raise TimeoutError(message)


def cleanup(name):
    """Remove only the staged containers and network, keeping its files."""
    if docker("ps", "-aq", "--filter", f"name=^/{name}-watch$"):
        docker("rm", "-fv", name + "-watch")
    for suffix in ("-web", "-app", "-redis"):
        docker("rm", "-fv", name + suffix, check=False)
    docker("network", "rm", name + "-private", check=False)


def wait_for_proxy():
    """Check the local port directly without using host HTTP proxy settings."""
    for _ in range(20):
        client = HTTPConnection("127.0.0.1", 18000, timeout=3)
        try:
            client.request("GET", "/health/")
            if client.getresponse().status == OK:
                return
        except (OSError, HTTPException):
            pass
        finally:
            client.close()
        time.sleep(1)
    message = "Local proxy failed"
    raise RuntimeError(message)


def main():
    """Switch the local endpoint only after the new application is healthy."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--source",
        type=Path,
        help="Mount a trusted local Floppy checkout with live reload",
    )
    mode.add_argument(
        "--image-only", action="store_true", help="Return to the unmodified image"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    os.umask(0o077)
    ROOT.mkdir(parents=True, exist_ok=True)
    lock = os.open(ROOT / ".refresh.lock", os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    current = ROOT / "current"
    old = current.resolve() if current.is_symlink() else None
    if old and (
        old.parent != ROOT or not re.fullmatch(r"replica-[a-z0-9_]+", old.name)
    ):
        message = "Invalid previous replica"
        raise ValueError(message)
    source = args.source
    if not source and not args.image_only and old and (old / "source").exists():
        source = Path((old / "source").read_text())
    if source:
        source = source.resolve()
        if not (source / "src/manage.py").is_file():
            message = "Expected a Floppy checkout"
            raise ValueError(message)
    work = Path(tempfile.mkdtemp(prefix="replica-", dir=ROOT))
    logger.info("Preparing %s", work)
    stopped = False
    try:
        launch(args.snapshot, work, 18000, source)
        if old:
            docker("stop", old.name + "-web")
            stopped = True
        docker("start", work.name + "-web")
        wait_for_proxy()
        link = work / "active"
        link.symlink_to(work)
        link.replace(current)
    except BaseException:
        cleanup(work.name)
        if stopped:
            docker("start", old.name + "-web")
        raise
    if old:
        cleanup(old.name)
    os.close(lock)
    logger.info("Replica ready at %s", URL)


if __name__ == "__main__":
    main()
