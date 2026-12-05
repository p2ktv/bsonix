#!/usr/bin/env bash
# Starts a one-node replica set for the integration tests (transactions and change streams need one).
# Usage: scripts/mongo.sh [start|stop]; then
#   BSONIX_TEST_URI="mongodb://127.0.0.1:27027/?replicaSet=rs0" uv run pytest
set -euo pipefail

VERSION="${MONGO_VERSION:-8.0.12}"
HOME_DIR="${BSONIX_MONGO_HOME:-$HOME/.local/share/bsonix-mongo}"
PORT="${BSONIX_MONGO_PORT:-27027}"
BIN="$HOME_DIR/mongodb-linux-x86_64-ubuntu2404-$VERSION/bin/mongod"

case "${1:-start}" in
  start)
    if [[ ! -x "$BIN" ]]; then
      mkdir -p "$HOME_DIR"
      curl -fsSL "https://fastdl.mongodb.org/linux/mongodb-linux-x86_64-ubuntu2404-$VERSION.tgz" | tar xz -C "$HOME_DIR"
    fi
    mkdir -p "$HOME_DIR/data"
    # Already listening (started by an earlier run): only make sure the replica set exists.
    if ! (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; then
      "$BIN" --dbpath "$HOME_DIR/data" --port "$PORT" --bind_ip 127.0.0.1 --replSet rs0 --fork --logpath "$HOME_DIR/mongod.log" >/dev/null
    fi
    uv run python - "$PORT" <<'PY'
import asyncio, sys
from pymongo import AsyncMongoClient
from pymongo.errors import OperationFailure

async def main() -> None:
    client = AsyncMongoClient(f"mongodb://127.0.0.1:{sys.argv[1]}/?directConnection=true")
    try:
        await client.admin.command("replSetInitiate", {"_id": "rs0", "members": [{"_id": 0, "host": f"127.0.0.1:{sys.argv[1]}"}]})
    except OperationFailure as exc:
        if exc.code != 23:  # AlreadyInitialized
            raise
    await client.close()

asyncio.run(main())
PY
    echo "BSONIX_TEST_URI=mongodb://127.0.0.1:$PORT/?replicaSet=rs0"
    ;;
  stop)
    "$BIN" --dbpath "$HOME_DIR/data" --shutdown
    ;;
esac
