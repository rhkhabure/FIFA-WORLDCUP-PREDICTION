"""Encrypt backup copies that leave the laptop (plan Phase 8, S1).

The laptop's disk is encrypted (BitLocker/Device Encryption), which covers the
databases and the local backups. A copy put on a USB stick or in cloud storage
is not covered, so this writes AES-256-GCM encrypted copies with a key derived
from a passphrase (scrypt). Without the passphrase the copy is unreadable.

    # newest football and NBA backups -> encrypted files in <dir>
    python v4_web/scripts/export_encrypted_backup.py export --to E:/offsite
    # restore one
    python v4_web/scripts/export_encrypted_backup.py decrypt E:/offsite/x.db.mdenc --to restored.db

The passphrase comes from BACKUP_PASSPHRASE or an interactive prompt. Keep it
somewhere other than the backup (a password manager); it cannot be recovered.
Needs the `cryptography` package (installed in .venv-train).

File format: b"MDENC1" | 16-byte salt | 12-byte nonce | ciphertext+tag.
The original file name is bound to the ciphertext as associated data.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

MAGIC = b"MDENC1"
BACKUP_DIR = Path.home() / "Documents" / "MeliosDira-backups"
SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1}


def _key(passphrase: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return Scrypt(salt=salt, length=32, **SCRYPT).derive(passphrase.encode("utf-8"))


def encrypt_bytes(data: bytes, passphrase: str, name: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, nonce = os.urandom(16), os.urandom(12)
    return MAGIC + salt + nonce + AESGCM(_key(passphrase, salt)).encrypt(nonce, data, name.encode())


def decrypt_bytes(blob: bytes, passphrase: str, name: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not blob.startswith(MAGIC):
        raise ValueError("not a Melios Dira encrypted backup")
    salt, nonce, body = blob[6:22], blob[22:34], blob[34:]
    return AESGCM(_key(passphrase, salt)).decrypt(nonce, body, name.encode())


def newest_backups(directory: Path = BACKUP_DIR) -> list[Path]:
    picks = []
    for prefix in ("football-predictions-", "nba-predictions-"):
        files = sorted(directory.glob(f"{prefix}*.db"))
        if files:
            picks.append(files[-1])
    return picks


def passphrase(confirm: bool) -> str:
    value = os.environ.get("BACKUP_PASSPHRASE")
    if value:
        return value
    value = getpass.getpass("Backup passphrase: ")
    if confirm and getpass.getpass("Repeat passphrase: ") != value:
        raise SystemExit("Passphrases do not match")
    if len(value) < 12:
        raise SystemExit("Use a passphrase of at least 12 characters")
    return value


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("export")
    ex.add_argument("--to", type=Path, required=True)
    ex.add_argument("files", nargs="*", type=Path, help="default: newest football and NBA backups")
    de = sub.add_parser("decrypt")
    de.add_argument("file", type=Path)
    de.add_argument("--to", type=Path, required=True)
    args = ap.parse_args()

    if args.cmd == "export":
        files = args.files or newest_backups()
        if not files:
            raise SystemExit(f"No backups found in {BACKUP_DIR}")
        secret = passphrase(confirm=True)
        args.to.mkdir(parents=True, exist_ok=True)
        for f in files:
            out = args.to / (f.name + ".mdenc")
            out.write_bytes(encrypt_bytes(f.read_bytes(), secret, f.name))
            print(f"encrypted {f.name} -> {out}")
        return 0
    name = args.file.name.removesuffix(".mdenc")
    try:
        data = decrypt_bytes(args.file.read_bytes(), passphrase(confirm=False), name)
    except Exception as exc:
        raise SystemExit(f"Could not decrypt (wrong passphrase or damaged file): {type(exc).__name__}")
    args.to.write_bytes(data)
    print(f"decrypted {args.file.name} -> {args.to}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
