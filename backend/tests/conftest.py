from __future__ import annotations
"""pytest 先于测试模块导入，此处一次性定好库路径，避免两个测试模块各设
THERMCAP_DB 而 app 只绑定先到者，导致第二个模块重置错库。"""

import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

if "THERMCAP_DB" not in os.environ or "pytest" in os.environ.get("THERMCAP_DB", ""):
    dirpath = tempfile.mkdtemp(prefix="thermcap-pytest-")
    os.environ["THERMCAP_DB"] = str(Path(dirpath) / "thermcap.db")
