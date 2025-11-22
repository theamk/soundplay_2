#!/bin/bash
set -e -u -o pipefail
uv run --with=pylint,pyserial pylint *.py
