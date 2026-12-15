import io
import tarfile
import zipfile
from types import SimpleNamespace

import pytest

from util.errors import BadRequestError
from util.workspace import (
    MAX_FILE_SIZE,
    MAX_FILES,
    MAX_TOTAL_SIZE,
    MULTI_FILE_NAME,
    format_files_for_prompt,
    missing_required_files,
    normalize_path,
    normalize_starter_files,
    pack_zip,
    primary_file,
    read_uploads,
    require_files_present,
    source_files,
    starter_workspace,
    stored_submission,
    submission_tar,
    validate_files,
    workspace_tar,
    zip_members,
)


@pytest.mark.parametrize("path,expected", [
    ("main.py", "main.py"),
    ("src/Main.java", "src/Main.java"),
    ("src\\helpers\\util.py", "src/helpers/util.py"),
    ("./a.py", "a.py"),
    ("helpers/__init__.py", "helpers/__init__.py"),
    ("data-set_v2.csv", "data-set_v2.csv"),
])
def test_normalize_path_accepts_relative_paths(path, expected):
    assert normalize_path(path) == expected


@pytest.mark.parametrize("path", [
    "", "   ", None, 5,
    "/etc/passwd",
    "../secret.py",
    "src/../../x.py",
    "C:/x.py",
    "my file.py",
    ".env",
    "a;rm -rf.py",
    "-rf.py",
    "x" * 101 + ".py",
    "__MACOSX/a.py",
    "/".join(["d"] * 9) + "/a.py",
])
def test_normalize_path_rejects_unsafe_paths(path):
    with pytest.raises(BadRequestError):
        normalize_path(path)


def test_validate_files_normalizes_and_keeps_content():
    files = validate_files([{"path": "a.py", "content": "x"}, {"path": "pkg\\b.py"}])
    assert files == [{"path": "a.py", "content": "x"}, {"path": "pkg/b.py", "content": ""}]


@pytest.mark.parametrize("files,message", [
    ([], "non-empty"),
    ("a.py", "non-empty"),
    (["a.py"], "object"),
    ([{"path": "a.py"}, {"path": "A.py"}], "Duplicate"),
    ([{"path": "pkg"}, {"path": "pkg/a.py"}], "both a file and a folder"),
    ([{"path": "a.py", "content": 5}], "text"),
    ([{"path": "a.py", "content": "x" * (MAX_FILE_SIZE + 1)}], "larger"),
    ([{"path": f"f{i}.py"} for i in range(MAX_FILES + 1)], "At most"),
])
def test_validate_files_rejects_bad_workspaces(files, message):
    with pytest.raises(BadRequestError, match=message):
        validate_files(files)


def test_validate_files_enforces_total_size():
    big = "x" * (MAX_FILE_SIZE - 10)
    files = [{"path": f"f{i}.py", "content": big} for i in range(6)]
    with pytest.raises(BadRequestError, match="in total"):
        validate_files(files)


def test_missing_required_files_requires_top_level_paths():
    files = [{"path": "src/Fraction.java", "content": ""}, {"path": "Main.java", "content": ""}]
    assert missing_required_files(files, ["Fraction.java", "Main.java", "Other.java"]) == ["Fraction.java", "Other.java"]
    assert missing_required_files(files, ["src/Fraction.java"]) == []


def test_require_files_present_says_when_a_required_file_is_in_a_folder():
    files = [{"path": "src/calculator.py", "content": ""}]
    with pytest.raises(BadRequestError) as exc:
        require_files_present(files, ["calculator.py"])
    assert "calculator.py (found src/calculator.py)" in str(exc.value)
    assert "top level" in str(exc.value)


class _Upload:
    """A werkzeug FileStorage stand-in that records how much was read."""

    def __init__(self, filename, data):
        self.filename = filename
        self.stream = io.BytesIO(data)

    @property
    def bytes_read(self):
        return self.stream.tell()


def test_read_uploads_keeps_base_names():
    uploads = [_Upload("folder/a.py", b"a"), _Upload("dir\\b.py", b"b")]
    assert read_uploads(uploads) == [{"path": "a.py", "content": b"a"}, {"path": "b.py", "content": b"b"}]


def test_read_uploads_checks_count_before_reading():
    uploads = [_Upload(f"f{i}.py", b"x") for i in range(MAX_FILES + 1)]
    with pytest.raises(BadRequestError):
        read_uploads(uploads)
    assert all(u.bytes_read == 0 for u in uploads)


def test_read_uploads_stops_at_the_file_size_limit():
    big = _Upload("big.py", b"x" * (MAX_FILE_SIZE * 3))
    with pytest.raises(BadRequestError, match="big.py"):
        read_uploads([big])
    assert big.bytes_read == MAX_FILE_SIZE + 1


def test_read_uploads_stops_at_the_total_size_limit():
    count = MAX_TOTAL_SIZE // MAX_FILE_SIZE + 2
    uploads = [_Upload(f"f{i}.py", b"x" * MAX_FILE_SIZE) for i in range(count)]
    with pytest.raises(BadRequestError, match="in total"):
        read_uploads(uploads)
    assert uploads[-1].bytes_read == 0


def test_primary_file_prefers_required_name():
    files = [{"path": "helper.py", "content": ""}, {"path": "calculator.py", "content": ""}]
    assert primary_file(files, ["calculator.py"])["path"] == "calculator.py"
    assert primary_file(files)["path"] == "helper.py"


def test_stored_submission_single_file_keeps_its_name():
    assert stored_submission([{"path": "calculator.py", "content": "x = 1"}]) == ("calculator.py", b"x = 1")


def test_stored_submission_several_files_is_a_zip():
    name, data = stored_submission([
        {"path": "main.py", "content": "import helper"},
        {"path": "lib/helper.py", "content": "X = 1"},
    ])
    assert name == MULTI_FILE_NAME
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert zf.read("main.py") == b"import helper"
        assert zf.read("lib/helper.py") == b"X = 1"


def test_stored_submission_single_nested_file_is_a_zip():
    name, _ = stored_submission([{"path": "src/Main.java", "content": ""}])
    assert name == MULTI_FILE_NAME


def test_pack_zip_is_deterministic():
    files = [{"path": "a.py", "content": "1"}]
    assert pack_zip(files) == pack_zip(files)


def _zip(entries, symlink=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (0o120777) << 16
            zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


def test_zip_members_skips_unsafe_entries():
    data = _zip(
        {
            "ok.py": "1",
            "src/Main.java": "2",
            "../evil.py": "3",
            "/abs.py": "4",
            "__MACOSX/._ok.py": "5",
            "._hidden.py": "6",
        },
        symlink="link.py",
    )
    assert dict(zip_members(data)) == {"ok.py": b"1", "src/Main.java": b"2"}


def test_zip_members_of_non_zip_is_empty():
    assert zip_members(b"not a zip") == []


def test_zip_members_skips_oversized_member():
    data = _zip({"big.txt": "x" * (MAX_FILE_SIZE + 1), "ok.py": "1"})
    assert dict(zip_members(data)) == {"ok.py": b"1"}


def _tar_names(tar_bytes):
    with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as tar:
        return {m.name: tar.extractfile(m).read() for m in tar.getmembers()}


def test_submission_tar_single_file():
    assert _tar_names(submission_tar("calculator.py", b"x")) == {"calculator.py": b"x"}


def test_submission_tar_zip_includes_zip_and_extracted_files():
    data = _zip({"calculator.py": "x", "lib/helper.py": "y", "../evil.py": "z"})
    names = _tar_names(submission_tar("submission.zip", data))
    assert names == {"submission.zip": data, "calculator.py": b"x", "lib/helper.py": b"y"}


def test_submission_tar_bad_zip_is_sent_as_is():
    assert _tar_names(submission_tar("broken.zip", b"nope")) == {"broken.zip": b"nope"}


def test_workspace_tar_keeps_folders():
    names = _tar_names(workspace_tar([{"path": "main.py", "content": "a"}, {"path": "pkg/b.py", "content": "b"}]))
    assert names == {"main.py": b"a", "pkg/b.py": b"b"}


def test_source_files_for_zip_and_plain_file():
    data = _zip({"a.py": "print(1)", "data.bin": "\x00\x01"})
    assert source_files("submission.zip", data) == [
        {"path": "a.py", "content": "print(1)"},
        {"path": "data.bin", "content": None},
    ]
    assert source_files("a.py", memoryview(b"x")) == [{"path": "a.py", "content": "x"}]
    assert source_files("a.py", None) == []
    assert source_files("bin.py", b"\xff\xfe") == [{"path": "bin.py", "content": None}]


def test_source_files_unreadable_zip_falls_back_to_single_entry():
    assert source_files("x.zip", b"nope") == [{"path": "x.zip", "content": "nope"}]


def test_starter_workspace_order_of_precedence():
    with_starter = SimpleNamespace(starter_files=[{"path": "main.py", "content": "# go"}], submission_files=["x.py"])
    assert starter_workspace(with_starter) == [{"path": "main.py", "content": "# go"}]

    with_required = SimpleNamespace(starter_files=None, submission_files=["Fraction.java", "FractionCalculator.java"])
    assert starter_workspace(with_required) == [
        {"path": "Fraction.java", "content": ""},
        {"path": "FractionCalculator.java", "content": ""},
    ]

    bare = SimpleNamespace(starter_files=None, submission_files=None)
    assert starter_workspace(bare) == [{"path": "solution.py", "content": ""}]


def test_normalize_starter_files():
    assert normalize_starter_files(None) is None
    assert normalize_starter_files([]) is None
    assert normalize_starter_files([{"path": "a.py", "content": "x"}]) == [{"path": "a.py", "content": "x"}]
    with pytest.raises(BadRequestError):
        normalize_starter_files([{"path": "../a.py", "content": "x"}])


def test_format_files_for_prompt_matches_zip_format():
    text = format_files_for_prompt([{"path": "a.py", "content": "1"}, {"path": "b.bin", "content": b"\xff"}])
    assert text == "File: a.py\n```\n1\n```"
