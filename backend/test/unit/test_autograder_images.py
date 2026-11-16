from util.autograder_images import BASE_IMAGE, autograder_dockerfile


def _instructions(dockerfile):
    """One string per Dockerfile instruction, line continuations joined."""
    joined = dockerfile.replace("\\\n", " ")
    return [" ".join(line.split()) for line in joined.splitlines() if line.strip()]


def test_uses_ubuntu_22_04():
    # 22.04 matches Gradescope; 24.04's pip refuses system installs (PEP 668).
    assert BASE_IMAGE == "ubuntu:22.04"
    assert _instructions(autograder_dockerfile("a.zip"))[0] == "FROM ubuntu:22.04"


def test_python_is_python3_installed():
    base_run = next(i for i in _instructions(autograder_dockerfile("a.zip")) if "python-is-python3" in i)
    assert "python3-pip" in base_run
    assert "unzip" in base_run


def test_setup_sh_sees_apt_lists_and_lists_are_cleaned():
    setup_run = next(i for i in _instructions(autograder_dockerfile("a.zip")) if "setup.sh" in i)
    # Gradescope zips run apt-get install without apt-get update first.
    assert setup_run.index("apt-get update") < setup_run.index("/autograder/source/setup.sh")
    assert setup_run.endswith("rm -rf /var/lib/apt/lists/*")


def test_copies_the_named_zip():
    instructions = _instructions(autograder_dockerfile("my_autograder.zip"))
    assert "COPY my_autograder.zip /autograder/" in instructions
    assert any("unzip /autograder/my_autograder.zip -d /autograder/source" in i for i in instructions)
