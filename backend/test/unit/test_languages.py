from types import SimpleNamespace

import pytest

from util.errors import BadRequestError
from util.languages import (
    assignment_language,
    java_main_class,
    language_for_file,
    normalize_language,
    not_runnable_message,
    run_command,
)


def test_normalize_language():
    assert normalize_language(None) == "python"
    assert normalize_language("") == "python"
    assert normalize_language(" Java ") == "java"
    for bad in ("c++", 3, ["java"]):
        with pytest.raises(BadRequestError):
            normalize_language(bad)


def test_assignment_language_defaults_to_python():
    assert assignment_language(SimpleNamespace(language="java")) == "java"
    assert assignment_language(SimpleNamespace(language=None)) == "python"
    assert assignment_language(SimpleNamespace()) == "python"


def test_language_for_file():
    assert language_for_file("a/b.py") == "python"
    assert language_for_file("Main.JAVA") == "java"
    assert language_for_file("notes.txt") is None


@pytest.mark.parametrize("source,expected", [
    ("public class Main { public static void main(String[] args) {} }", "Main"),
    ("class Main { static public void main(String... a) {} }", "Main"),
    ("package edu.ut.lab;\npublic class Main {\n  public static void main(final String args[]) {}\n}", "edu.ut.lab.Main"),
    ("public class Main { public static void mainly(String[] args) {} }", None),
    ("public class Main { public void main(String[] args) {} }", None),
    ("package edu.ut.lab;\npublic class Main {\n  public static void main(final String[] args) {}\n}", "edu.ut.lab.Main"),
    ("public class Main { /* public static void main(String[] args) */ }", None),
    ("public class Main { // static void main(String[] a)\n}", None),
    ("public class Fraction { int x; }", None),
])
def test_java_main_class(source, expected):
    assert java_main_class("src/Main.java", source) == expected


def test_java_main_with_varargs():
    assert java_main_class("Main.java", "class Main { public static void main(String... args) {} }") == "Main"


def test_run_command_python():
    assert run_command("pkg/run.py", "") == ["python", "pkg/run.py"]


def test_run_command_java_compiles_everything_and_runs_the_class():
    argv = run_command("Main.java", "public class Main { public static void main(String[] a) {} }")
    assert argv[:2] == ["sh", "-c"]
    script = argv[2]
    assert "find . -name '*.java'" in script
    assert "javac -encoding UTF-8 -d /tmp/out @/tmp/sources.txt" in script
    assert script.endswith("java -cp /tmp/out Main")


def test_run_command_cannot_run_class_without_main_or_other_files():
    assert run_command("Fraction.java", "public class Fraction {}") is None
    assert run_command("notes.txt", "hi") is None


def test_not_runnable_messages():
    assert "no main method" in not_runnable_message("src/Fraction.java", "", True)
    assert "autograder test results" in not_runnable_message("src/Fraction.java", "", True)
    assert "Only .py and .java" in not_runnable_message("notes.txt", "", False)
