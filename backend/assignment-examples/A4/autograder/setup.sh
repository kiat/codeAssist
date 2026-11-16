#!/usr/bin/env bash
# Installs the JDK. JUnit 4.13.2 and Hamcrest 1.3 ship in lib/ (see lib/LICENSES.md).
# Change JDK_VERSION to match your course (11, 17 and 21 are available on Ubuntu 22.04).
set -e
JDK_VERSION=17

apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "openjdk-${JDK_VERSION}-jdk-headless"
