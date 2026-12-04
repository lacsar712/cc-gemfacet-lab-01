# -*- coding: utf-8 -*-
"""pytest 引导：为后端 SQLite 指一个可写的默认数据目录。

各 GF-F01 红测用 tmp_path + monkeypatch 做逐用例隔离；这里只保证未显式设置
GEMFACET_DATA 时，仓库自带测试不会因为默认 /data 不可建而在 import/建库阶段失败。
"""
from __future__ import annotations

import os
import tempfile

if not os.environ.get("GEMFACET_DATA"):
    os.environ["GEMFACET_DATA"] = tempfile.mkdtemp(prefix="gf-f01-pytest-data-")
