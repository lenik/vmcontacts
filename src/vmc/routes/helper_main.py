# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Entry point for helper.py when PYTHONPATH cannot be set by the caller."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vmc import plat  # noqa: E402
from vmc.routes import helper  # noqa: E402

if __name__ == "__main__":
    plat.setup()
    sys.exit(helper.main(sys.argv))
