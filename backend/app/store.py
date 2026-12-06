"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import LEDGER_MODULES, LEDGER_SEED_ROWS, SEED_ROWS


class Store:
    active = ContextVar("workbench_transaction", default=None)

    def __init__(self):
        self._ready_path: Path | None = None

    @property
    def path(self) -> Path:
        # 路径在首次使用时解析，测试可以在导入后再切换 WORKBENCH_DB。
        return Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))

    def _ensure_ready(self):
        path = self.path
        expected = getattr(self, "_ready_path", None)
        if expected == path:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        # 直接连原始文件建表，不能再走 connect()，否则会递归回本方法。
        with closing(sqlite3.connect(path, timeout=10)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            self._insert_seed(db)
        self._ready_path = path

    @staticmethod
    def _insert_seed(db):
        db.executemany(
            "INSERT OR IGNORE INTO modules VALUES (?,?)",
            [
                (name, json.dumps(rows, ensure_ascii=False))
                for name, rows in SEED_ROWS.items()
            ]
            + [
                (name, json.dumps(LEDGER_SEED_ROWS.get(name, []), ensure_ascii=False))
                for name in LEDGER_MODULES
            ],
        )

    def connect(self):
        self._ensure_ready()
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, module):
        """在单个模块的写事务内修改记录。"""
        with self.edit_many(module) as records:
            yield records[module]

    @contextmanager
    def edit_many(self, *modules):
        """把多个模块放进同一个 BEGIN IMMEDIATE 事务。

        工序交接、材料领用和经费核销必须一次写成：任何一步校验失败都不能
        留下“交接已生效但领用尚未转名”这类半截状态。读模块不在事务集合里
        时沿用同一连接读取，保证看到的是同一快照。
        """
        names = tuple(dict.fromkeys(modules))
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = {module: self.read(db, module) for module in names}
            token = self.active.set((db, records))
            try:
                yield records
                for module, rows in records.items():
                    # 新交接/领用模块按需建行，不依赖初始化种子。
                    db.execute(
                        "INSERT OR REPLACE INTO modules(name, records) VALUES (?,?)",
                        (module, json.dumps(rows, ensure_ascii=False)),
                    )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def reset(self):
        """把业务数据恢复到初始示例：测试隔离和本地重建时使用。"""
        self._ensure_ready()
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("DELETE FROM modules")
            self._insert_seed(db)

    def rows(self, module):
        active = self.active.get()
        if active:
            db, records = active
            if module in records:
                return records[module]
            return self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        # 只汇总登记在册的业务模块；交接、领用、核销属于工序下的子台账，
        # 不额外挤占“业务模块”口径。
        with closing(self.connect()) as db:
            modules = []
            for key in self.module_names():
                rows = self.read(db, key)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
