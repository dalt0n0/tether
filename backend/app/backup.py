"""Backups: one encrypted file holding a consistent copy of the database, and the command that puts it back.

    python -m app.backup now | list | verify FILE | restore FILE      (FILE: a name from the list, a path, or - for stdin)

Everything Tether stores is in one SQLite database. A backup is a snapshot of it, compressed and encrypted with a key
derived from SECRET_KEY. Chats hold output from people's servers, and a backup usually ends up on another machine, so it
must not be readable there. Restoring needs the same SECRET_KEY, as the credentials inside the database always did.

File: MAGIC, header length (4 bytes), header (JSON), then the compressed database in pieces of CHUNK bytes, each sealed
with AES-256-GCM. The key belongs to one file (random salt), so the piece number can be the nonce. The last piece is
marked, and every piece is bound to the header: a file that was cut short, reordered or changed doesn't open.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import sys
import threading
import time
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import IO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import __version__, db, updates
from .settings import settings

log = logging.getLogger("tether.backup")

MAGIC = b"TETHERB1"
CHUNK = 1024 * 1024
TAG = 16
SPARE = 100 * 1024 * 1024  # a backup never takes the last of the disk: Tether itself needs room to write
FIRST_CHECK = 120          # seconds after start
RETRY = 3600               # after a failed backup
DAY = 86400
# tether-<this installation>-<UTC time>-<version>.tbk
NAME = re.compile(r"tether-([0-9a-f]{6})-(\d{8}T\d{6}Z)-\d{1,6}\.\d{1,6}\.\d{1,6}(?:-[0-9A-Za-z.]{1,30})?\.tbk")
TEMP = re.compile(r"\.(backup|verify|restore)-[0-9a-f]{8}\.db(-journal)?")  # in the data folder
SIGN_INS = ("sessions", "resume_keys")  # left out: a restored server starts with everyone signed out

_busy = threading.Lock()


class BackupError(Exception):
    """Says what went wrong in words an admin can act on."""


# ------------------------------------------------------------------ file format ----
def _key(salt: bytes, use: bytes) -> bytes:
    return HKDF(hashes.SHA256(), 32, salt, b"tether-backup:" + use).derive(settings.secret_key.encode())


def _nonce(n: int, last: bool) -> bytes:
    return n.to_bytes(11, "big") + (b"\1" if last else b"\0")


def _seal(src: IO[bytes], out: IO[bytes]) -> str:
    """Compress and encrypt src into out. Returns the SHA-256 of what was read."""
    salt = secrets.token_bytes(16)
    header = json.dumps({"version": __version__, "created_at": int(time.time()), "salt": base64.b64encode(salt).decode(),
                         "check": _key(salt, b"check")[:16].hex()}).encode()
    out.write(MAGIC + len(header).to_bytes(4, "big") + header)
    gcm, digest, pack = AESGCM(_key(salt, b"data")), hashlib.sha256(), zlib.compressobj(6)
    buf, n = bytearray(), 0
    while data := src.read(CHUNK):
        digest.update(data)
        buf += pack.compress(data)
        while len(buf) > CHUNK:  # the rest is never empty here, so the last piece is always the one below
            out.write(gcm.encrypt(_nonce(n, False), bytes(buf[:CHUNK]), header))
            del buf[:CHUNK]
            n += 1
    buf += pack.flush()
    while len(buf) > CHUNK:
        out.write(gcm.encrypt(_nonce(n, False), bytes(buf[:CHUNK]), header))
        del buf[:CHUNK]
        n += 1
    out.write(gcm.encrypt(_nonce(n, True), bytes(buf), header))
    return digest.hexdigest()


def _read_header(src: IO[bytes]) -> tuple[bytes, dict]:
    if src.read(len(MAGIC)) != MAGIC:
        raise BackupError("This isn't a Tether backup.")
    size = int.from_bytes(src.read(4), "big")
    raw = src.read(size) if 0 < size <= 4096 else b""
    try:
        h = json.loads(raw)
        salt, check = base64.b64decode(h["salt"]), h["check"]
        h["created_at"] = float(h["created_at"])
        if updates.parse(h["version"]) is None:
            raise ValueError
        same_key = hmac.compare_digest(_key(salt, b"check")[:16].hex().encode(), check.encode())
    except (ValueError, KeyError, TypeError, AttributeError):
        raise BackupError("This backup is damaged: its header can't be read.")
    if not same_key:
        raise BackupError("This backup was made with a different SECRET_KEY. Put the SECRET_KEY from the old server's .env "
                          "into this one's and try again.")
    return raw, h


def _open(src: IO[bytes]) -> tuple[dict, Iterator[bytes]]:
    """A backup's header, and the database inside it piece by piece. Every piece is checked before it is handed out."""
    raw, h = _read_header(src)
    return h, _pieces(src, raw, h)


def _pieces(src: IO[bytes], raw: bytes, h: dict) -> Iterator[bytes]:
    gcm, unpack = AESGCM(_key(base64.b64decode(h["salt"]), b"data")), zlib.decompressobj()
    piece, n = src.read(CHUNK + TAG), 0
    try:
        while True:
            following = src.read(CHUNK + TAG)
            data = gcm.decrypt(_nonce(n, not following), piece, raw)
            while data:
                yield unpack.decompress(data, 4 * CHUNK)
                data = unpack.unconsumed_tail
            if not following:
                break
            piece, n = following, n + 1
        yield unpack.flush()
    except (InvalidTag, ValueError, zlib.error):
        raise BackupError("This backup is damaged or incomplete.")
    if not unpack.eof:
        raise BackupError("This backup is damaged or incomplete.")


# ---------------------------------------------------------------- making a backup ----
def _room(folder: Path, need: int, what: str) -> None:
    free = shutil.disk_usage(folder).free
    if free < need + SPARE:
        raise BackupError(f"Not enough free space for {what}: {free // 2**20:,} MB free, "
                          f"{(need + SPARE) // 2**20:,} MB needed.")


def _snapshot(to: Path) -> None:
    """A consistent copy while Tether keeps running, without the sign-ins."""
    src = sqlite3.connect(settings.db_path, timeout=30, isolation_level=None)
    try:
        src.execute("VACUUM INTO ?", (str(to),))
    finally:
        src.close()
    c = sqlite3.connect(to, isolation_level=None)
    try:
        c.execute("PRAGMA secure_delete=ON")
        for table in SIGN_INS:
            c.execute(f"DELETE FROM {table}")  # nosec B608: our own constants
        _check_db(c)
    finally:
        c.close()


def _check_db(c: sqlite3.Connection) -> dict[str, int]:
    """Raises unless this is an intact Tether database. Returns a few counts to show a person."""
    try:
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise BackupError("The database in it is damaged.")
        return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]  # nosec B608: our own constants
                for t in ("users", "conversations", "messages", "audit")}
    except sqlite3.DatabaseError:
        raise BackupError("It doesn't hold a readable Tether database.")


def _folder() -> Path:
    if not settings.backup_dir:
        raise BackupError("No backup folder is set (BACKUP_DIR).")
    return settings.backup_dir


def _install_id() -> str:
    """Several Tethers may share a folder; each lists and clears out only its own backups."""
    known = db.get_setting("backup_id")
    if not known:
        known = secrets.token_hex(3)
        db.set_setting("backup_id", known)
    return known


def make() -> dict:
    """Write one backup, read it back to prove it opens, then clear out old ones."""
    if not _busy.acquire(blocking=False):
        raise BackupError("A backup is already running.")
    started, state = time.time(), db.get_setting("backup_state") or {}
    temp = settings.data_dir / f".backup-{secrets.token_hex(4)}.db"
    partial: Path | None = None
    try:
        folder = _folder()
        stamp = started
        while (folder / (name := f"tether-{_install_id()}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(stamp))}-{__version__}.tbk")).exists():
            stamp += 1  # two in one second: never write over the first
        try:
            _sweep(settings.data_dir, TEMP)
            size = sum(p.stat().st_size for p in settings.data_dir.glob("tether.db*") if p.name in ("tether.db", "tether.db-wal"))
            _room(settings.data_dir, size, "a temporary copy of the database")
            _snapshot(temp)
            _room(folder, temp.stat().st_size, "the backup")
            partial = folder / f".{name}.partial"
            with open(temp, "rb") as src, open(partial, "xb") as out:
                with contextlib.suppress(OSError):  # not every network share has permissions
                    os.chmod(partial, 0o600)
                digest = _seal(src, out)
                out.flush()
                os.fsync(out.fileno())
            back = hashlib.sha256()
            with open(partial, "rb") as f:
                for data in _open(f)[1]:
                    back.update(data)
            if back.hexdigest() != digest:
                raise BackupError("The backup didn't read back the way it was written. Check the disk it is on.")
            os.replace(partial, folder / name)
        except OSError as e:
            raise BackupError(f"Couldn't write the backup to {folder}: {e.strerror or type(e).__name__}.")
        except sqlite3.Error as e:
            raise BackupError(f"Couldn't copy the database: {e}.")
        state.update(ok_at=started, name=name, size=(folder / name).stat().st_size,
                     seconds=round(time.time() - started, 1), error=None)
        log.info("backup written: %s", name)
        with contextlib.suppress(OSError):
            _clear_out(folder)
        return state
    except BackupError as e:
        state["error"] = str(e)
        log.error("backup failed: %s", e)
        raise
    finally:
        for p in (temp, partial):
            if p:
                with contextlib.suppress(OSError):
                    p.unlink(missing_ok=True)
        state["tried_at"] = started
        db.set_setting("backup_state", state)
        _busy.release()


def listing() -> list[dict]:
    """This installation's backups, newest first."""
    if not settings.backup_dir:
        return []
    out = []
    try:
        for p in settings.backup_dir.iterdir():
            m = NAME.fullmatch(p.name)
            if m and m[1] == _install_id() and p.is_file() and not p.is_symlink():
                out.append({"name": p.name, "size": p.stat().st_size, "created_at": _stamp(m[2])})
    except OSError:
        return []
    return sorted(out, key=lambda b: b["name"], reverse=True)


def _stamp(text: str) -> float:
    import calendar
    return float(calendar.timegm(time.strptime(text, "%Y%m%dT%H%M%SZ")))


def keep(backups: list[dict], days: int, now: float) -> set[str]:
    """Everything from the last 24 hours, then the newest of each day, for that many days that have one.

    Counting days with a backup, not calendar days, means old backups stay when new ones have stopped coming."""
    newest: dict[int, str] = {}
    for b in sorted(backups, key=lambda b: b["created_at"]):
        newest[int(b["created_at"] // DAY)] = b["name"]
    kept = {newest[d] for d in sorted(newest, reverse=True)[:days]}
    return kept | {b["name"] for b in backups if b["created_at"] > now - DAY}


def _clear_out(folder: Path) -> None:
    from .agent import cfg
    mine = listing()
    kept = keep(mine, int(cfg("backup_keep_days")), time.time())
    for b in mine:
        if b["name"] not in kept:
            (folder / b["name"]).unlink(missing_ok=True)
    _sweep(folder, re.compile(rf"\.tether-{_install_id()}-.*\.partial"))


def _sweep(folder: Path, names: re.Pattern) -> None:
    """Remove unfinished files of a run that was killed. A day old, so never those of one still going."""
    for p in folder.iterdir():
        if names.fullmatch(p.name) and p.stat().st_mtime < time.time() - DAY:
            p.unlink(missing_ok=True)


# ------------------------------------------------------------------------ schedule ----
def due(now: float, minute: int, state: dict) -> bool:
    """One backup per day at this minute (UTC). One that was missed, because Tether was off, is made up for."""
    slot = now // DAY * DAY + minute * 60
    if slot > now:
        slot -= DAY
    return (state.get("ok_at") or 0) < slot and now - (state.get("tried_at") or 0) >= RETRY


def problem() -> str | None:
    """Why there is no recent backup, if there should be one."""
    from .agent import cfg
    if not settings.backup_dir or not cfg("backup_enabled"):
        return None
    st = db.get_setting("backup_state") or {}
    if st.get("error"):
        return st["error"]
    if st.get("ok_at") and time.time() - st["ok_at"] > 2 * DAY:
        return "The last backup is more than two days old."
    return None


def same_disk() -> bool:
    """Backups on the disk that holds the data don't survive that disk."""
    try:
        return os.stat(_folder()).st_dev == os.stat(settings.data_dir).st_dev
    except (OSError, BackupError):
        return False


async def watch(setting: Callable[[str], object]) -> None:
    await asyncio.sleep(FIRST_CHECK)
    while True:
        try:
            if settings.backup_dir and setting("backup_enabled") and due(
                    time.time(), int(setting("backup_minute")), db.get_setting("backup_state") or {}):
                await asyncio.to_thread(make)
        except BackupError:
            pass  # logged, and shown to admins
        except Exception:
            log.exception("backup")
        await asyncio.sleep(60)


# ------------------------------------------------------------------------- restore ----
@contextlib.contextmanager
def _source(name: str) -> Iterator[IO[bytes]]:
    if name == "-":
        yield sys.stdin.buffer
        return
    path = settings.backup_dir / name if settings.backup_dir and NAME.fullmatch(name) else Path(name)
    try:
        f = open(path, "rb")
    except OSError as e:
        raise BackupError(f"Can't open {path}: {e.strerror}.")
    with f:
        yield f


def _unpack(name: str, to: Path) -> tuple[dict, dict[str, int]]:
    """Decrypt a backup to a file next to the database and check it. Returns its header and counts."""
    with _source(name) as src:
        h, pieces = _open(src)
        try:
            with open(to, "xb") as out:
                with contextlib.suppress(OSError):
                    os.chmod(to, 0o600)
                for data in pieces:
                    out.write(data)
                out.flush()
                os.fsync(out.fileno())
        except OSError as e:
            raise BackupError(f"Couldn't write to {to.parent}: {e.strerror}.")
    c = sqlite3.connect(to, isolation_level=None)
    try:
        return h, _check_db(c)
    finally:
        c.close()


def _stopped(path: Path) -> None:
    """Raises while Tether runs: SQLite only leaves WAL mode when nobody else has the database open. This also
    folds the last writes into the main file, so the copy that is set aside is complete."""
    if not path.exists():
        return
    c = sqlite3.connect(path, timeout=1, isolation_level=None)
    try:
        running = c.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "wal"
    except sqlite3.OperationalError as e:
        running = "locked" in str(e)
    except sqlite3.DatabaseError:
        running = False  # too damaged to tell, which may be why someone is restoring
    finally:
        c.close()
    if running:
        raise BackupError("Tether is still running. Stop it first: docker compose stop tether")


def restore(name: str, confirm: Callable[[dict, dict[str, int]], bool]) -> Path | None:
    """Put a backup in place of the database. Returns where the old database went (None: there was none)."""
    live = settings.db_path
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    _stopped(live)
    temp = settings.data_dir / f".restore-{secrets.token_hex(4)}.db"
    try:
        h, counts = _unpack(name, temp)
        theirs, ours = updates.parse(h["version"]), updates.parse(__version__)
        if theirs and ours and theirs > ours:
            raise BackupError(f"This backup is from Tether {h['version']}, and this is {__version__}. Install "
                              f"{h['version']} or newer first.")
        if not confirm(h, counts):
            raise BackupError("Nothing was changed.")
        _stopped(live)  # again: it may have been started while the question was open
        aside = None
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        for suffix in ("-wal", "-shm", ""):
            old = live.with_name(live.name + suffix)
            if old.exists():
                aside = live.with_name(f"{live.name}.before-restore-{stamp}{suffix}")
                old.rename(aside)
        os.replace(temp, live)
        return aside
    except OSError as e:
        raise BackupError(f"Couldn't swap the database files in {settings.data_dir}: {e.strerror}.")
    finally:
        temp.unlink(missing_ok=True)


# ------------------------------------------------------------------------- command ----
def _describe(h: dict, counts: dict[str, int]) -> str:
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(h["created_at"]))
    return (f"Backup from {when}, Tether {h['version']}: {counts['users']} users, {counts['conversations']} chats, "
            f"{counts['messages']} messages, {counts['audit']} audit entries.")


def _ask(h: dict, counts: dict[str, int]) -> bool:
    print(_describe(h, counts))
    if not sys.stdin.isatty():
        raise BackupError("Add --yes to restore without being asked.")
    return input("Replace everything in Tether with this backup? Type yes: ").strip().lower() == "yes"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.backup", description="Back up Tether, or restore a backup.")
    sub = p.add_subparsers(dest="do", required=True)
    sub.add_parser("now", help="make a backup")
    sub.add_parser("list", help="list the backups in the backup folder")
    sub.add_parser("verify", help="check that a backup opens and is complete").add_argument("file")
    r = sub.add_parser("restore", help="replace the database with a backup (Tether must be stopped)")
    r.add_argument("file")
    r.add_argument("--yes", action="store_true", help="don't ask")
    a = p.parse_args(argv)
    try:
        if len(settings.secret_key) < 32:
            raise BackupError("SECRET_KEY isn't set. Run this the way the README shows, so it gets Tether's .env.")
        if a.do == "now":
            st = make()
            print(f"{st['name']}  {st['size'] / 2**20:.1f} MB")
        elif a.do == "list":
            # every installation's: after a move, the database that knows our own id is the one being restored
            try:
                found = sorted((x for x in _folder().iterdir() if NAME.fullmatch(x.name)),
                               key=lambda x: x.name.split("-")[2], reverse=True)
            except OSError as e:
                raise BackupError(f"Can't read {_folder()}: {e.strerror}.")
            for x in found:
                print(f"{x.name}  {x.stat().st_size / 2**20:.1f} MB")
            if not found:
                print(f"No backups in {_folder()}.")
        elif a.do == "verify":
            temp = settings.data_dir / f".verify-{secrets.token_hex(4)}.db"
            try:
                print(_describe(*_unpack(a.file, temp)))
                print("It opens and is complete.")
            finally:
                temp.unlink(missing_ok=True)
        else:
            def say_yes(h: dict, counts: dict[str, int]) -> bool:
                print(_describe(h, counts))
                return True
            aside = restore(a.file, say_yes if a.yes else _ask)
            print("Restored. Start Tether again: docker compose up -d")
            if aside:
                print(f"The database it replaced is kept as {aside}. Delete it once you're happy with the result.")
    except BackupError as e:
        print(f"{e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
