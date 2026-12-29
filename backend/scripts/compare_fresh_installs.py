"""Hold the two setups' fresh installs to each other.

One ``DATABASE_URL`` and explicit logins are two ways of giving the app the
same database, and they must end up with the same one, roles and privileges
included. Each ``upgrade_from_release.py --snapshot`` saves its fresh install's.

Usage, from ``backend/``:
    python scripts/compare_fresh_installs.py one-url.json explicit.json
"""

import json
import sys
from pathlib import Path

from upgrade_from_release import _fail, _other_setup

if __name__ == "__main__":
    mine, theirs = (json.loads(Path(name).read_text()) for name in sys.argv[1:])
    if lines := _other_setup(mine, theirs, "one DATABASE_URL"):
        _fail("The two setups' fresh installs differ", lines)
    print("The two setups' fresh installs match.")
