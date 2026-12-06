"""SAMPLE workspace: demo accounts, knowledge bases and the SAMPLE incubation-hub documents.

Everything here is fictional SAMPLE data. Documents are inserted as pending and processed by
``ingest.tick`` in time-boxed slices, so seeding fits a Vercel function on first visit.

Knowledge bases mirror who may read what:
* Programme library (workspace) — every document marked "programme";
* <Startup> team room (restricted) — that startup's shared documents: its founders and mentors, the manager;
* Mentor council (restricted) — mentors and the manager;
* PayKirana private notes (restricted) — the PayKirana founder only;
* Hub FAQ (workspace, FAQ base) — answers taken from the SAMPLE handbook and policies, each with its source.
"""
from __future__ import annotations

import json
import os
from typing import Dict, List

from . import audit, db, parsing, security
from .config import get_settings
from .embeddings import Embedder

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data", "sample")

USERS = [  # username, display name, role
    ("admin", "Platform Admin", "admin"),
    ("manager", "Priya Raman · Programme Manager", "editor"),
    ("mentor", "Dr. Arun Prakash · Mentor", "editor"),
    ("founder", "AgroSense Founder", "editor"),
    ("paykirana", "PayKirana Founder", "editor"),
    ("guest", "Visiting Juror", "viewer"),
]
STARTUP_MEMBERS = {  # startup: (writers, readers)
    "AgroSense": (["founder", "manager"], ["mentor"]),
    "VitalLink": (["manager"], ["mentor"]),
    "PayKirana": (["paykirana", "manager"], []),
    "GreenHaul": (["manager"], []),
    "LearnLoop": (["manager"], []),
}
FAQ = [
    ("Who is the programme manager?", "Priya Raman is the programme manager.", "hub-01-programme-handbook.md"),
    ("Who mentors AgroSense?", "Dr. Arun Prakash (IoT and hardware) and Joel Thomas (product and edtech) mentor AgroSense.",
     "hub-01-programme-handbook.md"),
    ("How much seed-fund spending can a founder approve alone?",
     "Up to INR 50,000 without the programme manager's sign-off. Purchases above INR 50,000 need the programme "
     "manager's approval (policy SF-12, January 2026).", "hub-05-seed-fund-policy-sf-12.md"),
    ("What must every startup file?", "A monthly update, and a decision record for any major change.",
     "hub-01-programme-handbook.md"),
    ("How do I get into the maker lab after hours?",
     "From 15 November 2026 biometric access replaces the paper sign-in register for the maker lab; it supersedes "
     "lab rule LAB-3.", "hub-08-lab-access-meeting-transcript.txt"),
    ("When did Cohort 5 start?", "Cohort 5 started in January 2026. Cohort 4 ran from June 2025 to May 2026.",
     "hub-01-programme-handbook.md"),
]


def seeded() -> bool:
    return bool(db.scalar("SELECT count(*) FROM users"))


def seed() -> Dict[str, int]:
    """Create the SAMPLE workspace once (no-op when any user exists)."""
    s = get_settings()
    manifest = json.load(open(os.path.join(DATA, "manifest.json"), encoding="utf-8"))
    with db.tx() as c:
        c.execute("SELECT pg_advisory_xact_lock(727213)")
        if db.scalar("SELECT count(*) FROM users", conn=c):
            return {"created": 0}
        uid: Dict[str, str] = {}
        for username, name, role in USERS:
            uid[username] = db.scalar(
                "INSERT INTO users (username, display_name, password_hash, role, demo) VALUES (%s, %s, %s, %s, true) "
                "RETURNING id::text", (username, name, security.hash_password(s.demo_password), role), c)

        def kb(name: str, desc: str, visibility: str, kind: str = "document", writers: List[str] = (),
               readers: List[str] = (), owner: str = "admin") -> str:
            kid = db.scalar("INSERT INTO knowledge_bases (name, description, kind, visibility, owner_id, sample) "
                            "VALUES (%s, %s, %s, %s, %s, true) RETURNING id::text",
                            (name, desc, kind, visibility, uid[owner]), c)
            for u in writers:
                c.execute("INSERT INTO kb_members (kb_id, user_id, permission) VALUES (%s, %s, 'write') "
                          "ON CONFLICT DO NOTHING", (kid, uid[u]))
            for u in readers:
                c.execute("INSERT INTO kb_members (kb_id, user_id, permission) VALUES (%s, %s, 'read') "
                          "ON CONFLICT DO NOTHING", (kid, uid[u]))
            return kid

        kb_ids = {
            "programme": kb("Programme library", "SAMPLE · Decisions, updates and policies every member of the hub may read.",
                            "workspace", writers=["manager"]),
            "council": kb("Mentor council", "SAMPLE · Mentor council notes: mentors and the programme manager.",
                          "restricted", writers=["manager"], readers=["mentor"]),
            "private:PayKirana": kb("PayKirana private notes", "SAMPLE · Founder-only notes.", "restricted",
                                    owner="paykirana"),
            "faq": kb("Hub FAQ", "SAMPLE · Answers the programme team wrote once, each with its source document.",
                      "workspace", kind="faq", writers=["manager"]),
        }
        for startup, (writers, readers) in STARTUP_MEMBERS.items():
            kb_ids[f"room:{startup}"] = kb(f"{startup} team room", f"SAMPLE · {startup}'s shared working documents.",
                                           "restricted", writers=writers, readers=readers)

        docs = 0
        for d in manifest["documents"]:
            path = os.path.join(DATA, os.path.basename(d["file"]))
            if not d["file"].startswith("seed/") or not os.path.exists(path):
                continue
            vis, startup = d.get("visibility"), d.get("startup")
            if vis == "programme":
                target = kb_ids["programme"]
            elif vis == "shared" and startup:
                target = kb_ids[f"room:{startup}"]
            elif vis == "shared":
                target = kb_ids["council"]
            elif vis == "private" and startup == "PayKirana":
                target = kb_ids["private:PayKirana"]
            else:
                continue
            name = os.path.basename(path)
            data = open(path, "rb").read()
            text, pages = parsing.parse(name, data)
            from .ingest import create_document
            create_document(target, name, parsing.kind_of(name), text, pages, len(data), uid.get(d.get("owner"), uid["manager"]),
                            tags=[t for t in (startup, d.get("date")) if t], conn=c)
            docs += 1

        emb = Embedder()
        for q, a, src in FAQ:
            v = emb.embed_one(q)
            c.execute("INSERT INTO chunks (kb_id, chunk_type, title, content, metadata, embedding, embed_model) "
                      "VALUES (%s, 'faq', %s, %s, %s::jsonb, %s::vector, %s)",
                      (kb_ids["faq"], "FAQ", q, json.dumps({"answer": a, "source": src}), db.vec(v), emb.signature))
        audit.log("system", "seed.sample", "workspace", {"users": len(USERS), "knowledge_bases": len(kb_ids),
                                                         "documents": docs, "faq": len(FAQ)}, conn=c)
    return {"created": docs}


def demo_logins() -> List[Dict[str, str]]:
    s = get_settings()
    if not s.show_demo_logins:
        return []
    rows = db.rows("SELECT username, display_name, role FROM users WHERE demo AND NOT disabled ORDER BY created_at")
    return [{**r, "password": s.demo_password} for r in rows]
