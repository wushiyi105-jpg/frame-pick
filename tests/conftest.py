import os
import tempfile
from pathlib import Path

os.environ.setdefault("FRAME_PICK_DB", str(Path(tempfile.mkdtemp()) / "test.db"))
