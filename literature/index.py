"""SQLite snapshot: one transaction per complete scan."""
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone

from . import model, papers

DB = model.ROOT / "index" / "library.sqlite"
SCHEMA = 1
DDL = """
CREATE TABLE state(data TEXT);
CREATE TABLE paper(id TEXT PRIMARY KEY, status TEXT, meta TEXT, tokenizer TEXT);
CREATE TABLE path(name TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, paper TEXT);
CREATE INDEX path_paper ON path(paper);
CREATE TABLE chunk(id INTEGER PRIMARY KEY, paper TEXT, page INTEGER, pos INTEGER,
                   body TEXT, vector BLOB, UNIQUE(paper,page,pos));
CREATE VIRTUAL TABLE ft USING fts5(title,abstract,body);
CREATE TRIGGER clean AFTER DELETE ON chunk BEGIN
    DELETE FROM ft WHERE rowid=old.id;
END;
"""


def lexical(text):
    return re.sub(r"([\u3400-\u9fff])", r" \1 ", text)


@contextmanager
def connection(write=False):
    if write:
        DB.parent.mkdir(exist_ok=True)
    elif not DB.is_file():
        raise ValueError("尚无索引，请先 update")
    db = sqlite3.connect(DB.as_uri() + ("?mode=rwc" if write else "?mode=ro"), uri=True)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if not version and write and not db.execute("SELECT 1 FROM sqlite_master").fetchone():
            # executescript would implicitly commit the active transaction.
            statement = ""
            for line in DDL.splitlines(True):
                statement += line
                if sqlite3.complete_statement(statement):
                    db.execute(statement)
                    statement = ""
            db.execute(f"PRAGMA user_version={SCHEMA}")
        elif version != SCHEMA:
            raise ValueError("索引结构不兼容，请将 index 目录移到本地备份，再 update --rebuild")
        yield db
        if write:
            db.commit()
    finally:
        db.close()


def state(db):
    row = db.execute("SELECT data FROM state").fetchone()
    return json.loads(row[0]) if row else {}


def paths(db):
    return {r["name"]: (r["size"], r["mtime"], r["paper"]) for r in db.execute("SELECT * FROM path")}


def summary(db):
    data = state(db)
    total = db.execute("SELECT count(*) FROM path").fetchone()[0]
    unique = db.execute("SELECT count(*) FROM paper").fetchone()[0]
    usable = db.execute("SELECT count(*) FROM paper WHERE status='ok'").fetchone()[0]
    count, missing = db.execute("SELECT count(*), count(*)-count(vector) FROM chunk").fetchone()
    if data.get("model") != model.VERSION:
        missing = count
    failures = [dict(r) for r in db.execute(
        "SELECT name,status FROM path JOIN paper ON path.paper=paper.id WHERE status!='ok' ORDER BY name")]
    return dict(data, pdfs=total, unique=unique, indexed=usable, duplicates=total-unique,
                failed=unique-usable, failures=failures, chunks=count, pending_vectors=missing,
                text_coverage=round(usable / unique, 4) if unique else 0,
                vector_coverage=round(1 - missing / count, 4) if count else 0,
                model_ready=model.ready())


def ingest(db, pid, path, encoder):
    try:
        status, meta, rows = papers.parse(path, encoder.tokenizer if encoder else None)
    except Exception as exc:
        status, meta, rows = f"parse_error:{type(exc).__name__}", {}, []
    db.execute("INSERT OR REPLACE INTO paper VALUES(?,?,?,?)",
               (pid, status, json.dumps(meta), model.REV if encoder else "chars"))
    db.execute("DELETE FROM chunk WHERE paper=?", (pid,))
    for page, pos, body, abstract in rows:
        key = db.execute("INSERT INTO chunk(paper,page,pos,body) VALUES(?,?,?,?)",
                         (pid, page, pos, body)).lastrowid
        title = meta.get("title") if page == rows[0][0] and pos == 0 else None
        db.execute("INSERT INTO ft(rowid,title,abstract,body) VALUES(?,?,?,?)",
                   (key, lexical(title or ""), lexical(abstract), lexical(body)))


def fill(db, encoder):
    n = 0
    cursor = db.execute("SELECT id,body FROM chunk WHERE vector IS NULL ORDER BY id")
    while batch := cursor.fetchmany(8):
        vectors = encoder.encode([r["body"] for r in batch])
        db.executemany("UPDATE chunk SET vector=? WHERE id=?",
                       [(v.tobytes(), r["id"]) for v, r in zip(vectors, batch, strict=True)])
        n += len(batch)
    return n


def update(root, rebuild=False, verify=False):
    with connection(write=True) as db:
        previous = state(db)
        if previous and previous["root"] != str(root) and not rebuild:
            raise ValueError("原文根目录已变更，核对配置后执行 update --rebuild")
        if previous and previous["parser"] != papers.PARSER and not rebuild:
            raise ValueError("解析规则已变更，请 update --rebuild")
        before = paths(db)
        files = papers.snapshot(root)
        groups = defaultdict(list)
        changes = dict(added=0, changed=0, unchanged=0, removed=len(before.keys()-files.keys()))
        db.execute("DELETE FROM path")
        for name, attrs in sorted(files.items()):
            old = before.get(name)
            if not (verify or rebuild) and old and old[:2] == attrs:
                pid = old[2]
            else:
                pid = model.digest(root / name)
            changes["added" if not old else "unchanged" if pid == old[2] else "changed"] += 1
            groups[pid].append(name)
            db.execute("INSERT INTO path VALUES(?,?,?,?)", (name, *attrs, pid))

        db.execute("DELETE FROM chunk WHERE paper NOT IN (SELECT paper FROM path)")
        db.execute("DELETE FROM paper WHERE id NOT IN (SELECT paper FROM path)")
        if previous.get("model") != model.VERSION:
            db.execute("UPDATE chunk SET vector=NULL")
        encoder = None
        warning = None
        if model.ready():
            try:
                encoder = model.Encoder()
            except Exception as exc:
                warning = f"模型加载失败，仅更新关键词：{exc}"
        else:
            warning = "模型缺失或校验失败，仅更新关键词。运行 prepare-model 后再 update"
        parsed = 0
        for pid, names in groups.items():
            row = db.execute("SELECT status,tokenizer FROM paper WHERE id=?", (pid,)).fetchone()
            if rebuild or not row or row[0] != "ok" or (encoder and row[1] != model.REV):
                ingest(db, pid, root / names[0], encoder)
                parsed += 1

        encoded = 0
        if encoder:
            db.execute("SAVEPOINT vectors")
            try:
                encoded = fill(db, encoder)
            except Exception as exc:
                db.execute("ROLLBACK TO vectors")
                warning = f"本轮向量已回滚，关键词仍可用，请重试 update：{exc}"
            db.execute("RELEASE vectors")
        if files != papers.snapshot(root):
            raise ValueError("更新期间原文目录发生变化，本轮回滚，请重试")
        data = dict(root=str(root), parser=papers.PARSER, model=model.VERSION, dimension=model.DIM,
                    updated=datetime.now(timezone.utc).isoformat(), parsed=parsed, encoded=encoded,
                    last_warning=warning, **changes)
        db.execute("DELETE FROM state")
        db.execute("INSERT INTO state VALUES(?)", (json.dumps(data),))
        return summary(db)


def freshness(db, root):
    data = state(db)
    if not data or data["root"] != str(root) or data["parser"] != papers.PARSER:
        raise ValueError("配置或解析版本与索引不符，请 update --rebuild")
    if papers.snapshot(root) != {name: v[:2] for name, v in paths(db).items()}:
        raise ValueError("目录与索引不一致，请先 update")
    return data


def status(root):
    if not DB.exists():
        return dict(indexed=0, model_ready=model.ready(), message="尚无索引，请先 update")
    with connection() as db:
        result = summary(db)
        try:
            freshness(db, root)
        except (ValueError, OSError) as exc:
            result["stale"] = str(exc)
        return result
