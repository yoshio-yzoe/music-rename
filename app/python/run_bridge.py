"""Started by the Mac app with the bundled Python (-I -B): only sees the bundled package."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from music_rename.bridge import main

raise SystemExit(main())
