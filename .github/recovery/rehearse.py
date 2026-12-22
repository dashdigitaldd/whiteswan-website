"""Ephemeral recovery rehearsal. No deployment, provider credentials, or application connections."""

import argparse
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path


def check(ok, message):
    if not ok:
        raise ValueError(message)


def command(args, cwd, data=None, env=None):
    r = subprocess.run(
        args, cwd=cwd, input=data, capture_output=True, timeout=420, env=env
    )
    if r.returncode:
        # Never include SQL, client data, matched strings or environment values in CI output.
        raise ValueError(Path(args[0]).name + " failed with exit " + str(r.returncode))
    return r.stdout.strip()


def restore_git(root, folder):
    env = {
        "HOME": str(folder),
        "PATH": "/usr/bin:/bin:/opt/homebrew/bin",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_ALLOW_PROTOCOL": "file",
        "LC_ALL": "C",
    }

    def run(where, *args):
        return command(
            [
                "git",
                "-c",
                "core.hooksPath=" + os.devnull,
                "-c",
                "core.fsmonitor=false",
                *args,
            ],
            where,
            env=env,
        )

    check(
        run(root, "rev-parse", "--is-shallow-repository") == b"false",
        "Full history is needed for a self-contained bundle",
    )
    rev = run(root, "rev-parse", "HEAD").decode()
    parent = run(root, "rev-list", "--parents", "-1", "HEAD").decode().split()
    old = parent[1] if len(parent) > 1 else rev
    bundle = folder / "source.bundle"
    run(root, "bundle", "create", str(bundle), "HEAD")
    dest = folder / "restored.git"
    run(folder, "init", "--bare", "-q", str(dest))
    run(dest, "bundle", "verify", str(bundle))
    run(dest, "fetch", "--quiet", "--no-tags", str(bundle), "HEAD:refs/heads/restored")
    run(dest, "symbolic-ref", "HEAD", "refs/heads/restored")
    run(dest, "fsck", "--full", "--no-reflogs", "--no-dangling", "--no-progress")
    for wanted in (rev, old, rev):
        run(dest, "update-ref", "refs/heads/restored", wanted)
        check(run(dest, "rev-parse", "HEAD").decode() == wanted, "Restored ref differs")
        files = run(root, "ls-tree", "-rz", wanted)
        check(
            files and run(dest, "ls-tree", "-rz", "HEAD") == files,
            "Restored paths, modes or object IDs differ",
        )
        check(
            b"160000 commit " not in files,
            "Linked repositories need their own recovery test",
        )
    print(
        "Verified independent Git bundle, object integrity and",
        "parent rollback and return" if old != rev else "initial revision restore",
    )


def sqlite_drill(folder, files):
    original = folder / "source.db"
    with sqlite3.connect(original) as db:
        db.set_authorizer(
            lambda op, *_: sqlite3.SQLITE_DENY
            if op in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH)
            else sqlite3.SQLITE_OK
        )
        for file in files:
            db.executescript(file.read_text())
        check(
            db.execute(
                "select count(*) from sqlite_master where type='table'"
            ).fetchone()[0]
            > 0,
            "Missing application schema",
        )
        db.executescript("""CREATE TABLE drill_fixture(id INTEGER PRIMARY KEY, state TEXT NOT NULL);
            INSERT INTO drill_fixture VALUES (1,'saved'),(2,'pending');""")
        db.commit()
        with sqlite3.connect(folder / "backup.db") as artifact:
            db.backup(artifact)
        db.execute("DELETE FROM drill_fixture")
        db.commit()
    with (
        sqlite3.connect(folder / "backup.db") as artifact,
        sqlite3.connect(folder / "restored.db") as restored,
    ):
        artifact.backup(restored)
        check(
            restored.execute("pragma integrity_check").fetchall() == [("ok",)],
            "SQLite integrity check failed",
        )
        check(
            not restored.execute("pragma foreign_key_check").fetchall(),
            "Foreign key check failed",
        )
        check(
            restored.execute("SELECT * FROM drill_fixture ORDER BY id").fetchall()
            == [(1, "saved"), (2, "pending")],
            "Data mismatch",
        )
        check(
            list(artifact.iterdump()) == list(restored.iterdump()),
            "Schema or row mismatch",
        )
    print("Restored SQLite schema and synthetic rows after simulated deletion")


def postgres_drill(folder, schema):
    # Only use a new private Unix socket and an empty temporary cluster.
    check(
        sys.platform == "linux" and os.environ.get("GITHUB_ACTIONS") == "true",
        "Run PostgreSQL only on isolated CI",
    )
    bindir = Path(command(["/usr/bin/pg_config", "--bindir"], folder).decode())
    data = folder / "cluster"
    sock = folder / "socket"
    sock.mkdir(mode=0o700)
    env = {
        "PATH": str(bindir) + ":/usr/bin:/bin",
        "HOME": str(folder),
        "LANG": "C",
        "PGHOST": str(sock),
        "PGUSER": "rehearsal",
        "PGPORT": "5432",
        "PGCONNECT_TIMEOUT": "5",
    }

    def pg(binary, *args, stdin=None):
        return command([str(bindir / binary), *args], folder, data=stdin, env=env)

    def sql(db, statement):
        return pg(
            "psql",
            "-X",
            "-qAt",
            "--no-password",
            "--set=ON_ERROR_STOP=on",
            "-d",
            db,
            stdin=statement.encode(),
        )

    pg(
        "initdb",
        "--username=rehearsal",
        "-D",
        str(data),
        "--no-sync",
        "--no-locale",
        "-E",
        "UTF8",
        "--auth-local=trust",
        "--auth-host=reject",
    )
    pg(
        "pg_ctl",
        "-D",
        str(data),
        "-w",
        "-l",
        str(folder / "postgres.log"),
        "-o",
        "-h '' -k " + str(sock),
        "start",
    )
    try:
        pg("createdb", "original")
        pg("createdb", "restored")
        sql("original", schema)
        check(
            int(
                sql(
                    "original",
                    "select count(*) from pg_tables where schemaname='public';",
                )
            )
            > 0,
            "Application tables missing",
        )
        sql(
            "original",
            """CREATE SCHEMA rehearsal_check;
            CREATE TABLE rehearsal_check.sample (id int PRIMARY KEY, state text NOT NULL);
            INSERT INTO rehearsal_check.sample VALUES (1,'saved'),(2,'pending');""",
        )
        manifest = "SELECT schemaname,tablename FROM pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema') ORDER BY 1,2;"
        want = sql("original", manifest)
        pg(
            "pg_dump",
            "--format=custom",
            "--file",
            str(folder / "backup.dump"),
            "original",
        )
        sql("original", "DELETE FROM rehearsal_check.sample;")
        pg(
            "pg_restore",
            "--exit-on-error",
            "--single-transaction",
            "--dbname",
            "restored",
            str(folder / "backup.dump"),
        )
        check(sql("restored", manifest) == want, "Missing restored tables")
        check(
            sql("restored", "SELECT id,state FROM rehearsal_check.sample ORDER BY id;")
            == b"1|saved\n2|pending",
            "PostgreSQL rows differ",
        )
    finally:
        pg("pg_ctl", "-w", "-D", str(data), "-m", "fast", "stop")
    print("Restored a fresh PostgreSQL dump, application tables and synthetic records")


def schemas(root, kind):
    paths = {
        "sqlite-migrations": "migrations",
        "academy": "packages/db/migrations",
        "drizzle-pg": "drizzle",
        "sqlite": "drizzle",
        "mobility": "data/sql",
        "asasi": "site/db",
        "postgres": "migrations",
    }
    if kind in ("pieday", "leads"):
        f = root / (
            "src/storage/migrations.mjs" if kind == "pieday" else "src/lib/leads.ts"
        )
        check(f.resolve() == f, "Use tracked schema files")
        src = f.read_text()
        if kind == "leads":
            ddl = re.search(
                r"(?is)CREATE TABLE IF NOT EXISTS event_leads\s*\([^\x60]+\)\s*\x60",
                src,
            )
            check(ddl, "Expected the event_leads schema")
            return ddl[0][:-1] + ";"
        parts = re.findall(
            r'\bid:\s*"([0-9]{4}_[a-zA-Z0-9_]+)"\s*,\s*(?:\s*//[^\n]*\n)*\s*statements:\s*\x60([^\x60]*)\x60',
            src,
        )
        check(
            len(parts) >= 70
            and len(parts) == len(re.findall(r"\bstatements:\s*\x60", src)),
            "Check migration format before restoring",
        )
        return (
            "create table schema_migrations(id text primary key, applied_at timestamptz default now());\n"
            + "\n".join(
                "BEGIN;\n"
                + s
                + "\n;INSERT INTO schema_migrations (id) VALUES ('"
                + key
                + "');\nCOMMIT;"
                for key, s in parts
            )
        )
    folder = root / paths[kind]
    files = sorted(folder.glob("schema.sql" if kind == "asasi" else "*.sql"))
    check(
        files and all(p.resolve() == p and p.is_file() for p in files),
        "Expected a local schema",
    )
    return (
        files
        if kind in ("sqlite", "sqlite-migrations")
        else "\n".join(p.read_text() + "\n;" for p in files)
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "kind",
        choices=[
            "source",
            "sqlite-migrations",
            "academy",
            "pieday",
            "leads",
            "drizzle-pg",
            "mobility",
            "asasi",
            "postgres",
            "sqlite",
        ],
    )
    args = parser.parse_args()
    os.umask(0o077)
    root = Path.cwd().resolve()
    with tempfile.TemporaryDirectory(prefix="rehearsal-") as tmp:
        folder = Path(tmp).resolve()
        restore_git(root, folder)
        if args.kind != "source":
            check(
                sys.platform == "linux" and os.environ.get("GITHUB_ACTIONS") == "true",
                "Replay application SQL only on isolated CI",
            )
        if args.kind in ("sqlite", "sqlite-migrations"):
            sqlite_drill(folder, schemas(root, args.kind))
        elif args.kind != "source":
            postgres_drill(folder, schemas(root, args.kind))


if __name__ == "__main__":
    main()
