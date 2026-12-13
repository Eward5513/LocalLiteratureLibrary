"""Pinned CPU-only E5 encoder. Only prepare() uses the network."""
import hashlib
import shutil
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "models" / "e5-small"
NAME = "intfloat/multilingual-e5-small"
REV = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
HASHES = {
    "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
    "model.onnx": "ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665",
}
DIM = 384
VERSION = f"{NAME}@{REV}/onnx/mean-l2/{DIM}"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def ready():
    return all((MODEL / name).is_file() and digest(MODEL / name) == sha
               for name, sha in HASHES.items())


def prepare():
    MODEL.mkdir(parents=True, exist_ok=True)
    for name, sha in HASHES.items():
        dest = MODEL / name
        if dest.is_file() and digest(dest) == sha:
            continue
        url = f"https://huggingface.co/{NAME}/resolve/{REV}/onnx/{name}?download=true"
        with TemporaryDirectory(dir=MODEL) as directory:
            tmp = Path(directory) / name
            with urllib.request.urlopen(url, timeout=300) as source, tmp.open("wb") as out:
                shutil.copyfileobj(source, out, length=1024 * 1024)
            if digest(tmp) != sha:
                raise ValueError(f"{name} SHA-256 校验失败")
            tmp.replace(dest)
    Encoder().encode(["offline test"], query=True)


def norm(vector):
    length = np.linalg.norm(vector, axis=-1, keepdims=True)
    if not np.all(np.isfinite(length) & (length > 0)):
        raise ValueError("模型输出无效")
    return vector / length


class Encoder:
    def __init__(self):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.tokenizer = Tokenizer.from_file(str(MODEL / "tokenizer.json"))
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        self.session = ort.InferenceSession(str(MODEL / "model.onnx"), options,
                                            providers=["CPUExecutionProvider"])

    def encode(self, texts, query=False):
        prefix = "query: " if query else "passage: "
        encoded = self.tokenizer.encode_batch([prefix + t for t in texts])
        size = max(len(e.ids) for e in encoded)
        if size > 512:
            raise ValueError("超过 512 tokens，请缩短查询或调整分块后重建")
        ids = np.full((len(texts), size), self.tokenizer.token_to_id("<pad>"), np.int64)
        mask = np.zeros_like(ids)
        for i, item in enumerate(encoded):
            ids[i, :len(item.ids)] = item.ids
            mask[i, :len(item.ids)] = 1
        inputs = {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
        hidden = self.session.run(None, {v.name: inputs[v.name] for v in self.session.get_inputs()})[0]
        pooled = (hidden * mask[..., None].astype(np.float32)).sum(1) / mask.sum(1, keepdims=True)
        if pooled.shape != (len(texts), DIM):
            raise ValueError("模型维度不匹配")
        return norm(pooled).astype("<f4")
