"""测试公共夹具：每个用例从同一份示例数据开始，避免跨用例改写事实。"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

os.environ.setdefault("WORKBENCH_DB", "/tmp/workbench-tests.sqlite3")

import pytest

from app.store import store


@pytest.fixture(autouse=True)
def reset_store():
    store.reset()
    yield
