"""Optional, local-only CPU encoder. Model files are provisioned by the operator, never fetched."""
from functools import lru_cache
import hashlib
import os
from pathlib import Path

MODEL = "Xenova/bge-small-zh-v1.5@75c43b069aac4d136ba6bc1122f995fedcfd2781"
DIM = 512
SPLIT = "review-card-v1"
FILES = {
    "model_quantized.onnx": (24010842, "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc"),
    "tokenizer.json": (439125, "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26"),
}


def _checked(path, spec):
    if path.stat().st_size != spec[0]:
        raise ValueError("向量资源大小不匹配")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != spec[1]:
        raise ValueError("向量资源版本不匹配")
    return data


class Encoder:
    def __init__(self, root):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        model, vocab = [_checked(root / name, spec) for name, spec in FILES.items()]
        self.np = np
        self.tokenizer = Tokenizer.from_str(vocab.decode("utf8"))
        self.tokenizer.enable_truncation(max_length=256)
        self.tokenizer.enable_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        self.session = ort.InferenceSession(model, sess_options=options, providers=["CPUExecutionProvider"])

    def encode(self, texts):
        np = self.np
        encoded = self.tokenizer.encode_batch(list(texts))
        data = {key: np.asarray([getattr(row, attr) for row in encoded], dtype=np.int64)
                for key, attr in (("input_ids","ids"), ("attention_mask","attention_mask"),
                                  ("token_type_ids","type_ids"))}
        vectors = self.session.run(["last_hidden_state"], data)[0][:, 0, :]
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        if vectors.shape != (len(texts), DIM) or not np.isfinite(norms).all() or (norms <= 0).any():
            raise ValueError("向量无效")
        return vectors / norms


@lru_cache(maxsize=1)
def _load(root, stamps):
    return Encoder(root)


def _encoder():
    root = Path(os.environ["WORKBENCH_EMBEDDING_DIR"]).resolve(strict=True)
    stamps = tuple((stat.st_size, stat.st_mtime_ns) for stat in ((root/name).stat() for name in FILES))
    return _load(root, stamps)


@lru_cache(maxsize=4)
def _index(encoder, signature, texts):
    # Only reviewed public texts get cached. A different catalog or model uses a separate key.
    return encoder.np.concatenate([encoder.encode(texts[i:i+16]) for i in range(0, len(texts), 16)])


def scores(query, documents):
    encoder = _encoder()
    signature = (MODEL, DIM, SPLIT, tuple((r["id"],r["version"]) for r in documents))
    matrix = _index(encoder, signature, tuple(r["text"] for r in documents))
    vector = encoder.encode(["为这个句子生成表示以用于检索相关文章：" + query])[0]
    return {row["id"]:float(score) for row, score in zip(documents, matrix @ vector)}
