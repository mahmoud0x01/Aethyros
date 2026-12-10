"""8.09 · backup, restore and schema status, without external tools.

  python -m aethyros.ops status  --database URL
  python -m aethyros.ops backup  --database URL --output DIR
  python -m aethyros.ops restore --database URL --input DIR

A backup is a directory: one COPY file per Aethyros table and a manifest with the schema ledger, each table's row count
and the SHA-256 of its file. Restore runs only into a database without Aethyros tables: it creates the schema with this
release's migrations, refuses a backup taken under a different schema ledger, loads the tables in foreign-key order,
resets the sequences and verifies every table against the manifest by exporting it again.

The memory deletion ledger lives outside the database (6.08); it is applied when the service starts, so a restored
backup cannot bring deleted memory back. A restored database belongs to the workspace directory recorded in it.

Release rollback: stop the service, restore the backup taken before the release into a new database, and start the
previous release against it. A database migrated by a newer release is refused by this release's migrate()."""
import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from .storage import Store

FORMAT = "aethyros-backup-v1"


def _connect(url):
    return psycopg.connect(url, row_factory=dict_row, autocommit=True, connect_timeout=5)


def tables(db):
    """Aethyros tables in foreign-key order (referenced before referencing)."""
    names = [r["table_name"] for r in db.execute("""SELECT table_name FROM information_schema.tables
        WHERE table_schema='public' AND table_type='BASE TABLE' AND table_name LIKE 'aethyros\\_%' ORDER BY table_name""")]
    edges = {n: set() for n in names}
    for r in db.execute("""SELECT c.conrelid::regclass::text AS child, c.confrelid::regclass::text AS parent
                           FROM pg_constraint c WHERE c.contype='f'"""):
        if r["child"] in edges and r["parent"] in edges and r["child"] != r["parent"]:
            edges[r["child"]].add(r["parent"])
    ordered, seen = [], set()

    def visit(name):
        if name in seen:
            return
        seen.add(name)
        for parent in sorted(edges[name]):
            visit(parent)
        ordered.append(name)
    for name in names:
        visit(name)
    return ordered


def columns(db, table):
    """Stored columns, in order; generated columns are recomputed, not copied."""
    return [r["attname"] for r in db.execute("""SELECT attname FROM pg_attribute WHERE attrelid=%s::regclass AND attnum > 0
                                                 AND NOT attisdropped AND attgenerated = '' ORDER BY attnum""", (table,))]


def export(db, table):
    cols = columns(db, table)
    names = ", ".join(f'"{c}"' for c in cols)
    # A stable order, so the same rows always give the same bytes.
    data = bytearray()
    with db.cursor().copy(f"COPY (SELECT {names} FROM {table} AS t ORDER BY t::text) TO STDOUT") as copy:
        for chunk in copy:
            data += chunk
    return bytes(data), cols


def ledger(db):
    return {r["name"]: r["sha256"] for r in db.execute("SELECT name, sha256 FROM aethyros_schema_migrations ORDER BY name")}


def backup(url, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    output.chmod(0o700)
    manifest = {"format": FORMAT, "created_at": datetime.now(timezone.utc).isoformat(), "tables": {}}
    with _connect(url) as db:
        # One snapshot for every table.
        db.autocommit = False
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        manifest["schema"] = ledger(db)
        for table in tables(db):
            data, cols = export(db, table)
            path = output / f"{table}.copy"
            path.write_bytes(data)
            path.chmod(0o600)
            manifest["tables"][table] = {"columns": cols, "rows": data.count(b"\n"), "sha256": hashlib.sha256(data).hexdigest()}
        db.rollback()
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (output / "manifest.json").chmod(0o600)
    return manifest


def restore(url, source):
    source = Path(source)
    manifest = json.loads((source / "manifest.json").read_text())
    if manifest.get("format") != FORMAT:
        raise SystemExit("not an Aethyros backup")
    for table, meta in manifest["tables"].items():
        if hashlib.sha256((source / f"{table}.copy").read_bytes()).hexdigest() != meta["sha256"]:
            raise SystemExit(f"{table}: the backup file does not match its manifest")
    with _connect(url) as db:
        if db.execute("SELECT count(*) AS n FROM information_schema.tables WHERE table_schema='public' "
                      "AND table_name LIKE 'aethyros\\_%'").fetchone()["n"]:
            raise SystemExit("restore needs a database without Aethyros tables")
    Store(url).migrate()
    with _connect(url) as db:
        if ledger(db) != manifest["schema"]:
            raise SystemExit("the backup was taken under a different schema; restore it with the release that made it")
        db.autocommit = False
        with db.transaction():
            for table in tables(db):
                if table == "aethyros_schema_migrations" or table not in manifest["tables"]:
                    continue
                cols = manifest["tables"][table]["columns"]
                with db.cursor().copy(f"COPY {table} ({', '.join(chr(34) + c + chr(34) for c in cols)}) FROM STDIN") as copy:
                    copy.write((source / f"{table}.copy").read_bytes())
            # Sequences continue after the restored rows.
            for r in db.execute("""SELECT c.relname AS t, a.attname AS col FROM pg_class c JOIN pg_attribute a ON a.attrelid=c.oid
                                   WHERE c.relkind='r' AND c.relname LIKE 'aethyros\\_%' AND a.attnum > 0 AND NOT a.attisdropped
                                     AND pg_get_serial_sequence(c.relname, a.attname) IS NOT NULL""").fetchall():
                db.execute(f"SELECT setval(pg_get_serial_sequence('{r['t']}', '{r['col']}'), "
                           f"coalesce((SELECT max(\"{r['col']}\") FROM {r['t']}), 0) + 1, false)")
        db.autocommit = True
        problems = []
        for table, meta in manifest["tables"].items():
            if table == "aethyros_schema_migrations":
                continue                    # recreated by migrate(); its names and hashes were compared above
            data, _ = export(db, table)
            if hashlib.sha256(data).hexdigest() != meta["sha256"]:
                problems.append(table)
    if problems:
        raise SystemExit(f"restored tables differ from the backup: {', '.join(problems)}")
    return {"restored": len(manifest["tables"]), "rows": sum(m["rows"] for m in manifest["tables"].values())}


def status(url):
    with _connect(url) as db:
        return {"schema": ledger(db), "tables": {t: db.execute(f"SELECT count(*) AS n FROM {t}").fetchone()["n"] for t in tables(db)}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("status", "backup", "restore"))
    parser.add_argument("--database", required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--input", type=Path)
    args = parser.parse_args(argv)
    if args.action == "backup":
        result = {k: v for k, v in backup(args.database, args.output).items() if k != "tables"} | {"output": str(args.output)}
    elif args.action == "restore":
        result = restore(args.database, args.input)
    else:
        result = status(args.database)
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    sys.exit(main())
