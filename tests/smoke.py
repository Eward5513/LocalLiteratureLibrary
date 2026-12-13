"""Run from the root with python -m tests.smoke. No user config or index is touched."""
import contextlib
import io
import json
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import pymupdf

import library
from literature import index, model, papers


def cli(*args, error=False):
    output = io.StringIO()
    with patch.object(sys, "argv", ["library.py", *map(str, args), "--json"]), contextlib.redirect_stdout(output):
        code = library.main()
    assert code == int(error), output.getvalue()
    return json.loads(output.getvalue())


def pdf(path, *pages, title=None, locked=False):
    with pymupdf.open() as doc:
        for text in pages:
            doc.new_page().insert_text((50, 70), text)
        if title:
            doc.set_metadata({"title": title})
        options = dict(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="read") if locked else {}
        doc.save(path, **options)


def exercise(root):
    root.mkdir()
    cli("init", "--papers-dir", root)
    first = root / "示例 论文.PDF"
    copy = root / "copy.pdf"
    pdf(first, "Introduction.", "Low-rank attention matrices reduce transformer memory usage.",
        title="Efficient Transformers")
    shutil.copyfile(first, copy)
    pdf(root / "plants.pdf", "Plant roots absorb water from soil during drought.")
    pdf(root / "other.pdf", "Transformer neural networks use multi-head attention.")
    pdf(root / "blank.pdf", "")
    pdf(root / "locked.pdf", "Private.", locked=True)
    (root / "broken.pdf").write_bytes(b"broken")
    with patch.object(model, "MODEL", root.parent / "missing"):
        initial = cli("update")
        print("keyword", initial)
        assert [initial[k] for k in ("pdfs", "unique", "duplicates", "failed", "indexed")] == [7, 6, 1, 3, 3]
        assert initial["pending_vectors"] == 4
        hit = cli("search", '"low-rank attention"')
        assert hit["mode"] == "keyword" and hit["warnings"]
        paper = hit["results"][0]
        assert len(paper["paths"]) == 2 and paper["evidence"][0]["page"] == 2
        assert cli("search", '() "!!! - foo-bar"')["results"] == []
        cli("search", "abc", "--mode", "semantic", error=True)
    with patch.object(model, "ROOT", root.parent):
        approval = root.parent / "local" / "approved.json"
        approval.parent.mkdir()
        record = {"paper_id": paper["paper_id"], "public": True, "fields": {"paths": paper["paths"]}}
        approval.write_text(json.dumps([record]), encoding="utf-8")
        cli("export-catalog", "--approved-list", approval, error=True)
        record["fields"] = {"title": "Efficient Transformers"}
        approval.write_text(json.dumps([record]), encoding="utf-8")
        assert cli("export-catalog", "--approved-list", approval)["exported"] == 1
        entry = next((root.parent / "catalog" / "entries").glob("*.json"))
        assert set(json.loads(entry.read_text("utf-8"))) == {"id", "title"}
    if model.ready():
        actual = cli("update")
        print("backfill", actual)
        assert actual["encoded"] == 4 and actual["pending_vectors"] == 0
        for query, mode in [("植物根部如何从土壤吸收水分", "semantic"),
                            ("plant water uptake", "hybrid"), ("植物吸水", "hybrid")]:
            result = cli("search", query, "--mode", mode, "--top-k", "1")
            print(query, mode, result["results"][0]["title"])
            assert result["mode"] == mode and result["results"][0]["title"] == "plants.pdf"
        for target in (first, paper["paper_id"]):
            others = cli("similar", target)["results"]
            assert others and all(r["paper_id"] != paper["paper_id"] for r in others)
        long_text = "水分吸收与土壤 moisture experiments. " * 200
        encoder = model.Encoder()
        bounds = list(papers.chunks(long_text.strip(), encoder.tokenizer))
        assert len(bounds) > 1 and bounds[-1][1] == len(long_text.strip())
        assert encoder.encode([long_text[a:b] for a, b in bounds]).shape == (len(bounds), model.DIM)
    again = cli("update")
    assert again["encoded"] == 0 and again["parsed"] == again["failed"] and again["unchanged"] == 7
    copy.unlink()
    moved = root / "新 路径" / "renamed.pdf"
    moved.parent.mkdir()
    first.rename(moved)
    cli("search", "attention", error=True)
    assert cli("update", "--verify")["removed"] == 2
    hit = cli("search", "matrices", "--mode", "keyword")["results"][0]
    assert hit["paths"] == [str(moved.resolve())]
    pdf(moved, "Stellar astronomy and planets.")
    assert cli("update")["changed"] == 1
    assert not cli("search", "matrices", "--mode", "keyword")["results"]
    moved.unlink()
    assert cli("update", "--rebuild")["removed"] == 1
    assert not cli("search", "astronomy", "--mode", "keyword")["results"]
    previous = cli("status")["updated"]
    with patch.object(papers, "snapshot", side_effect=[{}, {"interrupted": ()}]):
        cli("update", error=True)
    assert cli("status")["updated"] == previous
    print("PASS")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder, patch("socket.socket.connect", side_effect=AssertionError("network")):
        base = Path(folder)
        with patch.object(index, "DB", base / "index" / "db.sqlite"), patch.object(papers, "CONFIG", base / "config.toml"):
            exercise(base / "模拟 papers")
