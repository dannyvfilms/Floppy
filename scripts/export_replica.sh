#!/usr/bin/env bash
# Run on the source Docker host. Never send the resulting files to a public service.
set -euo pipefail
umask 077
app=${1:?Specify the Floppy container}
redis=${2:?Specify its Redis container}
out=$(mktemp -d /var/tmp/floppy.XXXXXXXX)
echo "$out"
cd "$out"
docker inspect -f '{{json .Config.Env}}' "$app" > env.json
docker inspect -f '{{.Image}}' "$app" "$redis" > images.txt
docker exec -i "$app" python - <<'PY' > data.tar.gz
import os
import sys
import tarfile
import tempfile
from pathlib import Path

from config.sqlite_integrity import create_live_database_snapshot

data = Path(os.getenv("FLOPPY_DATA_DIR") or "/floppy/db")
db = Path(os.getenv("FLOPPY_DB_PATH") or data / "db.sqlite3")
if (os.getenv("DB_HOST") or not db.is_file() or db != data / "db.sqlite3"
        or os.getenv("SECRET_FILE") != "/run/secrets/floppy" or os.getenv("SECRET")
        or os.getenv("BACKUP_DIR", "/floppy/backups") != "/floppy/backups"):
    sys.exit("Expected SQLite, standard backups and /run/secrets/floppy")
with tempfile.TemporaryDirectory() as temp:
    copy = create_live_database_snapshot(str(db), Path(temp), max_keep=None, timeout_seconds=300)
    if not copy:
        sys.exit("Snapshot failed")
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz", compresslevel=1) as archive:
        archive.add(copy, "db/db.sqlite3")
        for item in data.iterdir():
            if not item.name.startswith("db.sqlite3") and item.name != "logs":
                archive.add(item, "db/" + item.name)
        archive.add("/run/secrets/floppy", "secret")
        archive.add("/floppy/backups", "backups")
PY
files=(data.tar.gz images.txt env.json)
if [[ ${3:-} != --data-only ]]; then
    mapfile -t images < images.txt
    docker image save "${images[@]}" | gzip -1 > images.tar.gz
    files+=(images.tar.gz)
fi
sha256sum "${files[@]}" > SHA256SUMS
cat SHA256SUMS
