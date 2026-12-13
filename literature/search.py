"""Read-only retrieval, chunk ranking and paper aggregation."""
import heapq
import json
import re
from collections import defaultdict
from pathlib import Path

import numpy as np

from . import index, model


def expression(query):
    # Only emit quoted tokens and our own operators, never raw MATCH syntax.
    terms = []
    for phrase, word in re.findall(r'"([^"]+)"|([^\W_]+)', query):
        tokens = re.findall(r"[^\W_]+", index.lexical(phrase or word))
        if tokens:
            terms.append('"' + " ".join(tokens) + '"')
    if len(terms) > 128:
        raise ValueError("关键词过多，请拆分查询")
    return " OR ".join(dict.fromkeys(terms))


def keywords(db, query):
    match = expression(query)
    if not match:
        return []
    return db.execute("""
        SELECT chunk.id, paper, bm25(ft,5,2,1) AS score
        FROM ft JOIN chunk ON chunk.id=ft.rowid
        WHERE ft MATCH ? ORDER BY score, chunk.id
    """, (match,))


def similar_vector(db, root, target):
    pid = target
    if not re.fullmatch("[0-9a-f]{64}", target):
        name = (root / target).resolve().relative_to(root).as_posix()
        row = db.execute("SELECT paper FROM path WHERE name=?", (name,)).fetchone()
        if not row:
            raise ValueError("指定路径未被索引")
        pid = row[0]
    rows = db.execute("SELECT vector FROM chunk WHERE paper=?", (pid,)).fetchall()
    if not rows or any(r[0] is None for r in rows):
        raise ValueError("未找到目标论文或向量不完整，请 update")
    vectors = np.frombuffer(b"".join(r[0] for r in rows), "<f4").reshape(-1, model.DIM)
    return pid, model.norm(vectors.mean(axis=0))


def semantic(db, vector, exclude, limit):
    cursor = db.execute("""
        SELECT id,paper,vector FROM chunk WHERE vector IS NOT NULL AND paper != ?
    """, (exclude,))

    def candidates():
        while batch := cursor.fetchmany(1024):
            matrix = np.frombuffer(b"".join(r[2] for r in batch), "<f4").reshape(-1, model.DIM)
            for row, score in zip(batch, matrix @ vector):
                yield row[0], row[1], float(score)

    return heapq.nsmallest(limit, candidates(), key=lambda x: (-x[2], x[0]))


def aggregate(db, root, channels, top):
    scores = defaultdict(float)
    paper = {}
    ranks = defaultdict(dict)
    for channel, hits in channels.items():
        seen = set()
        for rank, (key, pid, _) in enumerate(hits, 1):
            seen.add(pid)
            paper[key] = pid
            scores[key] += 1 / (60 + rank)
            ranks[key][channel] = rank
            if rank >= max(100, 20 * top) and len(seen) >= top:
                break
    results = {}
    for key in sorted(scores, key=lambda k: (-scores[k], k)):
        pid = paper[key]
        if pid not in results:
            if len(results) >= top:
                continue
            meta = json.loads(db.execute("SELECT meta FROM paper WHERE id=?", (pid,)).fetchone()[0])
            paths = [str(root / r[0]) for r in db.execute(
                "SELECT name FROM path WHERE paper=? ORDER BY name", (pid,))]
            if not meta["title"]:
                meta["title"] = Path(paths[0]).name
                meta["sources"]["title"] = "filename"
            results[pid] = dict(rank=len(results)+1, paper_id=pid, paths=paths, **meta,
                                score=round(scores[key], 8), evidence=[])
        evidence = results[pid]["evidence"]
        if len(evidence) < 2:
            page, pos, body = db.execute("SELECT page,pos,body FROM chunk WHERE id=?", (key,)).fetchone()
            evidence.append(dict(chunk_id=f"{pid}:{page}:{pos}", page=page, text=body,
                                 ranks=ranks[key]))
    return list(results.values())


def retrieve(root, query, mode, top, similar=False):
    if top <= 0 or not query.strip():
        raise ValueError("查询不能为空且 top-k 必须为正")
    warnings = []
    channels = {}
    with index.connection() as db:
        data = index.freshness(db, root)
        if db.execute("SELECT 1 FROM paper WHERE status!='ok' LIMIT 1").fetchone():
            warnings.append("部分 PDF 未解析成功，详见 status")
        if mode != "keyword":
            total, count = db.execute("SELECT count(*), count(vector) FROM chunk").fetchone()
            try:
                if data["model"] != model.VERSION or not count:
                    raise ValueError("缺少兼容向量，请 prepare-model 后 update")
                if similar:
                    pid, vector = similar_vector(db, root, query)
                else:
                    if not model.ready():
                        raise ValueError("模型缺失或校验失败，请 prepare-model")
                    pid, vector = "", model.Encoder().encode([query], query=True)[0]
                limit = max(100, 20 * top)
                available = db.execute(
                    "SELECT count(DISTINCT paper) FROM chunk WHERE vector IS NOT NULL AND paper!=?", (pid,)
                ).fetchone()[0]
                while True:
                    hits = semantic(db, vector, pid, limit)
                    if len(hits) < limit or len({hit[1] for hit in hits}) >= min(top, available):
                        break
                    limit *= 2  # A single long paper can dominate the first batch.
                channels["semantic"] = hits
                if count < total:
                    warnings.append(f"向量覆盖 {count}/{total}，请 update")
                warnings.append("语义结果按相似度排序，可能包含弱相关条目")
            except Exception as exc:
                if mode != "hybrid":
                    raise
                warnings.append(f"已降级为关键词检索：{exc}")
                mode = "keyword"
        if mode != "semantic":
            channels["keyword"] = keywords(db, query)
        results = aggregate(db, root, channels, top)
    return dict(mode=mode, ranking="RRF(k=60), best chunk per paper", warnings=warnings,
                results=results)
