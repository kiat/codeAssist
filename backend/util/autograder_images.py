"""The Dockerfile every autograder image is built from.

Ubuntu 22.04 matches Gradescope's base image, so Gradescope autograder zips
(for example the Java ones, whose setup.sh installs openjdk) work unchanged.
ubuntu:24.04 is not used because its pip refuses system-wide installs
(PEP 668), which breaks the `pip3 install -r requirements.txt` most Python
autograders' setup.sh runs.
"""

BASE_IMAGE = "ubuntu:22.04"


def autograder_dockerfile(zip_name):
    """Dockerfile that unpacks `zip_name` into /autograder/source and runs its setup.sh.

    `zip_name` must be a plain file name in the build directory.
    """
    return f"""FROM {BASE_IMAGE}
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-pip python3-dev python-is-python3 unzip ca-certificates && rm -rf /var/lib/apt/lists/*
COPY {zip_name} /autograder/
RUN apt-get update && unzip /autograder/{zip_name} -d /autograder/source && \\
    chmod +x /autograder/source/setup.sh && /autograder/source/setup.sh && \\
    chmod +x /autograder/source/run_autograder && \\
    mkdir -p /autograder/results /autograder/submission && rm -rf /var/lib/apt/lists/*
WORKDIR /autograder
CMD ["/bin/bash", "/autograder/source/run_autograder"]
"""
