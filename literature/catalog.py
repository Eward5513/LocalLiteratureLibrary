"""Opt-in publication of reviewed bibliographic values only."""
import hashlib
import json

from . import index, model

FIELDS = {"title", "authors", "year", "venue", "doi", "arxiv"}


def export(root, approved_list):
    path = (model.ROOT / approved_list).resolve(strict=True)
    if not path.is_relative_to(model.ROOT / "local"):
        raise ValueError("请将授权清单放入项目的 local/ 目录")
    records = json.loads(path.read_text("utf-8-sig"))
    if not isinstance(records, list) or not records:
        raise ValueError("授权清单应为非空 JSON 数组")
    output = {}
    with index.connection() as db:
        index.freshness(db, root)
        for record in records:
            pid = record["paper_id"]
            fields = record["fields"]
            if record.get("public") is not True or not isinstance(fields, dict) or not fields:
                raise ValueError("每条记录必须明确授权公开并给出字段值")
            row = db.execute("SELECT meta FROM paper WHERE id=? AND status='ok'", (pid,)).fetchone()
            if not row:
                raise ValueError("授权 ID 未成功索引")
            meta = json.loads(row[0])
            if not fields.keys() <= FIELDS or any(not v or meta[k] != v for k, v in fields.items()):
                raise ValueError("字段不在白名单、缺失或与本地元数据不符")
            key = hashlib.sha256(("catalog:" + pid).encode()).hexdigest()
            if key in output:
                raise ValueError("重复授权 ID")
            output[key] = {"id": key, **fields}
    dest = model.ROOT / "catalog" / "entries"
    dest.mkdir(parents=True, exist_ok=True)
    for key, entry in output.items():
        (dest / f"{key}.json").write_text(json.dumps(entry, ensure_ascii=False, indent=2) + "\n",
                                          encoding="utf-8")
    return {"exported": len(output), "message": "仅写入本地目录，请逐条检查。"}
