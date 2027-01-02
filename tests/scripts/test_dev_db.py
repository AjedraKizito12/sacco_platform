"""Carrying the dev database between two systems: what must be refused or warned about."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from scripts import dev_db

TABLES = {"tenant_x.members": "3:aaa", "tenant_x.loans": "1:bbb"}


def _state(save_id: str = "s1", **extra: Any) -> dict[str, Any]:
    return {"action": "save", "save_id": save_id, "fingerprint": TABLES, **extra}


def _save(folder: Path, name: str, seq: int, history: list[str], saved_at: str = "2027-01-01") -> Path:
    dump, roles, meta = dev_db.parts(folder / f"{name}.dump")
    dump.write_bytes(name.encode())
    roles.write_text("CREATE ROLE sacco_app;\n")
    meta.write_text(json.dumps({
        "save_id": history[-1], "seq": seq, "history": history, "saved_at": saved_at, "system": "other",
        "sha256": {"dump": dev_db.sha256(dump), "roles": dev_db.sha256(roles)},
    }))
    return dump


def test_normal_switch_has_no_risks() -> None:
    assert dev_db.risks({"save_id": "s2", "history": ["s1", "s2"]}, _state(), TABLES) == []


def test_several_saves_on_the_other_system_are_still_normal() -> None:
    assert dev_db.risks({"save_id": "s4", "history": ["s1", "s2", "s3", "s4"]}, _state(), TABLES) == []


def test_empty_target_has_nothing_to_lose() -> None:
    assert dev_db.risks({"save_id": "s1", "history": ["s1"]}, {}, {}) == []


def test_unsaved_changes_are_named() -> None:
    now = {**TABLES, "tenant_x.members": "4:ccc", "tenant_x.loans": "1:ddd"}
    (found,) = dev_db.risks({"save_id": "s2", "history": ["s1", "s2"]}, _state(), now)
    assert "tenant_x.members (3 -> 4 rows)" in found
    assert "tenant_x.loans (edited)" in found


@pytest.mark.parametrize(("info", "state", "words"), [
    ({"save_id": "s1", "history": ["s1"]}, _state(), "same save"),
    ({"save_id": "b2", "history": ["s0", "b2"]}, _state(), "both sides"),
    ({}, _state(), "no record of when"),
    ({"save_id": "s2", "history": ["s1", "s2"]}, {}, "no record of a save or load"),
])
def test_doubtful_loads_are_flagged(info: dict[str, Any], state: dict[str, Any], words: str) -> None:
    assert any(words in risk for risk in dev_db.risks(info, state, TABLES))


def test_newest_save_goes_by_the_chain_not_the_clock(tmp_path: Path) -> None:
    _save(tmp_path, "a", 1, ["s1"], saved_at="2027-01-09")
    later = _save(tmp_path, "b", 2, ["s1", "s2"], saved_at="2027-01-01")
    _save(tmp_path, "before-load-c", 9, ["zz"])
    _save(tmp_path, "d", 10, ["yy"]).unlink()  # its dump never arrived
    assert dev_db.newest_save(tmp_path) == later


def test_save_notices_work_it_never_loaded(tmp_path: Path) -> None:
    _save(tmp_path, "b", 2, ["s1", "s2"])
    skipped = dev_db.skipped_save(tmp_path, {"history": ["s1"]})
    assert skipped is not None and skipped["save_id"] == "s2"
    assert dev_db.skipped_save(tmp_path, {"history": ["s1", "s2"]}) is None


def test_damaged_copy_is_refused(tmp_path: Path) -> None:
    dump = _save(tmp_path, "a", 1, ["s1"])
    dump.write_bytes(b"half")
    with pytest.raises(dev_db.Stop, match="checksum"):
        dev_db.read_save(dump)


def test_migrations_the_code_does_not_have_are_refused() -> None:
    assert dev_db.unknown_migrations({"platform": "001", "tenant_x": "001"}) == []
    assert dev_db.unknown_migrations({"platform": "001", "tenant_x": "999"}) == ["tenant_x is at 999"]


def test_copies_never_go_inside_a_git_folder(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    with pytest.raises(dev_db.Stop, match="inside a Git folder"):
        dev_db.outside_repo(tmp_path / "copies")


def test_missing_exchange_folder_is_not_created(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = tmp_path / "windows-not-mounted"
    monkeypatch.setenv("SACCO_EXCHANGE_DIR", str(missing))
    with pytest.raises(dev_db.Stop, match="not there"):
        dev_db.exchange_dir()
    assert not missing.exists()
