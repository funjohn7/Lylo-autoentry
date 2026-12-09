"""Persistent local template and event storage. Order rows stay out of the log."""
from datetime import datetime
import json
import sqlite3


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS templates(name TEXT PRIMARY KEY, config TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, message TEXT NOT NULL);
        """)

    def log(self, message):
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        with self.db:
            self.db.execute("INSERT INTO events(message) VALUES (?)", (f"{now}  {message}",))

    def recent(self):
        return [r[0] for r in self.db.execute("SELECT message FROM events ORDER BY id DESC LIMIT 100")]

    def names(self):
        return [r[0] for r in self.db.execute("SELECT name FROM templates ORDER BY name")]

    def template(self, action, name, config):
        if not name or len(name) > 100:
            raise ValueError("模板名称需要 1 至 100 个字符。")
        result = {}
        with self.db:
            if action == "save":
                self.db.execute("INSERT OR REPLACE INTO templates VALUES (?, ?)",
                                (name, json.dumps(config, ensure_ascii=False)))
            elif action == "delete":
                self.db.execute("DELETE FROM templates WHERE name=?", (name,))
            elif action == "load":
                row = self.db.execute("SELECT config FROM templates WHERE name=?", (name,)).fetchone()
                if not row:
                    raise ValueError("找不到该模板，请刷新列表。")
                result["config"] = json.loads(row[0])
            else:
                raise ValueError("未知模板操作。")
        return dict(result, templates=self.names())
