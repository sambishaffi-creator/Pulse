import os
import pytest
from app.services.backup_crypto import encrypt_file, decrypt_file, BackupCryptoError

PASS = "a-long-test-passphrase-123"


def _roundtrip_file(tmp_path, size):
    src = tmp_path / "in.bin"; src.write_bytes(os.urandom(size))
    enc, out = tmp_path / "x.enc", tmp_path / "out.bin"
    encrypt_file(str(src), str(enc), PASS)
    return src, enc, out


@pytest.mark.parametrize("size", [0, 1, 1024 * 1024, 3 * 1024 * 1024 + 17])
def test_round_trip_including_chunk_boundaries(tmp_path, size):
    src, enc, out = _roundtrip_file(tmp_path, size)
    decrypt_file(str(enc), str(out), PASS)
    assert out.read_bytes() == src.read_bytes()
    assert enc.read_bytes()[:6] == b"SPBK1\x00"


def test_wrong_passphrase_is_rejected(tmp_path):
    _, enc, out = _roundtrip_file(tmp_path, 5000)
    with pytest.raises(BackupCryptoError):
        decrypt_file(str(enc), str(out), "not-the-right-passphrase")


def test_truncation_is_detected(tmp_path):
    _, enc, out = _roundtrip_file(tmp_path, 3 * 1024 * 1024)
    data = enc.read_bytes()
    first_chunk_end = 6 + 24 + 4 + int.from_bytes(data[30:34], "big")
    enc.write_bytes(data[:first_chunk_end])                    # drop later chunks cleanly
    with pytest.raises(BackupCryptoError):
        decrypt_file(str(enc), str(out), PASS)


def test_tampering_is_detected(tmp_path):
    _, enc, out = _roundtrip_file(tmp_path, 5000)
    data = bytearray(enc.read_bytes()); data[-5] ^= 0xFF; enc.write_bytes(bytes(data))
    with pytest.raises(BackupCryptoError):
        decrypt_file(str(enc), str(out), PASS)


def test_short_passphrase_refused(tmp_path):
    src = tmp_path / "a"; src.write_bytes(b"x")
    with pytest.raises(BackupCryptoError):
        encrypt_file(str(src), str(tmp_path / "b"), "short")


def test_restore_verify_accepts_complete_dump_and_rejects_partial(tmp_path):
    import gzip, importlib
    restore = importlib.import_module("restore_database")
    good = tmp_path / "good.sql.gz"
    with gzip.open(good, "wt") as fh:
        fh.write("CREATE TABLE a (id int);\nINSERT INTO a VALUES (1);\n-- PostgreSQL database dump complete\n")
    assert restore.verify(str(good))["tables"] == 1
    partial = tmp_path / "partial.sql.gz"
    with gzip.open(partial, "wt") as fh:
        fh.write("CREATE TABLE a (id int);\nINSERT INTO a VALUES (1);\n")
    with pytest.raises(SystemExit):
        restore.verify(str(partial))
