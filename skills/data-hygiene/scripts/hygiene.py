#!/usr/bin/env python3
"""Start the data hygiene checker: python hygiene.py scan <project folder>."""

import sys

from data_hygiene.cli import main

if __name__ == "__main__":
    sys.exit(main())
