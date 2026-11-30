#!/usr/bin/env bash
# Installs what grade_notebook.py needs to run a notebook headless.
# Runs once, at image build time (the build has network; grading does not).
set -e
pip3 install --no-cache-dir nbformat==5.10.4 nbclient==0.10.0 ipykernel==6.29.5
