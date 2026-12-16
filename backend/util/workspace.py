"""Multi-file submissions: validating, packing and unpacking a student's files.

A workspace is a list of {"path": "dir/name.ext", "content": str or bytes}.

Storage and grading rules, shared by the editor and upload paths:
- One file is stored and graded under its own name, as before.
- Several files are stored as one zip (MULTI_FILE_NAME) in
  Submission.student_code_file, which AI feedback, export and rerun already
  read.
- Grading a .zip copies the zip plus its extracted files into
  /autograder/submission/, the way Gradescope extracts uploaded zips. So an
  autograder can `cp /autograder/submission/calculator.py ...` whether the
  student sent one file, several files or a zip.
"""
import io
import posixpath
import re
import tarfile
import time
import zipfile

from ai_feedback.source_extraction import (
    MAX_ARCHIVE_FILE_COUNT,
    MAX_SOURCE_FILE_SIZE,
    MAX_TOTAL_SOURCE_SIZE,
    ZIP_READ_CHUNK_SIZE,
    is_safe_archive_member,
)
from util.errors import BadRequestError

MULTI_FILE_NAME = "submission.zip"
MAX_FILES = MAX_ARCHIVE_FILE_COUNT
MAX_FILE_SIZE = MAX_SOURCE_FILE_SIZE
MAX_TOTAL_SIZE = MAX_TOTAL_SOURCE_SIZE
MAX_PATH_DEPTH = 8
MAX_NAME_LENGTH = 100
# Letters, digits, "_", "." and "-", not starting with "." or "-". Allows
# Python's __init__.py, which secure_filename would turn into init__.py.
_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*$")

# Files shown as text in the result view and the editor.
TEXT_EXTENSIONS = {
    ".py", ".java", ".txt", ".md", ".csv", ".json", ".ipynb", ".js", ".ts",
    ".c", ".h", ".cpp", ".cc", ".hpp", ".go", ".rs", ".xml", ".yml", ".yaml",
}


def normalize_path(path):
    """A safe relative POSIX path, or BadRequestError.

    Each part may only use letters, digits, "_", "." and "-", and may not
    start with "." or "-". That rules out absolute paths, "..", hidden files,
    spaces and shell metacharacters.
    """
    if not isinstance(path, str) or not path.strip():
        raise BadRequestError("Each file needs a path")
    cleaned = path.strip().replace("\\", "/")
    parts = [p for p in cleaned.split("/") if p not in ("", ".")]
    if not parts or cleaned.startswith("/"):
        raise BadRequestError(f"Invalid file path: {path}")
    if len(parts) > MAX_PATH_DEPTH:
        raise BadRequestError(f"File path is nested too deeply: {path}")
    for part in parts:
        if len(part) > MAX_NAME_LENGTH or not _NAME_RE.match(part):
            raise BadRequestError(
                f"Invalid file name: {part}. Use letters, digits, '_', '.' and '-' only."
            )
    normalized = "/".join(parts)
    if not is_safe_archive_member(normalized):
        raise BadRequestError(f"Invalid file path: {path}")
    return normalized


def _as_bytes(content):
    if isinstance(content, bytes):
        return content
    if isinstance(content, str):
        return content.encode("utf-8")
    raise BadRequestError("File content must be text")


def validate_files(files):
    """Validate a workspace from a request. Returns a new, normalized list.

    Raises BadRequestError for a bad path, a duplicate, a file that is also a
    folder, or a size or count over the limits.
    """
    if not isinstance(files, list) or not files:
        raise BadRequestError("files must be a non-empty list")
    if len(files) > MAX_FILES:
        raise BadRequestError(f"At most {MAX_FILES} files are allowed")

    normalized = []
    seen = set()
    total = 0
    for entry in files:
        if not isinstance(entry, dict):
            raise BadRequestError("Each file must be an object with path and content")
        path = normalize_path(entry.get("path"))
        content = entry.get("content", "")
        if content is None:
            content = ""
        size = len(_as_bytes(content))
        if size > MAX_FILE_SIZE:
            raise BadRequestError(f"{path} is larger than {MAX_FILE_SIZE // 1000} KB")
        total += size
        if total > MAX_TOTAL_SIZE:
            raise BadRequestError(f"Files are larger than {MAX_TOTAL_SIZE // 1000} KB in total")
        if path.lower() in seen:
            raise BadRequestError(f"Duplicate file: {path}")
        seen.add(path.lower())
        normalized.append({"path": path, "content": content})

    for entry in normalized:
        prefix = entry["path"].lower() + "/"
        if any(other.startswith(prefix) for other in seen):
            raise BadRequestError(f"{entry['path']} is both a file and a folder")
    return normalized


def read_uploads(uploads):
    """[{path, content}] from uploaded files, checking the limits while reading.

    The count is checked before anything is read, and no file is read past
    the size limit, so an oversized upload never ends up in memory. Paths are
    only the base name (browsers may send a folder path); validate_files still
    checks them.
    """
    if len(uploads) > MAX_FILES:
        raise BadRequestError(f"At most {MAX_FILES} files are allowed")
    files = []
    total = 0
    for upload in uploads:
        path = posixpath.basename((upload.filename or "").replace("\\", "/"))
        data = upload.stream.read(MAX_FILE_SIZE + 1)
        if len(data) > MAX_FILE_SIZE:
            raise BadRequestError(f"{path} is larger than {MAX_FILE_SIZE // 1000} KB")
        total += len(data)
        if total > MAX_TOTAL_SIZE:
            raise BadRequestError(f"Files are larger than {MAX_TOTAL_SIZE // 1000} KB in total")
        files.append({"path": path, "content": data})
    return files


def missing_required_files(files, required):
    """Required names with no file at exactly that path.

    The autograder looks for required files at the top of
    /autograder/submission, so src/calc.py does not count for calc.py.
    """
    paths = {f["path"] for f in files}
    return [name for name in (required or []) if name not in paths]


def require_files_present(files, required):
    missing = missing_required_files(files, required)
    if not missing:
        return
    nested = {}
    for f in files:
        nested.setdefault(posixpath.basename(f["path"]), f["path"])
    in_folders = [f"{name} (found {nested[name]})" for name in missing if name in nested]
    message = "Missing required file(s): " + ", ".join(missing)
    if in_folders:
        message += ". Required files must be at the top level, not in a folder: " + ", ".join(in_folders)
    raise BadRequestError(message)


def primary_file(files, required=None):
    """The file kept in the legacy single-file fields (CodeDraft.content/file_name)."""
    by_path = {f["path"]: f for f in files}
    for name in required or []:
        if name in by_path:
            return by_path[name]
    return files[0]


def pack_zip(files):
    """Zip a workspace. Returns bytes. Timestamps are fixed so equal files give equal zips."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for entry in files:
            info = zipfile.ZipInfo(entry["path"], date_time=(2000, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, _as_bytes(entry["content"]))
    return buf.getvalue()


def stored_submission(files):
    """(file_name, bytes) to store for a workspace: the file itself, or a zip of several."""
    if len(files) == 1 and "/" not in files[0]["path"]:
        return files[0]["path"], _as_bytes(files[0]["content"])
    return MULTI_FILE_NAME, pack_zip(files)


def _is_symlink(member):
    return (member.external_attr >> 16) & 0o170000 == 0o120000


def zip_members(data):
    """Safe (path, bytes) members of a zip, within the size and count limits.

    Unsafe paths (absolute, "..", __MACOSX, ...), folders and symlinks are
    skipped. Returns [] for something that is not a readable zip.
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError, ValueError):
        return []

    members = []
    total = 0
    with archive:
        infos = [m for m in archive.infolist() if not m.is_dir()]
        for info in infos[:MAX_FILES]:
            name = info.filename.replace("\\", "/")
            if not is_safe_archive_member(name) or _is_symlink(info):
                continue
            if posixpath.basename(name).startswith("._"):
                continue
            chunks = []
            size = 0
            try:
                with archive.open(info) as source:
                    while True:
                        chunk = source.read(ZIP_READ_CHUNK_SIZE)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_FILE_SIZE or total + size > MAX_TOTAL_SIZE:
                            raise _TooLarge()
                        chunks.append(chunk)
            except _TooLarge:
                continue
            except (RuntimeError, zipfile.BadZipFile, OSError, EOFError):
                continue
            total += size
            members.append((posixpath.normpath(name), b"".join(chunks)))
    return members


class _TooLarge(Exception):
    pass


def _add_tar_file(tar, name, data):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = 0o644
    info.mtime = int(time.time())
    tar.addfile(info, io.BytesIO(data))


def workspace_tar(files):
    """Tar bytes of a workspace, folders kept, for running it as-is."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for entry in files:
            _add_tar_file(tar, entry["path"], _as_bytes(entry["content"]))
    return buf.getvalue()


def submission_tar(file_name, data):
    """Tar bytes to extract into /autograder/submission/ for one stored submission."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        _add_tar_file(tar, file_name, data)
        if file_name.lower().endswith(".zip"):
            for path, member_data in zip_members(data):
                if path == file_name:
                    continue
                _add_tar_file(tar, path, member_data)
    return buf.getvalue()


def _decode(data):
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _is_text_name(path):
    return posixpath.splitext(path)[1].lower() in TEXT_EXTENSIONS


def source_files(file_name, data):
    """[{path, content}] for showing a stored submission. Binary files get content None."""
    if data is None:
        return []
    if isinstance(data, memoryview):
        data = data.tobytes()
    elif isinstance(data, str):
        data = data.encode("utf-8")
    if not isinstance(data, (bytes, bytearray)):
        return []
    data = bytes(data)
    if (file_name or "").lower().endswith(".zip"):
        members = zip_members(data)
        if members:
            return [
                {"path": path, "content": _decode(content) if _is_text_name(path) else None}
                for path, content in members
            ]
    return [{"path": file_name or "submission", "content": _decode(data)}]


def starter_workspace(assignment, default_name="solution.py"):
    """The files a student's editor starts with before their first draft."""
    starter = getattr(assignment, "starter_files", None)
    if isinstance(starter, list) and starter:
        return [{"path": f["path"], "content": f.get("content", "")} for f in starter if isinstance(f, dict) and f.get("path")]
    required = getattr(assignment, "submission_files", None) or []
    if isinstance(required, list) and required:
        return [{"path": name, "content": ""} for name in required]
    return [{"path": default_name, "content": ""}]


def format_files_for_prompt(files):
    """All files of a workspace as one text block, the same shape zip sources get."""
    sections = []
    for entry in files:
        content = entry["content"]
        if isinstance(content, bytes):
            content = _decode(content)
        if content is None:
            continue
        sections.append(f"File: {entry['path']}\n```\n{content}\n```")
    return "\n\n".join(sections)


def normalize_starter_files(value):
    """Validate the instructor's starter files. Returns a list, or None for none."""
    if value in (None, "", []):
        return None
    files = validate_files(value)
    for entry in files:
        if not isinstance(entry["content"], str):
            raise BadRequestError("Starter files must be text")
    return files
