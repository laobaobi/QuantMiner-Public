"""CPU inference for the pinned four-layer BAAI/bge-small-zh-v1.5 encoder.

Single sequences avoid padding and attention masks. Never load foreign model code.
"""

from functools import lru_cache

import numpy as np
from safetensors.numpy import load_file
from scipy.special import erf, softmax
from tokenizers import Tokenizer

from quantminer.runtime import HOME, sha

NAME = "bge-small-zh-v1.5"
ROOT = HOME / "models" / NAME


def layer_norm(x, w, k):
    centered = x - x.mean(axis=1, keepdims=True)
    norm = centered / np.sqrt(np.square(centered).mean(axis=1, keepdims=True) + 1e-12)
    return norm * w[k + ".weight"] + w[k + ".bias"]


@lru_cache(maxsize=1)
def weights():
    file = ROOT / "model.safetensors"
    if sha(file) != "354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026":
        raise ValueError("检索模型摘要不匹配")
    tokenizer = ROOT / "tokenizer.json"
    if sha(tokenizer) != "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26":
        raise ValueError("检索分词器摘要不匹配")
    tok = Tokenizer.from_file(str(tokenizer))
    tok.enable_truncation(max_length=512)
    return load_file(file), tok


def encode(text, query=False):
    w, tok = weights()
    if query:
        text = "为这个句子生成表示以用于检索相关文章：" + text
    indices = tok.encode(text).ids
    n = len(indices)
    x = (
        w["embeddings.word_embeddings.weight"][indices]
        + w["embeddings.position_embeddings.weight"][:n]
        + w["embeddings.token_type_embeddings.weight"][0]
    )
    x = layer_norm(x, w, "embeddings.LayerNorm")

    def linear(h, key):
        return h @ w[key + ".weight"].T + w[key + ".bias"]

    for i in range(4):
        layer = f"encoder.layer.{i}."
        q, k, v = (
            linear(x, layer + "attention.self." + s).reshape(n, 8, 64).transpose(1, 0, 2)
            for s in ("query", "key", "value")
        )
        scores = softmax((q @ k.transpose(0, 2, 1)) / 8, axis=-1)
        heads = (scores @ v).transpose(1, 0, 2).reshape(n, 512)
        x = layer_norm(
            x + linear(heads, layer + "attention.output.dense"),
            w,
            layer + "attention.output.LayerNorm",
        )
        h = linear(x, layer + "intermediate.dense")
        h = 0.5 * h * (1 + erf(h / np.float32(np.sqrt(2))))
        x = layer_norm(x + linear(h, layer + "output.dense"), w, layer + "output.LayerNorm")
    return (x[0] / np.linalg.norm(x[0])).astype("<f4")
