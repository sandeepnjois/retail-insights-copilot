"""Pack tests run with the platform's environment (cd BE && uv run pytest ../usecases/retail/tests). The pack folder
goes on sys.path so its reference model host (`model_host`) imports, and USECASE points the platform at this pack."""

import os
import sys
from pathlib import Path

PACK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACK))
os.environ.setdefault("USECASE_DIR", str(PACK))
