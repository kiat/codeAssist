from pathlib import Path, PurePosixPath
import json
import zipfile


SUPPORTED_SOURCE_EXTENSIONS = {
    ".py",
    ".java",
    ".js",
    ".ts",
    ".cpp",
    ".cc",
    ".c",
    ".h",
    ".hpp",
    ".go",
    ".rs",
}

# Plain-text files students submit with their code (notes, READMEs). They go
# to the AI when they fit the limits; one that doesn't is skipped instead of
# failing the feedback. Data files (.csv, .json) are left out on purpose: they
# can be large and say little about the code.
SUPPORTED_TEXT_EXTENSIONS = {".txt", ".md"}

IGNORED_PATH_PARTS = {
    "__macosx",
    ".git",
    "node_modules",
    "venv",
    ".venv",
    "__pycache__",
}

MAX_SOURCE_FILE_SIZE = 200_000
MAX_TOTAL_SOURCE_SIZE = 1_000_000
MAX_ARCHIVE_FILE_COUNT = 100
ZIP_READ_CHUNK_SIZE = 64 * 1024
# Notebooks carry outputs (often base64 images), so the file may be large.
# Only the cells' source is kept, and that must fit the normal limits.
NOTEBOOK_EXTENSION = ".ipynb"
MAX_NOTEBOOK_FILE_SIZE = 5_000_000


class SourceExtractionError(Exception):
    """Raised when submitted source cannot be safely read for AI feedback."""


def is_safe_archive_member(name):
    normalized = (name or "").replace("\\", "/")
    path = PurePosixPath(normalized)

    if not path.parts or path.is_absolute():
        return False

    if ".." in path.parts:
        return False

    if any(":" in part for part in path.parts):
        return False

    if any(part.lower() in IGNORED_PATH_PARTS for part in path.parts):
        return False

    return True


def read_text_source_file(file_path):
    path = Path(file_path)

    if path.stat().st_size > MAX_SOURCE_FILE_SIZE:
        raise SourceExtractionError(
            "AI feedback could not be generated because the submitted source file is too large."
        )

    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise SourceExtractionError(
            "AI feedback could not be generated because the submitted source file could not be read."
        ) from exc


def _format_zip_source(member_name, content):
    return f"File: {member_name}\n```\n{content}\n```"


def _read_zip_member_with_limits(archive, member, total_size):
    chunks = []
    member_size = 0

    try:
        with archive.open(member) as source:
            while True:
                chunk = source.read(ZIP_READ_CHUNK_SIZE)
                if not chunk:
                    break

                member_size += len(chunk)

                if member_size > MAX_SOURCE_FILE_SIZE:
                    raise SourceExtractionError(
                        "AI feedback could not be generated because a source file in the ZIP archive is too large."
                    )

                if total_size + member_size > MAX_TOTAL_SOURCE_SIZE:
                    raise SourceExtractionError(
                        "AI feedback could not be generated because the source files in the ZIP archive are too large."
                    )

                chunks.append(chunk)
    except RuntimeError as exc:
        raise SourceExtractionError(
            "AI feedback could not be generated because a source file in the ZIP archive could not be read."
        ) from exc

    return b"".join(chunks), total_size + member_size


def notebook_to_text(raw, name="notebook.ipynb"):
    """The code and markdown cells of a Jupyter notebook as text, without outputs.

    Raises SourceExtractionError for something that is not a notebook.
    """
    try:
        notebook = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
    except (UnicodeDecodeError, ValueError) as exc:
        raise SourceExtractionError(
            f"AI feedback could not be generated because {name} is not a valid Jupyter notebook."
        ) from exc
    cells = notebook.get("cells") if isinstance(notebook, dict) else None
    if not isinstance(cells, list):
        raise SourceExtractionError(
            f"AI feedback could not be generated because {name} is not a valid Jupyter notebook."
        )

    language = "python"
    metadata = notebook.get("metadata")
    if isinstance(metadata, dict) and isinstance(metadata.get("language_info"), dict):
        language = str(metadata["language_info"].get("name") or "python")

    sections = []
    for number, cell in enumerate(cells, start=1):
        if not isinstance(cell, dict) or cell.get("cell_type") not in ("code", "markdown"):
            continue
        source = cell.get("source", "")
        if isinstance(source, list):
            source = "".join(part for part in source if isinstance(part, str))
        if not isinstance(source, str) or not source.strip():
            continue
        if cell["cell_type"] == "code":
            sections.append(f"Cell {number} (code):\n```{language}\n{source}\n```")
        else:
            sections.append(f"Cell {number} (markdown):\n{source}")

    text = "\n\n".join(sections)
    if not text:
        raise SourceExtractionError(
            f"AI feedback could not be generated because {name} has no code or markdown cells."
        )
    if len(text.encode("utf-8")) > MAX_TOTAL_SOURCE_SIZE:
        raise SourceExtractionError(
            f"AI feedback could not be generated because the cells in {name} are too large."
        )
    return text


def _read_capped(source, cap, too_large_message):
    chunks = []
    size = 0
    while True:
        chunk = source.read(ZIP_READ_CHUNK_SIZE)
        if not chunk:
            break
        size += len(chunk)
        if size > cap:
            raise SourceExtractionError(too_large_message)
        chunks.append(chunk)
    return b"".join(chunks)


def read_notebook_source_file(file_path):
    path = Path(file_path)
    if path.stat().st_size > MAX_NOTEBOOK_FILE_SIZE:
        raise SourceExtractionError(
            "AI feedback could not be generated because the submitted notebook is too large."
        )
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SourceExtractionError(
            "AI feedback could not be generated because the submitted notebook could not be read."
        ) from exc
    return notebook_to_text(raw, path.name)


def extract_source_from_zip(file_path):
    sections = []
    has_code = False  # notes alone are not enough for feedback
    total_size = 0

    try:
        with zipfile.ZipFile(file_path) as archive:
            members = [member for member in archive.infolist() if not member.is_dir()]

            if len(members) > MAX_ARCHIVE_FILE_COUNT:
                raise SourceExtractionError(
                    "AI feedback could not be generated because the ZIP file contains too many files."
                )

            # Notes last, so they can only use space the code didn't need.
            members.sort(key=lambda m: Path(m.filename).suffix.lower() in SUPPORTED_TEXT_EXTENSIONS)
            for member in members:
                if not is_safe_archive_member(member.filename):
                    continue

                extension = Path(member.filename).suffix.lower()
                if extension == NOTEBOOK_EXTENSION:
                    try:
                        with archive.open(member) as source:
                            raw_notebook = _read_capped(
                                source,
                                MAX_NOTEBOOK_FILE_SIZE,
                                "AI feedback could not be generated because a notebook in the ZIP archive is too large.",
                            )
                    except RuntimeError as exc:
                        raise SourceExtractionError(
                            "AI feedback could not be generated because a notebook in the ZIP archive could not be read."
                        ) from exc
                    content = notebook_to_text(raw_notebook, member.filename)
                    total_size += len(content.encode("utf-8"))
                    if total_size > MAX_TOTAL_SOURCE_SIZE:
                        raise SourceExtractionError(
                            "AI feedback could not be generated because the source files in the ZIP archive are too large."
                        )
                    sections.append(f"File: {member.filename}\n{content}")
                    has_code = True
                    continue
                if extension in SUPPORTED_TEXT_EXTENSIONS:
                    if (
                        member.file_size > MAX_SOURCE_FILE_SIZE
                        or total_size + member.file_size > MAX_TOTAL_SOURCE_SIZE
                    ):
                        continue
                elif extension not in SUPPORTED_SOURCE_EXTENSIONS:
                    continue

                raw_content, total_size = _read_zip_member_with_limits(
                    archive,
                    member,
                    total_size,
                )
                try:
                    content = raw_content.decode("utf-8")
                except UnicodeDecodeError:
                    content = raw_content.decode("utf-8", errors="replace")

                sections.append(_format_zip_source(member.filename, content))
                has_code = has_code or extension not in SUPPORTED_TEXT_EXTENSIONS
    except zipfile.BadZipFile as exc:
        raise SourceExtractionError(
            "AI feedback could not be generated because the uploaded ZIP file could not be read."
        ) from exc
    except OSError as exc:
        raise SourceExtractionError(
            "AI feedback could not be generated because the uploaded ZIP file could not be opened."
        ) from exc

    if not has_code:
        raise SourceExtractionError(
            "AI feedback could not be generated because no supported source files were found in the uploaded ZIP file."
        )

    return "\n\n".join(sections)


def extract_submission_source(file_path):
    extension = Path(file_path).suffix.lower()

    if extension == ".zip":
        return extract_source_from_zip(file_path)

    if extension == NOTEBOOK_EXTENSION:
        return read_notebook_source_file(file_path)

    if extension in SUPPORTED_SOURCE_EXTENSIONS:
        return read_text_source_file(file_path)

    raise SourceExtractionError(
        "AI feedback could not be generated because the submitted file type is not supported."
    )
