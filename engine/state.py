"""SQLite persistence: chat log, company stats, small key/value store.
One database file per scenario, so a new company idea = a fresh world."""
from __future__ import annotations

import json
import sqlite3
import time

KEEP_CALLS = 500  # each holds a whole prompt, so this is a few megabytes
KEEP_EVENTS = 4000


class State:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                channel TEXT NOT NULL,
                author_id TEXT NOT NULL,      -- agent id, 'player' or 'system'
                author_name TEXT NOT NULL,
                author_role TEXT NOT NULL,
                text TEXT NOT NULL,
                is_agent INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_msg_channel ON messages(channel, id);
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT NOT NULL,       -- agent id, or '*' for company-wide memories
                ts REAL NOT NULL,
                text TEXT NOT NULL,
                importance INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_mem_agent ON memories(agent_id, id);
            CREATE TABLE IF NOT EXISTS ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                stat TEXT NOT NULL,
                delta REAL NOT NULL,
                new_value REAL NOT NULL,
                reason TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS files (           -- what was posted in the chat; attachments are kept with their mail
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                person TEXT NOT NULL,         -- who gave it to the boss
                author TEXT NOT NULL,         -- who it is from: that person, or somebody outside the company
                title TEXT NOT NULL,
                name TEXT NOT NULL,
                data BLOB NOT NULL,
                outside INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS papers (          -- what is in the files people know (engine/papers.py)
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                owner TEXT NOT NULL,          -- 'player' or who made it
                title TEXT NOT NULL,
                name TEXT NOT NULL,
                text TEXT NOT NULL,
                cut INTEGER NOT NULL,         -- 1 = the file was longer than what is kept
                gist TEXT NOT NULL,           -- one line about it, '' = not made yet
                readers TEXT NOT NULL,        -- JSON list of who knows what is in it
                mail INTEGER,                 -- the mail it was on
                root INTEGER NOT NULL,        -- the first version of this file
                version INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS stats (key TEXT PRIMARY KEY, value REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS people (
                id TEXT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'active',   -- active | left
                salary REAL NOT NULL DEFAULT 0,          -- per year
                role TEXT,
                reports_to TEXT,
                hired_ts REAL NOT NULL,
                left_ts REAL,
                left_reason TEXT,
                last_review_ts REAL,
                last_raise_ts REAL,
                rating INTEGER,
                spec TEXT                                -- JSON of the agent, for people hired while the company runs
            );
            CREATE TABLE IF NOT EXISTS reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                agent_id TEXT NOT NULL,
                rating INTEGER NOT NULL,
                strengths TEXT NOT NULL,
                improve TEXT NOT NULL,
                recommendation TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS proposals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                kind TEXT NOT NULL,                      -- hire | fire | promote | raise | perk | timeoff | vacation
                agent_id TEXT,
                payload TEXT NOT NULL,
                summary TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',  -- pending | approved | declined
                decided_ts REAL
            );
            CREATE TABLE IF NOT EXISTS calls (               -- the last things the model was asked, for the Debug window
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                seconds REAL NOT NULL,
                what TEXT NOT NULL,
                who TEXT NOT NULL,                       -- a name, or '' when it is nobody in particular
                place TEXT NOT NULL,
                model TEXT NOT NULL,
                system TEXT NOT NULL,
                prompt TEXT NOT NULL,
                answer TEXT NOT NULL,
                error TEXT NOT NULL,
                shown INTEGER NOT NULL DEFAULT 0         -- the answer was posted or mailed, so the boss could see it
            );
            CREATE TABLE IF NOT EXISTS happened (            -- what went on in the background, in plain words, for the Debug window
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                kind TEXT NOT NULL,
                who TEXT NOT NULL,                       -- names, or ''
                text TEXT NOT NULL,
                detail TEXT NOT NULL,                    -- e.g. the whole conversation
                call INTEGER                             -- the model call it came from
            );
            CREATE TABLE IF NOT EXISTS memory_changes (      -- what engine/upkeep.py changed, so that it can be undone
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                who TEXT NOT NULL,                       -- agent id, or '*' for the company
                kind TEXT NOT NULL,                      -- merge | drop | rate | close | replace
                before TEXT NOT NULL,                    -- JSON list of the memories as they were (close: the promise)
                undone INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS mails (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                thread INTEGER,                          -- id of the first mail of the conversation
                direction TEXT NOT NULL,                 -- in (to the boss) | out (from the boss)
                person TEXT NOT NULL,                    -- the other side: agent id, '' = someone outside the company, 'system'
                name TEXT NOT NULL,
                role TEXT NOT NULL,
                subject TEXT NOT NULL,
                body TEXT NOT NULL,
                seen INTEGER NOT NULL DEFAULT 0,
                deleted INTEGER NOT NULL DEFAULT 0,
                proposals TEXT,                          -- JSON list of proposal ids to decide on
                file_name TEXT,
                file_data BLOB,
                due REAL,                                -- out: when the answer should come; NULL = answered
                to_ids TEXT,                             -- JSON list: 'player', agent ids, 'group:<id>'
                cc_ids TEXT,
                pending TEXT                             -- out: JSON list of who still has to answer ('' = someone outside)
            );
            """
        )
        if "pinned" not in {r["name"] for r in self.db.execute("PRAGMA table_info(memories)")}:  # databases from before pinning
            self.db.execute("ALTER TABLE memories ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
        have = {r["name"] for r in self.db.execute("PRAGMA table_info(mails)")}
        for col in ("to_ids", "cc_ids", "pending"):  # databases from before mails to more than one person
            if col not in have:
                self.db.execute(f"ALTER TABLE mails ADD COLUMN {col} TEXT")
        have = {r["name"] for r in self.db.execute("PRAGMA table_info(calls)")}
        for col, kind in (("gist", "TEXT"), ("idle", "INTEGER NOT NULL DEFAULT 0")):  # databases from before the calls were summed up
            if col not in have:
                self.db.execute(f"ALTER TABLE calls ADD COLUMN {col} {kind}")
        have = {r["name"] for r in self.db.execute("PRAGMA table_info(papers)")}
        if "shared" not in have:  # 1 = the whole company may open it, not only its readers
            self.db.execute("ALTER TABLE papers ADD COLUMN shared INTEGER NOT NULL DEFAULT 0")
        if "file" not in have:  # which of `files` holds it; databases from before the shared drive: the one that was saved at the same moment
            self.db.execute("ALTER TABLE papers ADD COLUMN file INTEGER")
            for pid, name, ts in self.db.execute("SELECT id, name, ts FROM papers WHERE mail IS NULL").fetchall():
                self.db.execute("UPDATE papers SET file=(SELECT id FROM files WHERE name=? AND ABS(ts-?)<120 ORDER BY ABS(ts-?) LIMIT 1) WHERE id=?", (name, ts, ts, pid))
        self.db.commit()

    # --- what went on in the background --------------------------------
    def add_happened(self, ts: float, kind: str, who: str, text: str, detail: str, call: int | None) -> None:
        cur = self.db.execute("INSERT INTO happened(ts,kind,who,text,detail,call) VALUES(?,?,?,?,?,?)", (ts, kind, who, text, detail, call))
        self.db.execute("DELETE FROM happened WHERE id <= ?", (cur.lastrowid - KEEP_EVENTS,))
        self.db.commit()

    def happened(self, n: int = 600) -> list[sqlite3.Row]:
        """Newest first."""
        return self.db.execute("SELECT * FROM happened ORDER BY id DESC LIMIT ?", (n,)).fetchall()

    # --- what the model was asked ---------------------------------------
    def add_call(self, **fields) -> int:
        cur = self.db.execute(f"INSERT INTO calls({','.join(fields)}) VALUES({','.join('?' * len(fields))})", tuple(fields.values()))
        self.db.execute("DELETE FROM calls WHERE id <= ?", (cur.lastrowid - KEEP_CALLS,))
        self.db.commit()
        return cur.lastrowid

    def call_shown(self, answer: str) -> None:
        self.db.execute("UPDATE calls SET shown=1 WHERE id=(SELECT MAX(id) FROM calls WHERE answer=? AND shown=0)", (answer,))
        self.db.commit()

    def calls(self) -> list[sqlite3.Row]:
        """Newest first, without the long texts."""
        return self.db.execute("SELECT id, ts, what, who, place, error, shown, COALESCE(gist, substr(answer, 1, 200)) AS answer, idle, instr(answer, '[[') > 0 AS notes "
                               "FROM calls ORDER BY id DESC").fetchall()

    def call(self, cid: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM calls WHERE id=?", (cid,)).fetchone()

    # --- messages -----------------------------------------------------
    def add_message(self, channel, author_id, author_name, author_role, text, is_agent, ts=None) -> int:
        cur = self.db.execute(
            "INSERT INTO messages(ts,channel,author_id,author_name,author_role,text,is_agent) VALUES(?,?,?,?,?,?,?)",
            (ts if ts is not None else time.time(), channel, author_id, author_name, author_role, text, int(is_agent)),
        )
        self.db.commit()
        return cur.lastrowid

    def recent(self, channel: str, n: int) -> list[sqlite3.Row]:
        rows = self.db.execute("SELECT * FROM messages WHERE channel=? ORDER BY id DESC LIMIT ?", (channel, n)).fetchall()
        return list(reversed(rows))

    def last_message_ts(self, channel: str) -> float | None:
        row = self.db.execute("SELECT ts FROM messages WHERE channel=? ORDER BY id DESC LIMIT 1", (channel,)).fetchone()
        return row[0] if row else None

    def moved_on(self, channel: str, mid: int, author_id: str) -> bool:
        """Has anybody else said something in this channel since that message?"""
        return self.db.execute("SELECT 1 FROM messages WHERE channel=? AND id>? AND author_id NOT IN (?,'system') LIMIT 1", (channel, mid, author_id)).fetchone() is not None

    def last_message_by(self, channel: str, author_id: str) -> float | None:
        row = self.db.execute("SELECT ts FROM messages WHERE channel=? AND author_id=? ORDER BY id DESC LIMIT 1", (channel, author_id)).fetchone()
        return row[0] if row else None

    def agent_streak(self, channel: str) -> int:
        """Agent messages in this channel since the boss last spoke there."""
        return self.db.execute(
            """SELECT COUNT(*) FROM messages WHERE channel=? AND is_agent=1 AND id >
               COALESCE((SELECT MAX(id) FROM messages WHERE channel=? AND author_id='player'),0)""",
            (channel, channel),
        ).fetchone()[0]

    def last_agent_speaker(self, channel: str) -> str | None:
        row = self.db.execute(
            "SELECT author_id FROM messages WHERE channel=? AND is_agent=1 ORDER BY id DESC LIMIT 1", (channel,)
        ).fetchone()
        return row[0] if row else None

    def agent_messages_since(self, ts: float) -> int:
        return self.db.execute("SELECT COUNT(*) FROM messages WHERE is_agent=1 AND ts>=?", (ts,)).fetchone()[0]

    def messages_after(self, after_id: int, limit: int) -> list[sqlite3.Row]:
        """The newest `limit` messages with an id above `after_id`, oldest first."""
        rows = self.db.execute("SELECT * FROM messages WHERE id>? ORDER BY id DESC LIMIT ?", (after_id, limit)).fetchall()
        return list(reversed(rows))

    def recent_by_author(self, author_id: str, n: int) -> list[sqlite3.Row]:
        """Newest first."""
        return self.db.execute("SELECT * FROM messages WHERE author_id=? ORDER BY id DESC LIMIT ?", (author_id, n)).fetchall()

    def said_in_public(self, n: int) -> list[sqlite3.Row]:
        """The last things colleagues said outside private chats, newest first."""
        return self.db.execute("SELECT ts, text FROM messages WHERE is_agent=1 AND channel NOT LIKE 'dm-%' AND channel NOT LIKE 'backchannel%' ORDER BY id DESC LIMIT ?", (n,)).fetchall()

    def messages_by_author_since(self, ts: float) -> dict[str, int]:
        rows = self.db.execute("SELECT author_id, COUNT(*) FROM messages WHERE is_agent=1 AND ts>=? GROUP BY author_id", (ts,)).fetchall()
        return {r[0]: r[1] for r in rows}

    # --- HR: people, reviews, proposals ---------------------------------
    PERSON_COLS = {"status", "salary", "role", "reports_to", "left_ts", "left_reason", "last_review_ts", "last_raise_ts", "rating", "spec"}

    def ensure_person(self, pid: str, hired_ts: float, salary: float = 0.0, role: str | None = None,
                      reports_to: str | None = None, spec: str | None = None) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO people(id,hired_ts,salary,role,reports_to,spec) VALUES(?,?,?,?,?,?)",
            (pid, hired_ts, salary, role, reports_to, spec),
        )
        self.db.commit()

    def update_person(self, pid: str, **fields) -> None:
        bad = set(fields) - self.PERSON_COLS
        if bad or not fields:
            raise ValueError(f"cannot update {sorted(bad) or 'nothing'}")
        sets = ",".join(f"{k}=?" for k in fields)
        self.db.execute(f"UPDATE people SET {sets} WHERE id=?", (*fields.values(), pid))
        self.db.commit()

    def person(self, pid: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM people WHERE id=?", (pid,)).fetchone()

    def people(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM people ORDER BY hired_ts, rowid").fetchall()

    def add_review(self, ts: float, agent_id: str, rating: int, strengths: str, improve: str, recommendation: str) -> int:
        cur = self.db.execute(
            "INSERT INTO reviews(ts,agent_id,rating,strengths,improve,recommendation) VALUES(?,?,?,?,?,?)",
            (ts, agent_id, rating, strengths, improve, recommendation),
        )
        self.db.commit()
        return cur.lastrowid

    def reviews(self, agent_id: str, limit: int = 5) -> list[sqlite3.Row]:
        """Newest first."""
        return self.db.execute("SELECT * FROM reviews WHERE agent_id=? ORDER BY id DESC LIMIT ?", (agent_id, limit)).fetchall()

    def add_proposal(self, ts: float, kind: str, agent_id: str | None, payload: str, summary: str) -> int:
        cur = self.db.execute(
            "INSERT INTO proposals(ts,kind,agent_id,payload,summary) VALUES(?,?,?,?,?)", (ts, kind, agent_id, payload, summary)
        )
        self.db.commit()
        return cur.lastrowid

    def proposal(self, pid: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM proposals WHERE id=?", (pid,)).fetchone()

    def pending_proposals(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM proposals WHERE status='pending' ORDER BY id").fetchall()

    def update_proposal(self, pid: int, payload: str, summary: str) -> None:
        self.db.execute("UPDATE proposals SET payload=?, summary=? WHERE id=? AND status='pending'", (payload, summary, pid))
        self.db.commit()

    def decide_proposal(self, pid: int, status: str, ts: float) -> bool:
        cur = self.db.execute("UPDATE proposals SET status=?, decided_ts=? WHERE id=? AND status='pending'", (status, ts, pid))
        self.db.commit()
        return cur.rowcount == 1

    # --- mail (engine/mail.py) ------------------------------------------
    MAIL_COLS = "id,ts,thread,direction,person,name,role,subject,body,seen,deleted,proposals,file_name,due,to_ids,cc_ids,pending"  # all but the file itself

    def add_mail(self, ts: float, direction: str, person: str, name: str, role: str, subject: str, body: str, thread: int | None = None,
                 seen: int = 0, proposals: str | None = None, file_name: str | None = None, file_data: bytes | None = None, due: float | None = None,
                 to_ids: str | None = None, cc_ids: str | None = None, pending: str | None = None) -> int:
        mid = self.db.execute(
            "INSERT INTO mails(ts,direction,person,name,role,subject,body,thread,seen,proposals,file_name,file_data,due,to_ids,cc_ids,pending) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ts, direction, person, name, role, subject, body, thread, seen, proposals, file_name, file_data, due, to_ids, cc_ids, pending),
        ).lastrowid
        if thread is None:
            self.db.execute("UPDATE mails SET thread=id WHERE id=?", (mid,))
        self.db.commit()
        return mid

    def mail(self, mid: int) -> sqlite3.Row | None:
        return self.db.execute(f"SELECT {self.MAIL_COLS} FROM mails WHERE id=? AND deleted=0", (mid,)).fetchone()

    def mails(self, limit: int) -> list[sqlite3.Row]:
        """Newest first."""
        return self.db.execute(f"SELECT {self.MAIL_COLS} FROM mails WHERE deleted=0 ORDER BY ts DESC, id DESC LIMIT ?", (limit,)).fetchall()

    def mail_thread(self, thread: int) -> list[sqlite3.Row]:
        """Oldest first, including deleted ones: the other side still has them."""
        return self.db.execute(f"SELECT {self.MAIL_COLS} FROM mails WHERE thread=? ORDER BY id", (thread,)).fetchall()

    def mail_file(self, mid: int) -> tuple[str, bytes] | None:
        row = self.db.execute("SELECT file_name, file_data FROM mails WHERE id=? AND deleted=0 AND file_data IS NOT NULL", (mid,)).fetchone()
        return (row[0], row[1]) if row else None

    # --- files: everything you were given, in the chat or by mail ---------
    def add_file(self, ts: float, person: str, author: str, title: str, name: str, data: bytes, outside: bool = False) -> int:
        cur = self.db.execute("INSERT INTO files(ts,person,author,title,name,data,outside) VALUES(?,?,?,?,?,?,?)", (ts, person, author, title, name, data, int(outside)))
        self.db.commit()
        return cur.lastrowid

    def files(self, limit: int = 500) -> list[dict]:
        """Newest first, without the contents. A file stays when you delete the mail it came with. No author: you mailed it yourself.
        A file that was changed is one entry, the newest version, with the others under `versions` (newest first)."""
        rows = self.db.execute(
            """SELECT 'chat' AS place, id, ts, author, title, name, LENGTH(data) AS size, outside FROM files
               UNION ALL
               SELECT 'mail', id, ts, CASE direction WHEN 'in' THEN name END, subject, file_name, LENGTH(file_data), direction='in' AND (person='' OR person LIKE 'contact:%') FROM mails WHERE file_data IS NOT NULL
               ORDER BY ts DESC, id DESC""").fetchall()
        papers = {}
        for p in self.db.execute("SELECT id, root, version, shared, file, mail FROM papers ORDER BY id"):
            papers |= {(place, p[place_id]): p for place, place_id in (("chat", "file"), ("mail", "mail")) if p[place_id]}
        out, seen = [], {}
        for r in rows:
            f, p = dict(r), papers.get((r["place"], r["id"]))
            if p is None:
                out.append({**f, "root": None, "shared": False, "versions": []})
                continue
            if (top := seen.get(p["root"])) is None:
                seen[p["root"]] = top = {**f, "root": p["root"], "paper": p["id"], "shared": False, "versions": []}
                out.append(top)
            elif p["id"] > top["paper"]:  # saved in the same second
                top |= {**f, "paper": p["id"]}
            top["author"], top["outside"] = f["author"], f["outside"]  # in the end those of the oldest: who it is from
            top["versions"].append({"version": p["version"], "place": f["place"], "id": f["id"], "ts": f["ts"], "by": f["author"]})
        shared = {r[0] for r in self.db.execute("SELECT root FROM papers WHERE shared=1 AND id IN (SELECT MAX(id) FROM papers GROUP BY root)")}
        for f in out:
            f["shared"] = f["root"] in shared
            by = {v["version"]: v for v in f["versions"]}  # the same version sent to several people is one version, and the oldest says who made it
            f["versions"] = [by[n] for n in sorted(by, reverse=True)]
        return out[:limit]

    def file(self, place: str, fid: int) -> tuple[str, bytes] | None:
        query = "SELECT name, data FROM files WHERE id=?" if place == "chat" else "SELECT file_name, file_data FROM mails WHERE id=? AND file_data IS NOT NULL"
        row = self.db.execute(query, (fid,)).fetchone()
        return (row[0], row[1]) if row else None

    # --- what is in the files people know -----------------------------------
    def add_paper(self, root: int | None = None, **f) -> int:
        pid = self.db.execute(f"INSERT INTO papers({','.join(f)},root) VALUES({','.join('?' * len(f))},?)", (*f.values(), root or 0)).lastrowid
        if root is None:
            self.db.execute("UPDATE papers SET root=id WHERE id=?", (pid,))
        self.db.commit()
        return pid

    def papers(self, limit: int = 300) -> list[sqlite3.Row]:
        """Newest first."""
        return self.db.execute("SELECT * FROM papers ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def drive(self, limit: int = 300) -> list[sqlite3.Row]:
        """Every file once, as it is now. The last changed first."""
        return self.db.execute("SELECT * FROM papers WHERE id IN (SELECT MAX(id) FROM papers GROUP BY root) ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def latest_paper(self, root: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM papers WHERE root=? ORDER BY id DESC LIMIT 1", (root,)).fetchone()

    def paper_of(self, place: str, fid: int) -> sqlite3.Row | None:
        """What is in a file of the Files window."""
        return self.db.execute(f"SELECT * FROM papers WHERE {'file' if place == 'chat' else 'mail'}=? ORDER BY id DESC LIMIT 1", (fid,)).fetchone()

    def paper(self, pid: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM papers WHERE id=?", (pid,)).fetchone()

    def update_paper(self, pid: int, **fields) -> None:
        if not fields or set(fields) - {"gist", "readers", "mail", "shared"}:
            raise ValueError(f"cannot update {sorted(fields)}")
        self.db.execute(f"UPDATE papers SET {','.join(f'{k}=?' for k in fields)} WHERE id=?", (*fields.values(), pid))
        self.db.commit()

    def mails_due(self, now: float) -> list[int]:
        return [r[0] for r in self.db.execute("SELECT id FROM mails WHERE due<=? AND deleted=0 ORDER BY id", (now,))]

    def mailed_proposals(self) -> set[int]:
        return {p for r in self.db.execute("SELECT proposals FROM mails WHERE proposals IS NOT NULL") for p in json.loads(r[0])}

    def update_mail(self, mid: int, **fields) -> None:
        bad = set(fields) - {"seen", "deleted", "due", "pending"}
        if bad or not fields:
            raise ValueError(f"cannot update {sorted(bad) or 'nothing'}")
        self.db.execute(f"UPDATE mails SET {','.join(f'{k}=?' for k in fields)} WHERE id=?", (*fields.values(), mid))
        self.db.commit()

    # --- memories -----------------------------------------------------
    def add_memory(self, agent_id: str, text: str, importance: int = 2, ts: float | None = None, keep: int = 80) -> bool:
        text = text.strip()
        dupes = self.db.execute("SELECT text FROM memories WHERE agent_id=? ORDER BY id DESC LIMIT 20", (agent_id,)).fetchall()
        if not text or any(r[0].lower() == text.lower() for r in dupes):
            return False
        self.db.execute(
            "INSERT INTO memories(agent_id,ts,text,importance) VALUES(?,?,?,?)",
            (agent_id, ts if ts is not None else time.time(), text, max(1, min(3, int(importance)))),
        )
        excess = self.db.execute("SELECT COUNT(*) FROM memories WHERE agent_id=? AND pinned=0", (agent_id,)).fetchone()[0] - keep
        if excess > 0:  # forget the oldest of the least important
            self.db.execute(
                "DELETE FROM memories WHERE id IN (SELECT id FROM memories WHERE agent_id=? AND pinned=0 ORDER BY importance ASC, id ASC LIMIT ?)",
                (agent_id, excess),
            )
        self.db.commit()
        return True

    def memories(self, agent_id: str, limit: int = 40) -> list[sqlite3.Row]:
        """Newest first."""
        return self.db.execute("SELECT * FROM memories WHERE agent_id=? ORDER BY id DESC LIMIT ?", (agent_id, limit)).fetchall()

    def pinned(self, agent_id: str) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM memories WHERE agent_id=? AND pinned=1 ORDER BY id", (agent_id,)).fetchall()

    def memory(self, mid: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()

    def find_memory(self, agent_id: str, text: str) -> sqlite3.Row | None:
        return next((r for r in self.memories(agent_id, 1000) if r["text"].lower() == text.strip().lower()), None)

    def message_text(self, mid: int) -> str | None:
        row = self.db.execute("SELECT text FROM messages WHERE id=?", (mid,)).fetchone()
        return row[0] if row else None

    def set_message_text(self, mid: int, text: str) -> None:
        self.db.execute("UPDATE messages SET text=? WHERE id=?", (text, mid))
        self.db.commit()

    def pin_memory(self, mid: int, on: bool) -> None:
        self.db.execute("UPDATE memories SET pinned=? WHERE id=?", (int(on), mid))
        self.db.commit()

    def forget_memory(self, mid: int) -> None:
        self.db.execute("DELETE FROM memories WHERE id=?", (mid,))
        self.db.commit()

    def rewrite_memory(self, mid: int, text: str, importance: int) -> None:
        self.db.execute("UPDATE memories SET text=?, importance=? WHERE id=?", (text, importance, mid))
        self.db.commit()

    def restore_memory(self, r: dict) -> None:
        self.db.execute("INSERT OR REPLACE INTO memories(id,agent_id,ts,text,importance,pinned) VALUES(?,?,?,?,?,?)",
                        (r["id"], r["agent_id"], r["ts"], r["text"], r["importance"], r["pinned"]))
        self.db.commit()

    def add_memory_change(self, ts: float, who: str, kind: str, before: str) -> int:
        cur = self.db.execute("INSERT INTO memory_changes(ts,who,kind,before) VALUES(?,?,?,?)", (ts, who, kind, before))
        self.db.execute("DELETE FROM memory_changes WHERE undone=0 AND id <= ?", (cur.lastrowid - 1000,))
        self.db.commit()
        return cur.lastrowid

    def memory_change(self, n: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM memory_changes WHERE id=?", (n,)).fetchone()

    def memory_change_undone(self, n: int) -> None:
        self.db.execute("UPDATE memory_changes SET undone=1 WHERE id=?", (n,))
        self.db.commit()

    def undone_memories(self) -> set[int]:
        """The memories the boss put back."""
        return {r["id"] for (before,) in self.db.execute("SELECT before FROM memory_changes WHERE undone=1 AND kind != 'close'") for r in json.loads(before)}

    # --- ledger: every change to a stat, so spreadsheets can show real history -------
    def add_ledger(self, ts: float, stat: str, delta: float, new_value: float, reason: str) -> None:
        self.db.execute("INSERT INTO ledger(ts,stat,delta,new_value,reason) VALUES(?,?,?,?,?)", (ts, stat, delta, new_value, reason))
        self.db.commit()

    def ledger(self, limit: int = 100) -> list[sqlite3.Row]:
        """Newest first."""
        return self.db.execute("SELECT * FROM ledger ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    # --- stats --------------------------------------------------------
    def init_stats(self, initial: dict[str, float]) -> None:
        for k, v in initial.items():
            self.db.execute("INSERT OR IGNORE INTO stats(key,value) VALUES(?,?)", (k, v))
        self.db.commit()

    def stats(self) -> dict[str, float]:
        return {r["key"]: r["value"] for r in self.db.execute("SELECT key,value FROM stats ORDER BY rowid")}

    def set_stat(self, key: str, value: float) -> None:
        self.db.execute("INSERT INTO stats(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
        self.db.commit()

    # --- kv -----------------------------------------------------------
    def get(self, key: str, default: str | None = None) -> str | None:
        row = self.db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def has_prefix(self, prefix: str) -> bool:
        return self.db.execute("SELECT 1 FROM kv WHERE substr(key,1,?)=? LIMIT 1", (len(prefix), prefix)).fetchone() is not None

    def put(self, key: str, value: str) -> None:
        self.db.execute("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
        self.db.commit()
