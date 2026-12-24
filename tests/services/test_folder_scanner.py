import os
from pathlib import Path

import pytest

from dlsite_organizer.domain.organizer import ScanCandidateStatus, ScanSkipReason
from dlsite_organizer.services.folder_scanner import (
    FolderScanFailure,
    FolderScanFailureKind,
    FolderScanner,
)
from tests.services.directory_links import make_directory_link


def test_scanner_returns_empty_result_for_empty_root(tmp_path: Path) -> None:
    result = FolderScanner().scan(tmp_path)

    assert result.root_path == tmp_path.resolve()
    assert result.candidates == ()
    assert result.skipped == ()


def test_scanner_finds_valid_lowercase_and_embedded_codes(tmp_path: Path) -> None:
    (tmp_path / "[RJ01609020] old title").mkdir()
    (tmp_path / "Circle RJ01636949").mkdir()

    result = FolderScanner().scan(tmp_path)

    assert [candidate.work_code for candidate in result.candidates] == [
        "RJ01609020",
        "RJ01636949",
    ]
    assert all(candidate.status is ScanCandidateStatus.VALID for candidate in result.candidates)


def test_scanner_skips_no_code_directories_and_counts_them(tmp_path: Path) -> None:
    (tmp_path / "Misc").mkdir()

    result = FolderScanner().scan(tmp_path)

    assert result.candidates == ()
    assert result.skipped_count == 1
    assert result.skipped[0].reason is ScanSkipReason.NO_WORK_CODE


def test_scanner_deduplicates_repeated_code_and_reports_ambiguity(tmp_path: Path) -> None:
    (tmp_path / "RJ01609020 [RJ01609020]").mkdir()
    (tmp_path / "RJ01609020 + RJ01636949").mkdir()

    result = FolderScanner().scan(tmp_path)

    valid = next(
        candidate
        for candidate in result.candidates
        if candidate.status is ScanCandidateStatus.VALID
    )
    ambiguous = next(
        candidate
        for candidate in result.candidates
        if candidate.status is ScanCandidateStatus.AMBIGUOUS_WORK_CODE
    )
    assert valid.work_codes == ("RJ01609020",)
    assert ambiguous.work_code is None
    assert ambiguous.work_codes == ("RJ01609020", "RJ01636949")
    assert "多个不同作品编号" in (ambiguous.error or "")


@pytest.mark.parametrize("prefix", ["RJ", "BJ", "VJ"])
def test_scanner_accepts_one_folder_for_each_supported_prefix(
    tmp_path: Path,
    prefix: str,
) -> None:
    folder = tmp_path / f"fixture {prefix}00000001"
    folder.mkdir()

    result = FolderScanner().scan(tmp_path)

    assert result.candidates[0].work_code == f"{prefix}00000001"
    assert result.candidates[0].work_codes == (f"{prefix}00000001",)


def test_scanner_ignores_files_and_hidden_directories(tmp_path: Path) -> None:
    (tmp_path / "RJ01609020").mkdir()
    (tmp_path / "RJ01636949.txt").write_text("not a folder", encoding="utf-8")
    (tmp_path / ".hidden RJ01637033").mkdir()

    result = FolderScanner().scan(tmp_path)

    assert len(result.candidates) == 1
    assert {item.reason for item in result.skipped} == {
        ScanSkipReason.NOT_DIRECTORY,
        ScanSkipReason.HIDDEN,
    }


def test_scanner_does_not_follow_directory_symlink(tmp_path: Path) -> None:
    target = tmp_path / "target RJ01609020"
    target.mkdir()
    link = tmp_path / "link RJ01636949"
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory symlinks are unavailable in this environment")

    result = FolderScanner().scan(tmp_path)

    assert [candidate.work_code for candidate in result.candidates] == ["RJ01609020"]
    assert any(item.reason is ScanSkipReason.SYMLINK for item in result.skipped)


def test_scanner_preserves_unicode_directory_names(tmp_path: Path) -> None:
    folder = tmp_path / "雨音の夜 RJ01609020"
    folder.mkdir()

    result = FolderScanner().scan(tmp_path)

    assert result.candidates[0].source_path == folder


@pytest.mark.parametrize("root", ["missing", "a-file"])
def test_scanner_rejects_invalid_or_non_directory_root(tmp_path: Path, root: str) -> None:
    root_path = tmp_path / root
    if root == "a-file":
        root_path.write_text("file", encoding="utf-8")

    with pytest.raises(FolderScanFailure) as caught:
        FolderScanner().scan(root_path)

    assert caught.value.kind is FolderScanFailureKind.INVALID_ROOT


def test_scanner_maps_root_read_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def deny_access(_path: Path):
        raise PermissionError("permission denied")

    monkeypatch.setattr(os, "scandir", deny_access)

    with pytest.raises(FolderScanFailure) as caught:
        FolderScanner().scan(tmp_path)

    assert caught.value.kind is FolderScanFailureKind.ACCESS


def test_scanner_stops_at_cooperative_cancellation_boundary(tmp_path: Path) -> None:
    first = tmp_path / "one RJ01609020"
    second = tmp_path / "two RJ01636949"
    first.mkdir()
    second.mkdir()
    checks = 0

    def cancel_after_first_child() -> bool:
        nonlocal checks
        checks += 1
        return checks > 1

    result = FolderScanner().scan(tmp_path, cancel_check=cancel_after_first_child)

    assert result.cancelled
    assert [candidate.work_code for candidate in result.candidates] == ["RJ01609020"]


def test_scanner_skips_real_and_dangling_directory_links_on_both_paths(tmp_path: Path) -> None:
    root = tmp_path / "works"
    root.mkdir()
    target = tmp_path / "other"
    target.mkdir()
    link = root / "RJ01001234"
    make_directory_link(link, target)
    scanner = FolderScanner()
    for present in (True, False):
        if not present:
            target.rmdir()
        for result in (scanner.scan(root), scanner.scan_paths(root, [link])):
            assert not result.candidates
            assert [(skip.source_path, skip.reason) for skip in result.skipped] == [
                (link, ScanSkipReason.SYMLINK)
            ]


def test_explicit_scan_rejects_alias_via_linked_parent(tmp_path: Path) -> None:
    root = tmp_path / "works"
    root.mkdir()
    (root / "RJ01001234").mkdir()
    alias = tmp_path / "alias"
    make_directory_link(alias, root)
    with pytest.raises(FolderScanFailure) as caught:
        FolderScanner().scan_paths(root, (alias / "RJ01001234",))
    assert caught.value.kind is FolderScanFailureKind.INVALID_ROOT


def test_removed_explicit_folder_is_reported_as_unreadable(tmp_path: Path) -> None:
    missing = tmp_path / "RJ01001234"
    result = FolderScanner().scan_paths(tmp_path, [missing])
    assert [(skip.source_path, skip.reason) for skip in result.skipped] == [
        (missing, ScanSkipReason.READ_ERROR)
    ]


@pytest.mark.skipif(os.name != "nt", reason="Windows file attributes")
def test_scanner_skips_hidden_and_system_folders_in_both_modes(tmp_path: Path) -> None:
    import stat
    from ctypes import windll

    hidden = tmp_path / "RJ01001000"
    system = tmp_path / "RJ01001001"
    hidden.mkdir()
    system.mkdir()
    set_attributes = windll.kernel32.SetFileAttributesW
    try:
        assert set_attributes(str(hidden), stat.FILE_ATTRIBUTE_HIDDEN)
        assert set_attributes(str(system), stat.FILE_ATTRIBUTE_SYSTEM)
        scanner = FolderScanner()
        for result in (scanner.scan(tmp_path), scanner.scan_paths(tmp_path, [hidden, system])):
            assert not result.candidates
            assert [(skip.source_path, skip.reason) for skip in result.skipped] == [
                (hidden, ScanSkipReason.HIDDEN),
                (system, ScanSkipReason.HIDDEN),
            ]
    finally:
        set_attributes(str(hidden), stat.FILE_ATTRIBUTE_NORMAL)
        set_attributes(str(system), stat.FILE_ATTRIBUTE_NORMAL)
