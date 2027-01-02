"""Questions from shops to us, and our answers. Kept beside the list of shops, not in a shop's own ledger."""
import logging
import os
import re
import smtplib
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from server import ClientError, require

log = logging.getLogger("stallmate")
now = lambda: datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def words(value, limit, message):
    require(isinstance(value, str), message)
    text = re.sub(r"[\x00-\x08\x0b-\x1f]", " ", value.replace("\r", "")).strip()
    require(text, message)
    require(len(text) <= limit, f"Keep it under {limit:,} characters.")
    return text


def maybe(value, limit):
    """Where it happened and what went wrong: filled in by the help chat, or left empty."""
    return " ".join(re.sub(r"[\x00-\x1f]", " ", value).split())[:limit] if isinstance(value, str) else ""


def send_mail(to, subject, text):
    """Sent in the background. Without mail settings nothing is sent, and everything else works as before."""
    host, user, password = (os.environ.get(name, "") for name in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS"))
    if not (host and user and password):
        return
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = f"StallMate <{os.environ.get('MAIL_FROM') or user}>", to, subject
    message["Reply-To"] = os.environ.get("SUPPORT_MAIL", "support@zoftiq.com")
    message.set_content(text)

    def work():
        try:
            port = int(os.environ.get("SMTP_PORT") or 465)
            with (smtplib.SMTP_SSL if port == 465 else smtplib.SMTP)(host, port, timeout=30) as smtp:
                if port != 465 and smtp.has_extn("starttls") or port == 587:
                    smtp.starttls()
                smtp.login(user, password)
                smtp.send_message(message)
        except (OSError, smtplib.SMTPException) as error:
            log.error("Mail was not sent: %s", type(error).__name__)
    threading.Thread(target=work, daemon=True, name="mail").start()


class Tickets:
    def __init__(self, directory, tell):
        """`tell(what, code, to)` sends a short mail."""
        self.connect, self.find, self.tell = directory.connect, directory.find, tell
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS tickets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL, who TEXT NOT NULL, name TEXT NOT NULL, email TEXT NOT NULL DEFAULT '',
                    subject TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'open', created TEXT NOT NULL, updated TEXT NOT NULL, unread INTEGER NOT NULL DEFAULT 0,
                    page TEXT NOT NULL DEFAULT '', trouble TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS ticket_messages (ticket INTEGER NOT NULL, time TEXT NOT NULL, ours INTEGER NOT NULL, name TEXT NOT NULL, text TEXT NOT NULL);
            """)

    def rows(self, sql, *values):
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute(sql, values)]

    def get(self, number):
        found = self.rows("SELECT * FROM tickets WHERE id=?", number) if type(number) is int and 0 < number < 2 ** 53 else []
        if not found:
            raise ClientError(404, "That question was not found.")
        return found[0]

    def open_count(self):
        return self.rows("SELECT COUNT(*) AS n FROM tickets WHERE state='open'")[0]["n"]

    def talk(self, number):
        return [{**row, "ours": bool(row["ours"])} for row in
                self.rows("SELECT time, ours, name, text FROM ticket_messages WHERE ticket=? ORDER BY rowid", number)]

    @staticmethod
    def view(row):
        return {**{key: row[key] for key in ("id", "name", "subject", "state", "created", "updated", "page", "trouble")}, "unread": bool(row["unread"])}

    def add(self, number, ours, name, text, state):
        time = now()
        with self.connect() as db:
            db.execute("INSERT INTO ticket_messages VALUES (?, ?, ?, ?, ?)", (number, time, int(ours), name, text))
            db.execute("UPDATE tickets SET state=?, updated=?, unread=? WHERE id=?", (state, time, int(ours), number))

    def update(self, number, **row):
        with self.connect() as db:
            db.execute(f"UPDATE tickets SET {', '.join(key + '=?' for key in row)} WHERE id=?", (*row.values(), number))

    def theirs(self, code, user, body):
        """From inside a shop. `user` has who, name, email and all; `all` means the owner, who sees every question of the shop."""
        def mine():
            row = self.get(body.get("id"))
            if row["code"] != code or not (user["all"] or row["who"] == user["who"]):
                raise ClientError(404, "That question was not found.")
            return row
        step = body.get("action")
        if step == "ask":
            subject = " ".join(words(body.get("subject"), 120, "Say in a few words what it is about.").split())
            text = words(body.get("text"), 4000, "Write your question.")
            day = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
            if self.rows("SELECT COUNT(*) AS n FROM tickets WHERE code=? AND created>?", code, day)[0]["n"] >= 20:
                raise ClientError(429, "That is many questions for one day. Please add to one you have already sent.")
            time = now()
            with self.connect() as db:
                number = db.execute("INSERT INTO tickets (code, who, name, email, subject, created, updated, page, trouble) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                    (code, user["who"], user["name"], user["email"], subject, time, time,
                                     maybe(body.get("page"), 200), maybe(body.get("trouble"), 1000))).lastrowid
            self.add(number, False, user["name"], text, "open")
            self.tell("ticket", code)
            if body.get("brief") is True:
                return {"id": number}
        elif step == "reply":
            row, text = mine(), words(body.get("text"), 4000, "Write your message.")
            require(len(self.talk(row["id"])) < 200, "This one is full. Please send a new question.")
            self.add(row["id"], False, user["name"], text, "open")
            if row["state"] != "open":
                self.tell("ticket", code)
        elif step == "close":
            self.update(mine()["id"], state="closed", unread=0)
        elif step == "read":
            row = mine()
            if row["unread"] and row["who"] == user["who"]:
                self.update(row["id"], unread=0)
            return {"ticket": {**self.view(row), "messages": self.talk(row["id"])}}
        elif step:
            raise ClientError(400, "Unknown action.")
        found = self.rows("SELECT * FROM tickets WHERE code=? AND (? OR who=?) ORDER BY updated DESC LIMIT 200", code, int(user["all"]), user["who"])
        return {"tickets": [self.view(row) for row in found]}

    def ours(self, body):
        """On our admin page."""
        def latest(number):
            found = self.rows("SELECT ours, text, COUNT(*) OVER () AS n FROM ticket_messages WHERE ticket=? ORDER BY rowid DESC LIMIT 1", number)
            return {"messages": found[0]["n"], "last": {"ours": bool(found[0]["ours"]), "text": " ".join(found[0]["text"].split())[:160]}} if found else {}
        full = lambda row: {**self.view(row), **latest(row["id"]), "code": row["code"], "company": (self.find(row["code"]) or {"name": row["code"]})["name"]}
        step = body.get("action")
        if not step:
            return {"tickets": [full(row) for row in self.rows("SELECT * FROM tickets ORDER BY state='open' DESC, updated DESC LIMIT 500")]}
        row = self.get(body.get("id"))
        if step == "reply":
            self.add(row["id"], True, "Zoftiq", words(body.get("text"), 4000, "Write your answer."), "closed" if body.get("close") is True else "answered")
            self.tell("answer", row["code"], row["email"])
        elif step in ("close", "open"):
            self.update(row["id"], state="closed" if step == "close" else "open")
        elif step != "read":
            raise ClientError(400, "Unknown action.")
        row = self.get(row["id"])
        return {"ticket": {**full(row), "email": row["email"], "messages": self.talk(row["id"])}}
