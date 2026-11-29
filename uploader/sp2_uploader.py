#!/usr/bin/env -S uv run --script
# Copyright (C) 2025 theamk
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
# /// script
# requires-python = ">=3.11"
# dependencies = [
#    "miniaudio>=1.61",
#    "pyserial>=3.5",
# ]
# ///


"""Launcher for soundplay_2.uploader."""
# Skip __pycache__ dir, our files are small
import sys
sys.dont_write_bytecode = True

from soundplay_2.uploader import main


if __name__ == '__main__':
    main()
