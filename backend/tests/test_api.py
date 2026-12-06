"""The API end to end on the SAMPLE workspace: auth, access, ingestion, search, chat, FAQ, graph, admin."""
import json

from conftest import kb_id

from sentinel import audit, db, evaluate, retrieval


def test_health_and_demo_accounts(client):
    h = client.get("/api/health").json()
    assert h["database"] == "ok" and h["models"]["embedding"]["signature"].startswith("hashing")
    names = {a["username"] for a in client.get("/api/auth/demo").json()["accounts"]}
    assert {"admin", "manager", "mentor", "founder", "paykirana", "guest"} <= names


def test_login_logout_and_lockout(client, as_user):
    c = as_user("founder")
    assert c.get("/api/auth/me").json()["user"]["username"] == "founder"
    c.post("/api/auth/logout")
    c.cookies.clear()
    assert c.get("/api/auth/me").status_code == 401
    db.execute("INSERT INTO users (username, display_name, password_hash, role) VALUES ('locky', 'L', 'x', 'viewer') "
               "ON CONFLICT DO NOTHING")
    codes = [client.post("/api/auth/login", json={"username": "locky", "password": "wrong"}).status_code for _ in range(6)]
    assert codes[:5] == [401] * 5 and codes[5] == 429


def test_founder_sees_only_their_bases(as_user):
    names = {k["name"] for k in as_user("founder").get("/api/kbs").json()["knowledge_bases"]}
    assert "AgroSense team room" in names and "Programme library" in names and "Hub FAQ" in names
    assert not names & {"PayKirana team room", "PayKirana private notes", "Mentor council", "VitalLink team room"}
    admin = {k["name"] for k in as_user("admin").get("/api/kbs").json()["knowledge_bases"]}
    assert "PayKirana private notes" in admin


def test_hidden_bases_and_documents_answer_404(as_user):
    c = as_user("founder")
    hidden = kb_id("PayKirana private notes")
    assert c.get(f"/api/kbs/{hidden}").status_code == 404
    doc = db.scalar("SELECT id::text FROM documents WHERE kb_id = %s LIMIT 1", (hidden,))
    assert c.get(f"/api/documents/{doc}").status_code == 404
    assert c.get(f"/api/documents/{doc}/chunks").status_code == 404
    # asking for a hidden base by id silently narrows the search to nothing
    r = c.post("/api/search", json={"query": "angel round", "kb_ids": [hidden], "mode": "hybrid"}).json()
    assert r["kb_ids"] == [] and r["hits"] == []


def test_search_never_returns_hidden_chunks(as_user):
    allowed = {k["id"] for k in as_user("founder").get("/api/kbs").json()["knowledge_bases"]}
    c = as_user("founder")
    for mode in retrieval.MODES:
        hits = c.post("/api/search", json={"query": "PayKirana angel round valuation Northbank", "mode": mode}).json()["hits"]
        assert all(h["kb_id"] in allowed for h in hits), mode


def test_roles_limit_writes(as_user):
    guest = as_user("guest")
    assert guest.post("/api/kbs", json={"name": "Mine"}).status_code == 403
    founder = as_user("founder")
    prog = kb_id("Programme library")
    assert founder.post(f"/api/kbs/{prog}/documents/text", json={"title": "x", "content": "y" * 40}).status_code == 403
    assert founder.patch(f"/api/kbs/{prog}", json={"name": "Renamed"}).status_code == 403


def test_upload_processes_to_ready_with_graph(as_user):
    c = as_user("founder")
    room = kb_id("AgroSense team room")
    body = ("# Field visit\n\nSAMPLE DATA. Karthik Selvam replaced the GSM modem at the Erode farm. "
            "The Erode gateway now reports every hour to the AgroSense dashboard.")
    r = c.post(f"/api/kbs/{room}/documents", files={"file": ("visit.md", body.encode(), "text/markdown")})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ready"
    doc = c.get(f"/api/documents/{r.json()['id']}").json()
    assert [t["stage"] for t in doc["timeline"]][:4] == ["parse", "chunk", "embed", "graph"]
    chunks = c.get(f"/api/documents/{doc['id']}/chunks").json()["chunks"]
    assert chunks and sum(ch["facts"] for ch in chunks) >= 1
    dup = c.post(f"/api/kbs/{room}/documents", files={"file": ("again.md", body.encode(), "text/markdown")})
    assert dup.status_code == 422 and "same content" in dup.json()["detail"]
    hits = c.post("/api/search", json={"query": "Erode gateway modem", "mode": "keyword"}).json()["hits"]
    assert hits and hits[0]["document_id"] == doc["id"]


def test_chunk_edit_keeps_a_revision_and_reindexes(as_user):
    c = as_user("founder")
    room = kb_id("AgroSense team room")
    doc = c.post(f"/api/kbs/{room}/documents/text", json={"title": "edit me", "content": "Original note about Coimbatore pumps and Salem valves."}).json()
    ch = c.get(f"/api/documents/{doc['id']}/chunks").json()["chunks"][0]
    r = c.patch(f"/api/chunks/{ch['id']}", json={"content": "Corrected note about Tiruppur pumps and Salem valves."})
    assert r.status_code == 200 and r.json()["revision"] == 1
    revs = c.get(f"/api/chunks/{ch['id']}/revisions").json()["revisions"]
    assert revs[0]["content"].startswith("Original")
    hits = c.post("/api/search", json={"query": "Tiruppur pumps", "mode": "keyword"}).json()["hits"]
    assert hits and hits[0]["id"] == ch["id"]
    assert c.get(f"/api/documents/{doc['id']}").json()["status"] == "ready"
    assert c.delete(f"/api/documents/{doc['id']}").status_code == 200
    assert not db.scalar("SELECT count(*) FROM entities WHERE norm = 'tiruppur' AND kb_id = %s", (room,))


def test_unsupported_upload_is_refused(as_user):
    r = as_user("founder").post(f"/api/kbs/{kb_id('AgroSense team room')}/documents",
                                files={"file": ("x.exe", b"MZ....", "application/octet-stream")})
    assert r.status_code == 422 and "not supported" in r.json()["detail"]


def test_all_modes_and_compare(as_user):
    c = as_user("manager")
    r = c.post("/api/search/compare", json={"query": "Why did PayKirana switch away from Northbank?", "top_k": 5}).json()
    assert set(r["results"]) == set(retrieval.MODES)
    for mode, res in r["results"].items():
        assert res["hits"], mode
    kw = r["results"]["keyword"]["hits"][0]
    assert kw["document"] == "paykirana-04-board-note-switch-to-credilink.md"
    stages = [t["stage"] for t in r["results"]["hybrid_graph"]["trace"]]
    assert stages == ["vector_search", "keyword_search", "entity_search", "fusion"]


def _chat(c, session, query):
    r = c.post(f"/api/sessions/{session}/chat", json={"query": query})
    assert r.status_code == 200
    return [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]


def test_chat_streams_weknora_stages_with_citations(as_user):
    c = as_user("manager")
    sid = c.post("/api/sessions", json={"mode": "hybrid_graph"}).json()["id"]
    events = _chat(c, sid, "How did VitalLink fix the telemetry dropouts at night?")
    stages = [e["stage"] for e in events if e["type"] == "stage"]
    assert stages == ["load_history", "query_understand", "vector_search", "keyword_search", "entity_search", "fusion",
                      "chunk_rerank", "chunk_merge", "filter_top_k"]
    refs = next(e for e in events if e["type"] == "references")["references"]
    done = events[-1]
    assert done["type"] == "done" and "[" in done["answer"]
    assert "vitallink-04-field-report-telemetry-fix.docx" in {r["document"] for r in refs}
    # follow-up question gets the previous question as context
    events = _chat(c, sid, "Who did it?")
    qu = next(e for e in events if e.get("stage") == "query_understand")
    assert "follow-up" in qu["detail"]
    s = c.get(f"/api/sessions/{sid}").json()
    assert [m["role"] for m in s["messages"]] == ["user", "assistant", "user", "assistant"]
    fork = c.post(f"/api/sessions/{sid}/fork", json={"message_id": s["messages"][1]["id"]}).json()
    assert len(c.get(f"/api/sessions/{fork['id']}").json()["messages"]) == 2


def test_chat_declines_without_evidence(as_user):
    c = as_user("manager")
    sid = c.post("/api/sessions", json={"mode": "hybrid"}).json()["id"]
    done = _chat(c, sid, "What is the boiling point of tungsten on Jupiter?")[-1]
    assert "do not" in done["answer"]


def test_faq_entry_answers_directly(as_user):
    c = as_user("manager")
    faq = kb_id("Hub FAQ")
    r = c.post(f"/api/kbs/{faq}/faq", json={"question": "Where is the hub's 3D printer kept?",
                                             "answer": "In the maker lab, bay 2 (SAMPLE).", "source": "SAMPLE"})
    assert r.status_code == 200
    sid = c.post("/api/sessions", json={"kb_ids": [faq], "mode": "hybrid"}).json()["id"]
    done = _chat(c, sid, "Where is the hub's 3D printer kept?")[-1]
    assert "bay 2" in done["answer"]
    assert c.post(f"/api/kbs/{kb_id('Programme library')}/faq", json={"question": "abcde?", "answer": "x"}).status_code == 422


def test_graph_explorer_is_scoped(as_user):
    m = as_user("manager")
    ov = m.get("/api/graph/overview").json()
    assert ov["stats"]["facts"] > 0 and ov["top_entities"]
    ent = m.get("/api/graph/entities", params={"q": "Northbank"}).json()["entities"]
    assert ent
    page = m.get(f"/api/graph/entities/{ent[0]['id']}").json()
    assert page["passages"]
    sub = m.get("/api/graph/subgraph", params={"entity_id": ent[0]["id"]}).json()
    assert sub["nodes"]
    private = db.scalar("SELECT e.id::text FROM entities e JOIN knowledge_bases kb ON kb.id = e.kb_id "
                        "WHERE kb.name = 'PayKirana private notes' LIMIT 1")
    if private:
        assert as_user("founder").get(f"/api/graph/entities/{private}").status_code == 404


def test_demo_accounts_are_protected_and_audit_chain_holds(as_user):
    a = as_user("admin")
    users = a.get("/api/admin/users").json()["users"]
    founder = next(u for u in users if u["username"] == "founder")
    assert a.patch(f"/api/admin/users/{founder['id']}", json={"disabled": True}).status_code == 409
    assert as_user("manager").get("/api/admin/users").status_code == 403
    r = a.post("/api/admin/users", json={"username": "newbie", "display_name": "New", "role": "viewer",
                                         "password": "long-enough-pw"})
    assert r.status_code == 200
    assert a.patch(f"/api/admin/users/{r.json()['id']}", json={"role": "editor"}).status_code == 200
    chain = a.get("/api/admin/audit").json()["chain"]
    assert chain["ok"] and chain["entries"] > 5
    assert audit.verify()["ok"]


def test_settings_api_validates(as_user):
    a = as_user("admin")
    assert a.put("/api/admin/settings", json={"retrieval": {"rrf_k": 40}}).json()["retrieval"]["rrf_k"] == 40
    assert a.put("/api/admin/settings", json={"retrieval": {"ppr_damping": 9}}).status_code == 422
    a.put("/api/admin/settings", json={"retrieval": {"rrf_k": 60}})


def test_api_keys_read_scope(client, as_user):
    c = as_user("founder")
    key = c.post("/api/keys", json={"name": "script", "scope": "read"}).json()["key"]
    from fastapi.testclient import TestClient

    from sentinel.main import app

    bare = TestClient(app)
    r = bare.post("/api/v1/search", headers={"X-API-Key": key}, json={"query": "AgroSense pilot farms", "mode": "keyword"})
    assert r.status_code == 200 and r.json()["results"]
    assert bare.post("/api/kbs", headers={"X-API-Key": key}, json={"name": "nope"}).status_code == 403
    assert bare.get("/api/kbs", headers={"X-API-Key": "soe_wrong"}).status_code == 401


def test_leak_test_finds_no_leaks(database):
    out = evaluate.leak_test()
    assert out["checks"] > 400 and out["leaks"] == 0, out["examples"]
