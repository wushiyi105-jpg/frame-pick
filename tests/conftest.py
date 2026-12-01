import os
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp())
os.environ.setdefault("FRAME_PICK_DB", str(_tmp / "test.db"))
os.environ.setdefault("FRAME_PICK_SETTINGS", str(_tmp / "settings.json"))
