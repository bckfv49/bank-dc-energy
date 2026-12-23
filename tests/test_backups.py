import hashlib
import json
import os

import pytest

from backups import Backups


@pytest.fixture
def store(tmp_path):
    return Backups(tmp_path, os.urandom(32))


def test_chain(store):
    states = [
        {"config": {"days": 120}, "asset:1": "первый файл", "asset:2": 1},
        {"config": {"days": 90}, "asset:2": True, "event:1": ["Архив", 1]},
        {"config": {"days": 90}, "event:1": ["Архив", 1], "history": None}
    ]
    ids = [store.create(s, incremental=i > 0) for i, s in enumerate(states)]
    for i, (id, state) in enumerate(zip(ids, states)):
        data = json.dumps(state, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":")).encode()
        assert store.restore(id) == state
        assert store.verify(id) == {
            "depth": i + 1, "count": len(state), "sha256": hashlib.sha256(data).hexdigest()
        }
    assert store.restore(ids[1])["asset:2"] is True
    rows = store.list()
    assert [r["id"] for r in rows] == ids[::-1]
    assert [r["changed"] for r in rows] == [1, 3, 3]
    assert [r["removed"] for r in rows] == [1, 1, 0]
    assert [r["parent"] for r in rows] == [ids[1], ids[0], ""]
    assert all(r["size"] > 0 and not r["error"] for r in rows)


def test_empty_and_unchanged(store):
    with pytest.raises(ValueError, match="полную"):
        store.create({}, incremental=True)
    full = store.create({"asset:4": os.urandom(50000).hex()})
    same = store.create(store.restore(full), incremental=True)
    second, first = store.list()
    assert second["changed"] == 0 and second["size"] < first["size"] / 10
    assert store.verify(full)["sha256"] == store.verify(same)["sha256"]
    assert store.restore(store.create({}, incremental=True)) == {}


@pytest.mark.parametrize("damage", ["delete", "truncate", "swap", "flip"])
def test_broken_chain(store, tmp_path, damage):
    first = store.create({"config": 1})
    second = store.create({"config": 2}, True)
    failed = tmp_path / f"{first}.bak"
    if damage == "delete":
        failed.unlink()
    elif damage == "truncate":
        failed.write_bytes(b"")
    elif damage == "swap":
        failed.write_bytes((tmp_path / f"{second}.bak").read_bytes())
    else:
        raw = bytearray(failed.read_bytes())
        raw[-1] ^= 1
        failed.write_bytes(raw)
    assert all(r["kind"] == "damaged" and r["error"] for r in store.list())
    with pytest.raises(ValueError):
        store.verify(second)
    with pytest.raises(ValueError):
        store.restore(second)
    with pytest.raises(ValueError):
        store.create({}, True)
    restart = store.create({"config": 3})
    assert store.restore(restart) == {"config": 3}
    assert store.verify(restart)["depth"] == 1


def test_wrong_key_and_unsafe_input(store, tmp_path):
    id = store.create({"token": "private"*20})
    assert b"private" not in (tmp_path / f"{id}.bak").read_bytes()
    with pytest.raises(ValueError, match="ключ"):
        Backups(tmp_path, os.urandom(32)).restore(id)
    for invalid in ("../" + id, "", "/file", None):
        with pytest.raises(ValueError):
            store.restore(invalid)
    for invalid in ({1: "x"}, {"number": float("nan")}, {"bad": object()}):
        with pytest.raises(ValueError):
            store.create(invalid)


def test_write_failure(store, tmp_path, monkeypatch):
    id = store.create({})
    def fail(*args):
        raise OSError("disk full")
    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(ValueError, match="место"):
        store.create({"config": 90}, True)
    assert list(tmp_path.iterdir()) == [tmp_path / f"{id}.bak"]
    assert store.restore(id) == {}


def test_intermediate_checksum_checked_even_when_record_overwritten(store, monkeypatch):
    first = store.create({"config": 1})
    second = store.create({"config": 2}, True)
    read = store._read

    def inconsistent(id):
        part, size = read(id)
        if id == first:
            part["changes"]["config"] = 0
        return part, size

    monkeypatch.setattr(store, "_read", inconsistent)
    with pytest.raises(ValueError, match="Контрольная сумма"):
        store.restore(second)
