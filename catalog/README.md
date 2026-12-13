# 公开书目

初始目录为空。GitHub 上的 Agent 可在 entries/ 搜索授权公开的 UTF-8 JSON 文件，例如按题名、作者或 DOI 检索，再打开命中文件核对。这里没有全文、语义索引或本地路径，查不到不代表本地没有该文献。

每篇一份 entries/<id>.json。id 为对固定前缀 catalog: 加本地内容 ID 再做 SHA-256 得到的稳定标识。除 id 外仅允许 title、authors、year、venue、doi、arxiv 字符串，缺失字段省略。样例中的内容为虚构。

```json
{"id":"<公开标识>","title":"A Fictional Study of Example Libraries","year":"2025"}
```

只可为用户已逐条核实为公开出版物且明确批准的记录及字段创建授权清单。排除未发表、审稿中、内部、保密或无法确认的资料。程序只复核授权值与提取结果是否一致，无法判断出版或保密状态。清单放入忽略的 local/approved.json，格式如下。

```json
[
  {
    "paper_id": "<从本地检索取得的完整 SHA-256>",
    "public": true,
    "fields": {"title": "A Fictional Study of Example Libraries", "year": "2025"}
  }
]
```

在项目根目录执行 `python library.py export-catalog --approved-list local/approved.json`。命令只生成或替换所列条目，不清理以前的条目。审查每个文件，另行获得提交与推送授权。禁止加入文件名回退、路径、原文、摘要、笔记、个人标签、阅读状态或向量。
