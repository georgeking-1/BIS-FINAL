import hashlib

import pytest

from pipeline.acquire import matches_manifest, write_atomic


def test_interrupted_download_preserves_previous_file(tmp_path):
    dest = tmp_path / "general.csv"
    dest.write_bytes(b"original")

    def interrupted():
        yield b"partial"
        raise ConnectionError("stream interrupted")

    with pytest.raises(ConnectionError):
        write_atomic(dest, interrupted())
    assert dest.read_bytes() == b"original"
    assert list(tmp_path.iterdir()) == [dest]

    checksum = write_atomic(dest, [b"com", b"plete"])
    assert dest.read_bytes() == b"complete"
    assert checksum == hashlib.sha256(b"complete").hexdigest()


def test_cached_download_requires_matching_size_and_digest(tmp_path):
    path = tmp_path / "hrrp.tsv"
    entry = {"bytes": 4, "sha256": hashlib.sha256(b"data").hexdigest()}
    assert not matches_manifest(path, entry)
    for content in (b"da", b"xxxx"):
        path.write_bytes(content)
        assert not matches_manifest(path, entry)
    path.write_bytes(b"data")
    assert matches_manifest(path, entry)
