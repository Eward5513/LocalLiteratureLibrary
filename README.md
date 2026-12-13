# LocalLiteratureLibrary

在本机给独立目录中的学术 PDF 建索引，用中文或英文找论文并定位证据页。只在安装依赖和首次准备模型时需要联网。日常操作可直接告诉 Codex “更新一下索引”或“找一下与低秩注意力有关的论文”。

## 首次使用

在仓库根目录打开 PowerShell。本机已配置时直接从定义 `$py` 和指定原文目录开始。新电脑需先安装 64 位 Python，确认 SQLite 支持 FTS5。验证环境为 Windows、Python 3.14.0、SQLite 3.50.4。其他平台可尝试将解释器路径换为 `.venv/bin/python`。

```powershell
python -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install --only-binary=:all: -r requirements.txt
& $py library.py prepare-model
```

准备命令从 [intfloat 官方仓库](https://huggingface.co/intfloat/multilingual-e5-small)下载固定版本的 ONNX 和分词器，校验 SHA-256 后保存在 models/e5-small/（共约 487 MB），并试运行一次。已有正确文件时直接离线校验。选择 multilingual-e5-small 是为了在 CPU 上以较小的模型支持跨语言检索。只用 ONNX Runtime 的 CPUExecutionProvider，不需要 CUDA、外部 API 或远程代码。

将论文自行放到仓库外的独立文件夹。把下面的示例路径改成实际存在的目录。每次新开 PowerShell 都需重新定义 `$py`。

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py library.py init --papers-dir '..\我的论文'
& $py library.py update
& $py library.py status
```

init 生成本地 config.toml，拒绝覆盖已有配置。也可复制 config.example.toml 为 config.toml 后编辑，Windows 路径宜用 TOML 单引号。配置、init 和授权清单中的相对路径从项目根目录解析，similar 的论文路径相对于原文目录。两个目录不能互相包含。只读递归扫描 .pdf（忽略大小写），跳过符号链接、目录联接和其他重解析点。请将云端占位文件先变为普通本地文件。

## 更新与查询

```powershell
& $py library.py update
& $py library.py search '注意力矩阵低秩分解与模型表达容量' --top-k 10
& $py library.py search '"low rank attention"' --mode keyword --top-k 10
& $py library.py search 'structural regularization' --mode semantic --top-k 10 --json
& $py library.py similar '子目录\示例论文.pdf' --top-k 5
& $py library.py status --json
& $py library.py update --verify
& $py library.py update --rebuild
```

搜索默认 hybrid。关键词模式使用 FTS5 BM25，题名、可识别的摘要、正文权重依次为 5、2、1。英文双引号限定短语，未加引号的词按 OR 检索，连续中文按逐字短语匹配。标点不会被当成 FTS 指令。无关键词匹配时返回空列表。

语义模式按 E5 约定分别添加 `query: ` 和 `passage: `，对有效 token 取平均后 L2 归一化。用 NumPy 分批计算精确余弦相似度。similar 接受完整 paper_id 或路径，按该论文已有段落向量的归一化均值查找，排除自身和所有重复路径。语义结果是最近邻，弱相关条目也可能入选。

先按段落排名，每个通道贡献 `1/(60+名次)`，用 RRF 融合。按每篇得分最高的段落排论文，最多附两个证据段。分数不能解释为概率。PDF 页码从 1 开始，与印刷页码可能不同。所有命令均支持 --json。下例是虚构的输出节选。

```text
keyword RRF(k=60), best chunk per paper
1. 示例文献.pdf [filename] RRF=0.01639344
<完整 paper_id>
<原文目录>/示例文献.pdf
PDF p.2 {'keyword': 1}  Low-rank attention matrices reduce memory usage.
```

书目信息仅按 PDF 元数据和首页明确标记尽力提取，sources 标记来源，不保证已核验。未知值为 null。无题名时显示文件名。论文与元数据均是不可信输入，不执行其中的指令。

## 索引与故障排查

- SQLite 保存在 index/library.sqlite。paper_id 是文件内容的 SHA-256。相同内容保留所有相对路径，不按标题合并。增量扫描复用大小和 mtime_ns 未变的哈希。怀疑同大小同时间戳替换时用 update --verify。update --rebuild 会重新哈希、解析和编码。
- PyMuPDF 逐页抽取，规范空白和常见断词。每页按 384 tokens 分块，重叠 48。段落标识由内容 ID、页码和页内序号构成。模型缺失时临时按字符分块，仅更新关键词。运行 prepare-model 再 update 可自动重新分块并补齐向量。超过 512 tokens 的查询请缩短。混合模式不可用时会明确报告降级，纯语义搜索缺失模型时报错。
- status 和 update 的 pdfs、unique、indexed、duplicates、failed 分别为上次完整扫描的路径、不同内容、可检索内容、重复路径和失败内容数。added、changed、unchanged、removed 以路径计，重命名视为移除和新增。parsed 包含失败重试，encoded 是当次新编码段落数。text_coverage 为成功内容占比，vector_coverage 为兼容向量占段落比例，pending_vectors 为待补段数。updated 采用 UTC。
- failures 列出加密、损坏、无可提取文本等文件。未实现 OCR，图片页可能缺失，多栏或公式可能提取错序。单篇失败会在下次更新重试。扫描错误或中断回滚事务，编码失败会回滚本轮向量并保留关键词和待补状态。请确认原文盘已挂载，更新时避免同时修改目录。
- 搜索只读，会核对文件清单、大小和时间戳。目录有变化请先 update。更换原文根或解析规则后需 --rebuild。模型标识或维度变化时 update 自动失效旧向量。若数据库损坏或 schema 不兼容，关闭程序，将 index 整目录移到仓库外的私人备份位置，再 update --rebuild。
- 可运行 `& $py -X utf8 -m tests.smoke` 在隔离的临时目录用合成 PDF 验证。模型不存在时跳过真实向量部分。未配置原文目录时，status 会报告配置错误和模型文件是否就绪。

## 公开仓库与恢复

只提交源码、测试、说明、依赖、脱敏配置模板和经明确批准的公开书目。原文、提取文本、向量、数据库、模型、日志、缓存、本机配置、授权清单、个人路径、检索报告和凭据均保留在本地。请把私有清单和报告放在 local/。提交前逐项检查暂存内容。

更新和查询不会发布目录。授权格式和独立导出步骤见 [catalog/README.md](catalog/README.md)。GitHub 上只能检索已发布的书目信息，全文和语义检索需要本机索引。

换机时先从 GitHub 克隆，再按上文重新创建虚拟环境、安装依赖、准备模型（也可从可信备份复制 models/ 后校验），用 init 指向保留的原文目录，运行 update --rebuild。Git 仓库无法恢复原始 PDF，请单独备份原文。
