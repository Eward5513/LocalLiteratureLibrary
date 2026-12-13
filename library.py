"""LocalLiteratureLibrary command-line interface."""
import argparse
import json
import sys

from literature import catalog, index, model, papers, search


def parser():
    cli = argparse.ArgumentParser(description="离线 PDF 文献索引与检索")
    commands = cli.add_subparsers(dest="action", required=True)
    for name, description in {
        "init": "配置原文目录", "prepare-model": "显式下载并校验 CPU 模型",
        "update": "增量更新索引", "status": "查看最近更新和覆盖率",
        "search": "检索论文", "similar": "按 ID 或路径查找相似论文",
        "export-catalog": "仅导出已获授权的公开字段",
    }.items():
        sub = commands.add_parser(name, help=description)
        sub.add_argument("--json", action="store_true", help="输出 JSON")
        if name == "init":
            sub.add_argument("--papers-dir", required=True)
        if name == "update":
            sub.add_argument("--verify", action="store_true", help="重新核验全部 SHA-256")
            sub.add_argument("--rebuild", action="store_true", help="重新解析全部内容")
        if name == "search":
            sub.add_argument("--mode", choices=["keyword", "semantic", "hybrid"], default="hybrid")
        if name in ("search", "similar"):
            sub.add_argument("query")
            sub.add_argument("--top-k", type=int, default=10)
        if name == "export-catalog":
            sub.add_argument("--approved-list", required=True)
    return cli


def run(args):
    match args.action:
        case "init":
            return papers.initialize(args.papers_dir)
        case "prepare-model":
            model.prepare()
            return dict(model=model.VERSION, model_ready=True)
        case "status":
            return index.status(papers.directory())
        case "update":
            return index.update(papers.directory(), args.rebuild, args.verify)
        case "search" | "similar":
            similar = args.action == "similar"
            return search.retrieve(papers.directory(), args.query, "semantic" if similar else args.mode,
                                   args.top_k, similar)
        case "export-catalog":
            return catalog.export(papers.directory(), args.approved_list)


def display(result):
    if "results" not in result:
        for key, value in result.items():
            print(f"{key}: {value}")
        return
    print(result["mode"], result["ranking"])
    for warning in result["warnings"]:
        print("提示", warning)
    if not result["results"]:
        print("无匹配论文")
    for item in result["results"]:
        title = item["title"]
        source = item["sources"]["title"]
        print(f"\n{item['rank']}. {title} [{source}] RRF={item['score']}")
        print(item["paper_id"])
        print(" | ".join(item[k] for k in ("authors", "year", "venue", "doi", "arxiv") if item[k]))
        print(*item["paths"], sep="\n")
        for hit in item["evidence"]:
            print(f"PDF p.{hit['page']} {hit['ranks']}  {hit['text']}")


def main():
    args = parser().parse_args()
    try:
        result = run(args)
    except Exception as exc:
        error = {"error": str(exc)}
        if args.action == "status":
            error["model_ready"] = model.ready()
        if args.json:
            print(json.dumps(error, ensure_ascii=False))
        else:
            print(f"错误：{exc}", file=sys.stderr)
            if args.action == "status":
                print("model_ready:", error["model_ready"], file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        display(result)
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    papers.pymupdf.set_messages(stream=sys.stderr)
    sys.exit(main())
