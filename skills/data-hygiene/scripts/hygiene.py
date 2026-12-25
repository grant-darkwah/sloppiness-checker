#!/usr/bin/env python3
"""Start the data hygiene checker: python hygiene.py scan <project folder>."""

import sys

from data_hygiene import needs

if __name__ == "__main__":
    needs.stop_if_missing()
    try:
        from data_hygiene.cli import main  # noqa: PLC0415 - it can't be read until the packages are there
    except KeyboardInterrupt:
        sys.exit(2)
    sys.exit(main())
