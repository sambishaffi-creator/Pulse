"""Streaming AES-256-GCM encryption for database backups.

File layout:  MAGIC(6) | salt(16) | nonce_prefix(8) | chunks...
Each chunk:   length(4, big endian) | AES-GCM ciphertext+tag
The chunk's nonce is nonce_prefix || counter(4); the associated data marks the
final chunk, so truncating the file is detected on decryption. The key comes
from a passphrase via scrypt.
"""
import os
import struct

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"SPBK1\x00"
CHUNK = 1024 * 1024


class BackupCryptoError(Exception):
    pass


def _key(passphrase: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(passphrase.encode("utf-8"))


def encrypt_file(src_path: str, dst_path: str, passphrase: str) -> None:
    if len(passphrase) < 16:
        raise BackupCryptoError("BACKUP_ENCRYPTION_PASSPHRASE must be at least 16 characters.")
    salt, prefix = os.urandom(16), os.urandom(8)
    aes = AESGCM(_key(passphrase, salt))
    with open(src_path, "rb") as src, open(dst_path, "wb") as dst:
        dst.write(MAGIC + salt + prefix)
        counter, block = 0, src.read(CHUNK)
        while True:
            nxt = src.read(CHUNK)
            final = not nxt
            ct = aes.encrypt(prefix + struct.pack(">I", counter), block, b"F" if final else b"M")
            dst.write(struct.pack(">I", len(ct)) + ct)
            if final:
                break
            counter, block = counter + 1, nxt


def decrypt_file(src_path: str, dst_path: str, passphrase: str) -> None:
    with open(src_path, "rb") as src:
        header = src.read(len(MAGIC) + 24)
        if len(header) < len(MAGIC) + 24 or not header.startswith(MAGIC):
            raise BackupCryptoError("Not an encrypted StudyPulse backup.")
        salt, prefix = header[len(MAGIC):len(MAGIC) + 16], header[len(MAGIC) + 16:]
        aes = AESGCM(_key(passphrase, salt))
        counter, saw_final = 0, False
        with open(dst_path, "wb") as dst:
            while True:
                raw_len = src.read(4)
                if not raw_len:
                    break
                if saw_final or len(raw_len) < 4:
                    raise BackupCryptoError("Backup file is corrupt (data after the final block).")
                (length,) = struct.unpack(">I", raw_len)
                ct = src.read(length)
                if len(ct) != length:
                    raise BackupCryptoError("Backup file is truncated.")
                nonce = prefix + struct.pack(">I", counter)
                try:
                    dst.write(aes.decrypt(nonce, ct, b"M"))
                except Exception:
                    try:
                        dst.write(aes.decrypt(nonce, ct, b"F"))
                        saw_final = True
                    except Exception as exc:
                        raise BackupCryptoError("Wrong passphrase or corrupted backup.") from exc
                counter += 1
        if not saw_final:
            raise BackupCryptoError("Backup file is truncated (no final block).")
