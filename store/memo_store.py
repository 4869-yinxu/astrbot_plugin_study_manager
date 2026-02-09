"""备忘录存储 - SQLite"""

import sqlite3
import os
from typing import List, Dict, Optional
from datetime import datetime, timedelta

from astrbot.api import logger


class MemoStore:
    """备忘录/任务存储"""

    def __init__(self, db_path: str):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS memos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    group_id TEXT NOT NULL,
                    memo_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT DEFAULT '',
                    deadline TEXT,
                    reminded INTEGER DEFAULT 0,
                    created_at TEXT DEFAULT (datetime('now', 'localtime')),
                    status TEXT DEFAULT 'active'
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS daily_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    group_id TEXT NOT NULL,
                    sender_id TEXT NOT NULL,
                    sender_name TEXT DEFAULT '',
                    message TEXT NOT NULL,
                    is_admin_msg INTEGER DEFAULT 0,
                    created_at TEXT DEFAULT (datetime('now', 'localtime'))
                )
            """)
            conn.commit()
        logger.info(f"[study_manager] 数据库初始化完成: {self.db_path}")

    def add_memo(self, group_id: str, memo_type: str, title: str,
                 content: str = "", deadline: str = "") -> int:
        """添加备忘录，返回 ID"""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                "INSERT INTO memos (group_id, memo_type, title, content, deadline) VALUES (?, ?, ?, ?, ?)",
                (group_id, memo_type, title, content, deadline),
            )
            conn.commit()
            memo_id = cursor.lastrowid
            logger.info(f"[study_manager] 新增备忘录 #{memo_id}: [{memo_type}] {title}")
            return memo_id

    def get_active_memos(self, group_id: str) -> List[Dict]:
        """获取指定群的活跃备忘录"""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM memos WHERE group_id = ? AND status = 'active' ORDER BY deadline ASC",
                (group_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_upcoming_deadlines(self, hours: int = 24) -> List[Dict]:
        """获取即将到期的备忘录（全局）"""
        now = datetime.now()
        future = now + timedelta(hours=hours)
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT * FROM memos 
                   WHERE status = 'active' AND deadline != '' AND reminded = 0
                   AND deadline <= ? AND deadline >= ?
                   ORDER BY deadline ASC""",
                (future.strftime("%Y-%m-%d %H:%M"), now.strftime("%Y-%m-%d %H:%M")),
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_reminded(self, memo_id: int):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE memos SET reminded = 1 WHERE id = ?", (memo_id,))
            conn.commit()

    def complete_memo(self, memo_id: int):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE memos SET status = 'done' WHERE id = ?", (memo_id,))
            conn.commit()

    def log_message(self, group_id: str, sender_id: str, sender_name: str,
                    message: str, is_admin: bool = False):
        """记录群消息（用于每日总结）"""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO daily_messages (group_id, sender_id, sender_name, message, is_admin_msg) VALUES (?, ?, ?, ?, ?)",
                (group_id, sender_id, sender_name, message, 1 if is_admin else 0),
            )
            conn.commit()

    def get_today_admin_messages(self, group_id: str) -> List[Dict]:
        """获取今天的管理员消息"""
        today = datetime.now().strftime("%Y-%m-%d")
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT * FROM daily_messages 
                   WHERE group_id = ? AND is_admin_msg = 1 AND created_at LIKE ?
                   ORDER BY created_at ASC""",
                (group_id, f"{today}%"),
            ).fetchall()
            return [dict(r) for r in rows]

    def cleanup_old_messages(self, days: int = 7):
        """清理旧消息记录"""
        cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM daily_messages WHERE created_at < ?", (cutoff,))
            conn.commit()
