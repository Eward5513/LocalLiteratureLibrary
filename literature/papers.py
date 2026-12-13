"""Read-only discovery and page-local extraction."""
import json
import re
import stat
import tomllib
from pathlib import Path

import pymupdf

from .model import ROOT

CONFIG = ROOT / "config.toml"
LIMIT, OVERLAP = 384, 48
PARSER = f"pdf-v1/{pymupdf.VersionBind}/{LIMIT}/{OVERLAP}"


def directory(value=None):
    if value is None:
        if not CONFIG.exists():
            raise ValueError("尚未配置原文目录，请先执行 init --papers-dir 指定外部目录")
        value = tomllib.loads(CONFIG.read_text("utf-8-sig")).get("papers_dir")
    if not isinstance(value, str) or not value.strip():
        raise ValueError("papers_dir 不能为空")
    root = (ROOT / Path(value).expanduser()).resolve(strict=True)
    if not root.is_dir() or root.is_relative_to(ROOT) or ROOT.is_relative_to(root):
        raise ValueError("原文目录须与仓库分离，且不能互相包含")
    return root


def initialize(value):
    root = directory(value)
    with CONFIG.open("x", encoding="utf-8") as stream:
        stream.write("papers_dir = " + json.dumps(str(root), ensure_ascii=False) + "\n")
    return {"papers_dir": str(root)}


def snapshot(root):
    paths = {}

    def visit(folder):
        for path in folder.iterdir():
            st = path.lstat()
            if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
                continue  # Includes Windows junctions and other reparse points.
            if stat.S_ISDIR(st.st_mode):
                visit(path)
            elif stat.S_ISREG(st.st_mode) and path.suffix.casefold() == ".pdf":
                if not path.resolve(strict=True).is_relative_to(root):
                    raise ValueError("扫描发现越界路径")
                paths[path.relative_to(root).as_posix()] = (st.st_size, st.st_mtime_ns)

    visit(root)
    return paths


def clean(text):
    text = re.sub(r"(?<=[a-z])-\s*\n\s*(?=[a-z])", "", text)
    return " ".join(text.replace("\x00", " ").split())


def metadata(info, first):
    result = dict.fromkeys(("title", "authors", "year", "venue", "doi", "arxiv"))
    sources = {}
    for key, field in (("title", "title"), ("author", "authors")):
        val = clean(info.get(key) or "")
        if val and len(val) <= 400 and not re.search(
            r"(?i)^(untitled|anonymous|unknown|user|microsoft word|administrator|无标题)|[/\\]|\.pdf$|\.docx?$", val
        ):
            result[field] = val
            sources[field] = "pdf_metadata"
    for field, pattern in {
        "doi": r"(?:doi\s*:\s*|doi\.org/)(10\.\d{4,9}/[^\s]+)",
        "arxiv": r"arXiv:\s*(\d{4}\.\d{4,5}(?:v\d+)?)",
        "year": r"(?:published(?: online)?|copyright|©)\s*[: ]?\s*((?:19|20)\d{2})\b",
        "venue": r"(?:^|\n)(?:venue|journal|conference):[ \t]*([^\n]{2,150})",
        "title": r"(?:^|\n)title:[ \t]*([^\n]{3,300})",
        "authors": r"(?:^|\n)authors?:[ \t]*([^\n]{2,300})",
    }.items():
        match = re.search(pattern, first[:2500], re.I)
        if match and not result[field]:
            result[field] = match[1].strip().rstrip(".,;")
            sources[field] = "page_1"
    result["sources"] = sources
    return result


def chunks(text, tokenizer):
    if not text:
        return
    if tokenizer is None:
        # Without model assets use short character windows until vector backfill.
        for start in range(0, len(text), LIMIT - OVERLAP):
            yield start, min(start + LIMIT, len(text))
            if start + LIMIT >= len(text):
                return
    else:
        offsets = tokenizer.encode(text, add_special_tokens=False).offsets
        for start in range(0, len(offsets), LIMIT - OVERLAP):
            end = min(start + LIMIT, len(offsets))
            yield offsets[start][0], offsets[end - 1][1]
            if end == len(offsets):
                return


def parse(path, tokenizer):
    with pymupdf.open(path, filetype="pdf") as doc:
        if doc.needs_pass:
            return "encrypted", {}, []
        if not doc.is_pdf or not doc.page_count:
            return "damaged", {}, []
        pages = [p.get_text(sort=True) for p in doc]
        meta = metadata(doc.metadata or {}, pages[0])
    rows = []
    for page, raw in enumerate(pages, 1):
        text = clean(raw)
        if not re.search(r"\w", text):
            continue
        abstract = None
        if page <= 2:
            abstract = re.search(
                r"(?:^|\s)(?:abstract|摘要)\s*[:.—-]?\s*(.{12,1800}?)(?=\s(?:keywords|introduction|引言|关键词)\b|$)",
                text, re.I)
        for pos, (start, end) in enumerate(chunks(text, tokenizer)):
            summary = text[max(start, abstract.start(1)):min(end, abstract.end(1))] if abstract else ""
            rows.append((page, pos, text[start:end], summary))
    return ("ok" if rows else "no_text"), meta, rows
