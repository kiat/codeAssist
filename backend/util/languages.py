"""Programming languages an assignment can use, and how the editor runs each one."""
import posixpath
import re
import shlex

from util.errors import BadRequestError

DEFAULT_LANGUAGE = "python"
LANGUAGE_LABELS = {"python": "Python", "java": "Java"}

# Images for the editor's Run button when the assignment has no autograder.
DEFAULT_RUN_IMAGES = {
    "python": "python:3.11-slim",
    "java": "eclipse-temurin:17-jdk",
}

# JVM startup and javac add a few seconds before student code runs.
EXTRA_RUN_SECONDS = {"java": 5}

_PACKAGE_RE = re.compile(r"^\s*package\s+([A-Za-z_][\w.]*)\s*;", re.M)
# A main method in any legal spelling: modifiers in any order after
# "static", and String[] args, String... args or String args[].
_MAIN_RE = re.compile(
    r"\bstatic\b[\w\s]*?\bvoid\s+main\s*\(\s*(?:final\s+)?String\s*(?:\[\s*\]|\.\.\.)?\s*\w+\s*(?:\[\s*\])?\s*\)"
)
_COMMENT_RE = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)


def normalize_language(value):
    """The language an assignment uses: "python" (default) or "java"."""
    if value in (None, ""):
        return DEFAULT_LANGUAGE
    if not isinstance(value, str) or value.strip().lower() not in LANGUAGE_LABELS:
        raise BadRequestError("language must be one of: " + ", ".join(LANGUAGE_LABELS))
    return value.strip().lower()


def assignment_language(assignment):
    value = getattr(assignment, "language", None)
    return value if value in LANGUAGE_LABELS else DEFAULT_LANGUAGE


def language_for_file(path):
    """The language a file is run as, from its extension, or None if it cannot be run."""
    ext = posixpath.splitext(path or "")[1].lower()
    return {".py": "python", ".java": "java"}.get(ext)


def java_main_class(path, source):
    """Fully qualified class name to run for a .java file, or None without a main method."""
    code = _COMMENT_RE.sub("", source or "")
    if not _MAIN_RE.search(code):
        return None
    class_name = posixpath.splitext(posixpath.basename(path))[0]
    package = _PACKAGE_RE.search(code)
    return f"{package.group(1)}.{class_name}" if package else class_name


def run_command(path, source):
    """argv that runs `path` from /tmp/run, or None when it cannot be run directly.

    Python runs the file. Java compiles every .java file in the workspace
    into /tmp/out (so classes can use each other) and runs the file's class,
    which needs a main method.
    """
    language = language_for_file(path)
    if language == "python":
        return ["python", path]
    if language == "java":
        main_class = java_main_class(path, source)
        if not main_class:
            return None
        script = (
            "mkdir -p /tmp/out && "
            "find . -name '*.java' > /tmp/sources.txt && "
            "javac -encoding UTF-8 -d /tmp/out @/tmp/sources.txt && "
            f"java -cp /tmp/out {shlex.quote(main_class)}"
        )
        return ["sh", "-c", script]
    return None


def not_runnable_message(path, source, has_autograder):
    """Why Run shows no program output for `path`."""
    tail = " Showing autograder test results." if has_autograder else ""
    if language_for_file(path) == "java":
        name = posixpath.basename(path)
        return f"({name} has no main method, so it cannot run on its own.{tail})"
    return f"(Only .py and .java files can be run.{tail})"
