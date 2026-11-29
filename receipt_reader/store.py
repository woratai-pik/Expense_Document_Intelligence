"""SQLite: เก็บค่า AI/ระบบอ่าน แยกจากค่าที่คนแก้ + Audit log แบบเพิ่มต่อท้ายเท่านั้น ไฟล์ต้นฉบับไม่ถูกแก้"""
import sqlite3, hashlib, json, shutil, os, time

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents(id INTEGER PRIMARY KEY, file_uri TEXT, sha256 TEXT UNIQUE, uploaded_at TEXT, lane TEXT,
  status TEXT DEFAULT 'system_verified', raw_text TEXT);
CREATE TABLE IF NOT EXISTS field_values(id INTEGER PRIMARY KEY, document_id INT, field TEXT, ai_value TEXT, source TEXT,
  confidence REAL, final_value TEXT, edited_by TEXT, edited_at TEXT);
CREATE TABLE IF NOT EXISTS line_items(id INTEGER PRIMARY KEY, document_id INT, line_no INT, description TEXT, qty TEXT, unit_price TEXT, line_amount TEXT);
CREATE TABLE IF NOT EXISTS validation_results(id INTEGER PRIMARY KEY, document_id INT, rule TEXT, ok INT, message TEXT);
CREATE TABLE IF NOT EXISTS audit_logs(id INTEGER PRIMARY KEY, ts TEXT, user TEXT, entity TEXT, entity_id INT, action TEXT, old_value TEXT, new_value TEXT);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_logs BEGIN SELECT RAISE(ABORT,'audit_logs is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_logs BEGIN SELECT RAISE(ABORT,'audit_logs is append-only'); END;
"""


def connect(db="receipts.db"):
    c = sqlite3.connect(db); c.row_factory = sqlite3.Row; c.executescript(SCHEMA); return c


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def audit(c, user, entity, eid, action, old=None, new=None):
    c.execute("INSERT INTO audit_logs(ts,user,entity,entity_id,action,old_value,new_value) VALUES(?,?,?,?,?,?,?)",
              (time.strftime("%Y-%m-%dT%H:%M:%S"), user, entity, eid, action, old, new))


def is_duplicate(c, digest):
    return c.execute("SELECT id FROM documents WHERE sha256=?", (digest,)).fetchone()


def save(c, path, digest, text, ex, val, fconf, store_dir="originals", user="system"):
    os.makedirs(store_dir, exist_ok=True)
    dst = os.path.join(store_dir, digest[:16] + os.path.splitext(path)[1])
    shutil.copy2(path, dst)  # เก็บต้นฉบับไม่แก้ไข
    cur = c.execute("INSERT INTO documents(file_uri,sha256,uploaded_at,lane,raw_text) VALUES(?,?,datetime('now'),?,?)",
                    (dst, digest, val["lane"], text))
    did = cur.lastrowid
    for k, v in ex["fields"].items():
        c.execute("INSERT INTO field_values(document_id,field,ai_value,source,confidence,final_value) VALUES(?,?,?,?,?,NULL)",
                  (did, k, str(v["value"]), v.get("source", "D"), fconf.get(k)))
    for i, it in enumerate(ex["line_items"], 1):
        c.execute("INSERT INTO line_items(document_id,line_no,description,qty,unit_price,line_amount) VALUES(?,?,?,?,?,?)",
                  (did, i, it["description"], it["qty"], it["unit_price"], it["line_amount"]))
    for r in val["results"]:
        c.execute("INSERT INTO validation_results(document_id,rule,ok,message) VALUES(?,?,?,?)", (did, r["rule"], int(r["ok"]), r["message"]))
    audit(c, user, "document", did, "ingest", None, json.dumps({"lane": val["lane"]}))
    c.commit(); return did


def correct(c, doc_id, field, new_value, user):
    row = c.execute("SELECT id, ai_value, final_value FROM field_values WHERE document_id=? AND field=?", (doc_id, field)).fetchone()
    if row is None:
        c.execute("INSERT INTO field_values(document_id,field,ai_value,source,final_value,edited_by,edited_at) VALUES(?,?,NULL,'U',?,?,datetime('now'))",
                  (doc_id, field, new_value, user)); old = None
    else:
        old = row["final_value"] or row["ai_value"]
        c.execute("UPDATE field_values SET final_value=?, edited_by=?, edited_at=datetime('now') WHERE id=?", (new_value, user, row["id"]))
    audit(c, user, "field_values", doc_id, f"correct:{field}", old, new_value); c.commit()


def certify(c, doc_id, user):
    c.execute("UPDATE documents SET status='accountant_certified' WHERE id=?", (doc_id,))
    audit(c, user, "document", doc_id, "certify"); c.commit()
