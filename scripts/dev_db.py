#!/usr/bin/env python3
"""Carry the development database between two systems on one laptop.

    python -m scripts.dev_db save           before restarting into the other system
    python -m scripts.dev_db load [--file]  after starting it
    python -m scripts.dev_db update         then: rebuild, migrate, start the app
    python -m scripts.dev_db search-rebuild refill this system's search index

Use the Makefile targets (``make db-save`` and so on); docs/windows-setup.md has
the routine. Works on the local Docker Compose database only.

A save is three files with one name: ``.dump`` (pg_dump), ``.roles.sql`` (roles,
without passwords) and ``.json`` (when, where, commit, migrations, checksums).
They hold member data, so they are written outside the repository, first to
``SACCO_BACKUP_DIR`` and then to ``SACCO_EXCHANGE_DIR``, the folder both systems
can reach. JWT_KEK is never written anywhere; load checks that this system's key
opens the signing keys in the dump.

Every save knows the saves it builds on (``history``), and each system remembers
its last save or load with a fingerprint of the data. That is how load notices
work that was never saved.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from dotenv import dotenv_values

from app.modules.iam.keys.crypto import decrypt_private_key, validate_kek

REPO = Path(__file__).resolve().parent.parent
DB = "sacco"
DB_SUPERUSER = "sacco"
APP_SERVICES = ("api", "worker", "beat", "provisioner")
STATE_FILE = ".last-sync.json"
CONFIRM = "replace"
CONFIRM_LOSS = "lose changes"

_SCHEMA_RE = re.compile(r"^(platform|tenant_[a-z0-9_]{1,40})$")
_REVISION_RE = re.compile(r"^revision\b[^=]*=\s*[\"']([^\"']+)[\"']", re.M)

# Written by background jobs, sign-ins or reports. Anything a person changes also
# shows in a table that is not listed here.
_BACKGROUND_TABLES = frozenset({
    "alembic_version", "audit_log", "backup_runs", "backup_verifications",
    "dependency_scan_results", "jwt_signing_keys", "member_sessions",
    "notification_deliveries", "notification_events", "outbox_events",
    "platform_sessions", "processed_events", "search_index_state", "tenant_sessions",
})


class Stop(Exception):
    """A problem to show the person, without a traceback."""


# ── Settings ────────────────────────────────────────────────────────────────


def setting(name: str, default: str = "") -> str:
    value = os.environ.get(name) or dotenv_values(REPO / ".env").get(name)
    return value or default


def outside_repo(folder: Path) -> Path:
    folder = folder.expanduser().resolve()
    for parent in (folder, *folder.parents):
        if (parent / ".git").exists():
            raise Stop(f"{folder} is inside a Git folder. Database copies must stay out of Git.")
    return folder


def backup_dir() -> Path:
    folder = outside_repo(Path(setting("SACCO_BACKUP_DIR", "~/sacco-backups")))
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def exchange_dir() -> Path:
    raw = setting("SACCO_EXCHANGE_DIR")
    if not raw:
        raise Stop("SACCO_EXCHANGE_DIR is not set in .env. See docs/windows-setup.md.")
    folder = outside_repo(Path(raw))
    if not folder.is_dir():
        # Never create it: on Ubuntu a missing folder means the Windows drive is
        # not mounted, and a new folder would be on the wrong disk.
        raise Stop(f"The exchange folder {folder} is not there. Is the Windows drive open?")
    return folder


def system_name() -> str:
    kind = "Windows (WSL)" if "microsoft" in platform.release().lower() else platform.system()
    return setting("SACCO_SYSTEM_NAME", f"{platform.node()}, {kind}")


# ── Running things ──────────────────────────────────────────────────────────


def run(
    args: list[str],
    *,
    stdin: IO[bytes] | None = None,
    stdout: IO[bytes] | int = subprocess.PIPE,
    env: Mapping[str, str] | None = None,
) -> str:
    done = subprocess.run(  # noqa: S603 — fixed programs, no shell
        args,
        cwd=REPO,
        stdin=stdin or subprocess.DEVNULL,
        stdout=stdout,
        stderr=subprocess.PIPE,
        env={**os.environ, **(env or {})},
        check=False,
    )
    if done.returncode != 0:
        detail = done.stderr.decode(errors="replace").strip()[-1500:]
        raise Stop(f"{' '.join(args[:6])} … failed:\n{detail}")
    return done.stdout.decode() if done.stdout else ""


def show(args: list[str], *, env: Mapping[str, str] | None = None) -> None:
    """Run something slow with its output on screen."""
    done = subprocess.run(args, cwd=REPO, env={**os.environ, **(env or {})}, check=False)  # noqa: S603
    if done.returncode != 0:
        raise Stop(f"{' '.join(args)} failed (see above).")


def git(*args: str) -> str:
    return run(["git", *args]).strip()


def in_postgres(*args: str) -> list[str]:
    return ["docker", "compose", "exec", "-T", "postgres", *args]


def psql(sql: str, db: str = DB) -> list[list[str]]:
    out = run(in_postgres(
        "psql", "-X", "-q", "-U", DB_SUPERUSER, "-d", db,
        "-v", "ON_ERROR_STOP=1", "-At", "-F", "\t", "-c", sql,
    ))
    return [line.split("\t") for line in out.splitlines()]


def running_app_services() -> list[str]:
    up = run(["docker", "compose", "ps", "--services", "--status", "running"]).split()
    return [s for s in APP_SERVICES if s in up]


def need_postgres() -> None:
    if "postgres" not in run(["docker", "compose", "ps", "--services", "--status", "running"]).split():
        show(["docker", "compose", "up", "-d", "--wait", "postgres"])


def stop_app() -> None:
    """Nothing may write while the data is copied or swapped."""
    if services := running_app_services():
        print(f"Stopping the app ({', '.join(services)})")
        run(["docker", "compose", "stop", *services])


# ── What is in a database ───────────────────────────────────────────────────


def schemas(db: str = DB) -> list[str]:
    rows = psql("SELECT nspname FROM pg_namespace ORDER BY nspname", db)
    return [r[0] for r in rows if _SCHEMA_RE.match(r[0])]


def migrations(db: str = DB) -> dict[str, str]:
    found = {}
    for schema in schemas(db):
        if psql(f"SELECT to_regclass('{schema}.alembic_version') IS NOT NULL", db) == [["t"]]:
            rows = psql(f"SELECT version_num FROM {schema}.alembic_version", db)  # noqa: S608
            found[schema] = ",".join(sorted(r[0] for r in rows))
    return found


def fingerprint(db: str = DB) -> dict[str, str]:
    """``{table: "rows:hash"}`` for every table that holds people's work."""
    tables = [
        (s, t)
        for s, t in psql("SELECT schemaname, tablename FROM pg_tables ORDER BY 1, 2", db)
        if _SCHEMA_RE.match(s) and t not in _BACKGROUND_TABLES and not t.startswith("report_")
    ]
    if not tables:
        return {}
    # Signing in is not work, so last_login_at does not count.
    query = " UNION ALL ".join(
        f"SELECT '{s}.{t}', count(*) || ':' || "  # noqa: S608 — names come from pg_tables
        f"coalesce(md5(string_agg(h, '' ORDER BY h COLLATE \"C\")), '') "
        f"FROM (SELECT md5((to_jsonb(x) - 'last_login_at')::text) AS h FROM \"{s}\".\"{t}\" x) q"
        for s, t in tables
    )
    return {name: value for name, value in psql(query, db)}


def changed_tables(before: Mapping[str, str], now: Mapping[str, str]) -> list[str]:
    """Human-readable differences, e.g. ``tenant_x.members (3 -> 4 rows)``."""
    lines = []
    for table in sorted({*before, *now}):
        old, new = before.get(table, "0:"), now.get(table, "0:")
        if old != new:
            a, b = old.split(":")[0], new.split(":")[0]
            lines.append(f"{table} ({a} -> {b} rows)" if a != b else f"{table} (edited)")
    return lines


# ── The code's migrations, and whether it knows the dump's ──────────────────


def code_revisions(kind: str) -> set[str]:
    files = (REPO / "alembic" / kind / "versions").glob("*.py")
    return {m[1] for f in files if (m := _REVISION_RE.search(f.read_text()))}


def unknown_migrations(found: Mapping[str, str]) -> list[str]:
    """Schemas at a migration this code does not have: the dump is newer."""
    known = {kind: code_revisions(kind) for kind in ("platform", "tenant")}
    return [
        f"{schema} is at {revision}"
        for schema, revision in sorted(found.items())
        if not set(revision.split(",")) <= known["platform" if schema == "platform" else "tenant"]
    ]


# ── Save files ──────────────────────────────────────────────────────────────


def sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def parts(dump: Path) -> tuple[Path, Path, Path]:
    stem = dump.name.removesuffix(".dump")
    return dump, dump.with_name(f"{stem}.roles.sql"), dump.with_name(f"{stem}.json")


def write_json(path: Path, data: Mapping[str, Any]) -> None:
    tmp = path.with_name(path.name + ".partial")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)


def read_state() -> dict[str, Any]:
    path = backup_dir() / STATE_FILE
    return json.loads(path.read_text()) if path.exists() else {}


def remember(info: Mapping[str, Any], action: str, prints: Mapping[str, str]) -> None:
    write_json(backup_dir() / STATE_FILE, {
        "action": action,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "save_id": info["save_id"],
        "seq": info["seq"],
        "history": info["history"],
        "fingerprint": dict(prints),
    })


def dump_to(folder: Path, label: str, state: Mapping[str, Any]) -> tuple[Path, dict[str, Any]]:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    dump, roles, meta = parts(folder / f"{label}-{stamp}.dump")
    tmp_dump, tmp_roles = (p.with_name(p.name + ".partial") for p in (dump, roles))
    with tmp_dump.open("wb") as f:
        run(in_postgres("pg_dump", "-U", DB_SUPERUSER, "-d", DB, "-Fc"), stdout=f)
    with tmp_roles.open("wb") as f:
        run(in_postgres("pg_dumpall", "-U", DB_SUPERUSER, "--roles-only", "--no-role-passwords"), stdout=f)
    save_id = uuid.uuid4().hex[:12]
    info: dict[str, Any] = {
        "save_id": save_id,
        "seq": int(state.get("seq", 0)) + 1,
        "history": [*state.get("history", []), save_id][-500:],
        "saved_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "system": system_name(),
        "git_commit": git("rev-parse", "--short=12", "HEAD"),
        "git_branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "migrations": migrations(),
        "sha256": {"dump": sha256(tmp_dump), "roles": sha256(tmp_roles)},
    }
    tmp_dump.replace(dump)
    tmp_roles.replace(roles)
    write_json(meta, info)
    return dump, info


def copy_checked(dump: Path, folder: Path) -> Path:
    """Copy a save and read it back. The .json goes last: without it the copy is unfinished."""
    for source in parts(dump):
        target = folder / source.name
        tmp = target.with_name(target.name + ".partial")
        try:
            with source.open("rb") as src, tmp.open("wb") as dst:
                shutil.copyfileobj(src, dst)
                dst.flush()
                os.fsync(dst.fileno())
            tmp.replace(target)
        except OSError as exc:
            raise Stop(
                f"Could not write to {folder} ({exc.strerror}). If this is the Windows drive, Windows "
                "was probably not fully shut down: start Windows, turn off Fast Startup, restart."
            ) from exc
        if sha256(source) != sha256(target):
            raise Stop(f"{target} did not copy correctly.")
    return folder / dump.name


def newest_save(folder: Path) -> Path:
    """The save furthest along the chain. Clocks differ between the two systems, so the
    time only breaks a tie."""
    found = []
    for meta in folder.glob("*.json"):
        dump = meta.with_suffix(".dump")
        try:
            info = json.loads(meta.read_text())
            if dump.exists() and not dump.name.startswith("before-load"):
                found.append((int(info["seq"]), str(info["saved_at"]), dump))
        except (ValueError, KeyError, TypeError):
            continue
    if not found:
        raise Stop(f"No save found in {folder}. Run 'make db-save' on the other system first.")
    return max(found)[2]


def read_save(dump: Path) -> dict[str, Any]:
    roles, meta = parts(dump)[1:]
    for path in (dump, roles):
        if not path.is_file():
            raise Stop(f"{path} is missing.")
    if not meta.is_file():
        return {}
    info: dict[str, Any] = json.loads(meta.read_text())
    if info["sha256"] != {"dump": sha256(dump), "roles": sha256(roles)}:
        raise Stop(f"{dump.name} does not match its checksum: it is damaged or was copied halfway.")
    return info


# ── Would loading lose anything? ────────────────────────────────────────────


def risks(
    info: Mapping[str, Any], state: Mapping[str, Any], now: Mapping[str, str]
) -> list[str]:
    """Reasons why loading this save may lose work. Empty = the normal case."""
    if not now:
        return []  # nothing here yet
    if not state:
        return ["This system has data but no record of a save or load, so I can't tell whether it was carried over."]
    found = []
    if changes := changed_tables(state["fingerprint"], now):
        found.append(
            f"Changes made HERE since the last {state['action']} are in no save:\n      "
            + "\n      ".join(changes)
        )
    if not info:
        found.append("This copy has no record of when and where it was made.")
    elif info["save_id"] == state["save_id"]:
        found.append(
            f"This is the same save as this system's last {state['action']}. "
            "Was the other system's work saved?"
        )
    elif state["save_id"] not in info["history"]:
        found.append("This copy does not build on this system's last save: work was done on both sides.")
    return found


def skipped_save(folder: Path, state: Mapping[str, Any]) -> dict[str, Any] | None:
    """The newest save in the exchange folder, if this system never loaded it."""
    try:
        info = read_save(newest_save(folder))
    except Stop:
        return None
    return None if info["save_id"] in state.get("history", []) else info


def describe(info: Mapping[str, Any]) -> str:
    if not info:
        return "    (no information recorded)"
    versions = sorted(info["migrations"].items())
    return "\n".join([
        f"    Saved at:   {info['saved_at']}",
        f"    System:     {info['system']}",
        f"    Code:       {info['git_commit']} on {info['git_branch']}",
        "    Migrations: " + (", ".join(f"{s} {r}" for s, r in versions) or "none"),
    ])


# ── Commands ────────────────────────────────────────────────────────────────


def cmd_save() -> None:
    exchange = exchange_dir()  # fail before stopping anything
    need_postgres()
    if not fingerprint():
        raise Stop("This database is empty; there is nothing to save.")
    if git("status", "--porcelain"):
        print("NOTE: some code changes are not committed. They will not be on the other system.")
    elif not git("branch", "-r", "--contains", "HEAD"):
        print("NOTE: this commit is not on GitHub yet. Run 'git push'.")
    stop_app()
    state = read_state()
    skipped = skipped_save(exchange, state)
    dump, info = dump_to(backup_dir(), "sacco", state)
    target = copy_checked(dump, exchange)
    remember(info, "save", fingerprint())
    print(f"Saved and checked:\n{describe(info)}\n    Copy here:  {dump}\n    Exchange:   {target}")
    if skipped:
        print(f"\nWARNING: this system never loaded the save made at {skipped['saved_at']} on "
              f"{skipped['system']}. Its work is not in this save.\nBoth saves are kept; 'make db-load "
              "FILE=<dump>' on the other system chooses one.\n")
    print("It is safe to restart now. The app is stopped so that nothing changes after the save;")
    print("to keep working here, run 'docker compose up -d' and save again before you leave.")


def check_key(db: str) -> None:
    rows = psql(
        "SELECT encode(private_key_encrypted,'hex'), encode(private_key_nonce,'hex'),"
        " encode(private_key_tag,'hex') FROM platform.jwt_signing_keys WHERE deleted_at IS NULL",
        db,
    )
    if not rows:
        return
    try:
        kek = validate_kek(setting("JWT_KEK"))
        for ciphertext, nonce, tag in rows:
            decrypt_private_key(bytes.fromhex(ciphertext), bytes.fromhex(nonce), bytes.fromhex(tag), kek)
    except ValueError:
        raise Stop(
            "JWT_KEK in .env is missing or differs from the system that made this save, so nobody "
            "could sign in. Copy JWT_KEK from that system's .env. Nothing was replaced."
        ) from None


def dump_migrations(dump: Path) -> dict[str, str]:
    """Read the migration versions out of the dump, without restoring it."""
    with dump.open("rb") as f:
        sql = run(in_postgres("pg_restore", "--data-only", "-t", "alembic_version", "-f", "-"), stdin=f)
    found = {}
    for schema, body in re.findall(r"^COPY (\w+)\.alembic_version .*?;\n(.*?)^\\\.$", sql, re.M | re.S):
        found[schema] = ",".join(sorted(body.split()))
    return found


def restore_roles(roles: Path) -> None:
    """Create roles this server lacks. Existing ones stay as they are."""
    have = {r[0] for r in psql("SELECT rolname FROM pg_roles", "postgres")}
    for name in re.findall(r"^CREATE ROLE (\w+);$", roles.read_text(), re.M):
        if name not in have:
            # Only the name is taken from the file; 'make db-update' sets the rest.
            psql(f'CREATE ROLE "{name}" NOLOGIN', "postgres")


def swap_in(new: str) -> None:
    """Put the restored database in place of the current one, both or neither."""
    old = f"{DB}_old_{uuid.uuid4().hex[:8]}"
    psql(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"  # noqa: S608
        f" WHERE datname IN ('{DB}', '{new}') AND pid <> pg_backend_pid()",
        "postgres",
    )
    psql(
        f'BEGIN; ALTER DATABASE "{DB}" RENAME TO "{old}";'
        f' ALTER DATABASE "{new}" RENAME TO "{DB}"; COMMIT;',
        "postgres",
    )
    psql(f'DROP DATABASE "{old}" WITH (FORCE)', "postgres")


def cmd_load(file: Path | None) -> None:
    if setting("APP_ENV", "development") in {"production", "staging"}:
        raise Stop("This replaces the whole database. It only works on a development system.")
    dump = file.expanduser().resolve() if file else newest_save(exchange_dir())
    info = read_save(dump)
    need_postgres()
    if newer := unknown_migrations(dump_migrations(dump)):
        where = f" It was made on {info['git_branch']} at {info['git_commit']}." if info else ""
        raise Stop(
            f"This copy is newer than the code here ({'; '.join(newer)}).{where}\n"
            "Run 'git pull', or switch to that branch, then try again."
        )
    stop_app()
    state, now = read_state(), fingerprint()
    problems = risks(info, state, now)

    print(f"\nLOAD   {dump}\n{describe(info)}\n\nREPLACES the database on {system_name()}:")
    if state:
        print(f"    Last {state['action']}:  {state['at']} (save {state['save_id']})")
    if not problems:
        print("    Nothing unsaved here." if now else "    It is empty.")
    for problem in problems:
        print(f"\n  WARNING: {problem}")

    phrase = CONFIRM_LOSS if problems else CONFIRM
    try:
        answer = input(f"\nType '{phrase}' to go on: ").strip()
    except EOFError:
        answer = ""
    if answer != phrase:
        raise Stop("Nothing was replaced. 'docker compose up -d' starts the app again.")

    if now:
        backup, _ = dump_to(backup_dir(), "before-load", state)
        print(f"Backed up this system's data to {backup}")
    restore_roles(parts(dump)[1])
    new = f"{DB}_load_{uuid.uuid4().hex[:8]}"
    psql(f'CREATE DATABASE "{new}"', "postgres")
    try:
        with dump.open("rb") as f:
            run(in_postgres("pg_restore", "-U", DB_SUPERUSER, "-d", new, "--exit-on-error"), stdin=f)
        check_key(new)
        # These markers say what the OTHER system's search index holds.
        psql("DELETE FROM platform.search_index_state", new)
        swap_in(new)
    except BaseException:
        psql(f'DROP DATABASE IF EXISTS "{new}" WITH (FORCE)', "postgres")
        raise
    if info:
        remember(info, "load", fingerprint())
    else:
        (backup_dir() / STATE_FILE).unlink(missing_ok=True)
    print("Loaded. Now run 'make db-update' to bring it up to this code and start the app.")


def rebuild_search() -> None:
    """Refill this system's index from PostgreSQL and drop entries that no longer exist."""
    psql("DELETE FROM platform.search_index_state")
    for task in ("reconcile.reconcile_search_indexes", "sweep.sweep_deleted_search_docs"):
        run(["docker", "compose", "exec", "-T", "worker", "celery", "-A", "app.workers.celery_app",
             "call", f"app.core.search.{task}"])
    print("Search is being refilled; it takes about a minute.")


def cmd_update() -> None:
    show(["docker", "compose", "up", "-d", "--wait", "postgres", "redis", "rabbitmq", "elasticsearch"])
    state = read_state()
    clean = bool(state) and not changed_tables(state["fingerprint"], fingerprint())
    show(["docker", "compose", "build", "api"])
    stop_app()
    # As the superuser, then as the owner: the same split as on staging.
    roles_env = {
        "DATABASE_URL": f"postgresql+asyncpg://{DB_SUPERUSER}:sacco@postgres:5432/{DB}",
        "DB_OWNER_PASSWORD": setting("DB_OWNER_PASSWORD", "sacco_owner_dev"),
        "DB_APP_PASSWORD": setting("DB_APP_PASSWORD", "sacco_app_dev"),
    }
    once = ["docker", "compose", "run", "--rm", "--no-deps", "-T"]
    pass_env = [arg for name in roles_env for arg in ("-e", name)]
    show([*once, *pass_env, "provisioner", "python", "-m", "scripts.setup_db_roles"], env=roles_env)
    show([*once, "provisioner", "alembic", "upgrade", "head"])
    show([*once, "provisioner", "python", "-m", "scripts.migrate_all_tenants"])
    if clean:
        # A migration is not somebody's work.
        remember(state, state["action"], fingerprint())
    show(["docker", "compose", "up", "-d"])
    rebuild_search()


def main() -> int:
    parser = argparse.ArgumentParser(prog="dev_db", description="Carry the development database across.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("save")
    commands.add_parser("load").add_argument("--file", type=Path)
    commands.add_parser("update")
    commands.add_parser("search-rebuild")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.command == "save":
            cmd_save()
        elif args.command == "load":
            cmd_load(args.file)
        elif args.command == "update":
            cmd_update()
        else:
            rebuild_search()
    except Stop as problem:
        print(f"\nSTOPPED: {problem}", file=sys.stderr)
        if args.command == "save":
            print("NOT READY TO SWITCH: this save did not finish.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
