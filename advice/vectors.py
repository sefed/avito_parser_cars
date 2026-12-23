"""Optional local embedding cache. BM25 evidence gates vector reranking."""
import argparse
import hashlib
import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import ollama
from .retrieval import load_reference, reference_text

CACHE = Path(__file__).resolve().parents[1] / "output" / "advice-vectors.json"


def fingerprint(reference):
    return hashlib.sha256(json.dumps(reference, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def embed(texts):
    ollama.require_local(ollama.EMBED_MODEL)
    result = ollama.request("/api/embed", {"model": ollama.EMBED_MODEL, "input": texts,
                                          "truncate": False})
    vectors = result.get("embeddings")
    if not isinstance(vectors, list) or len(vectors) != len(texts):
        raise ollama.InvalidResponse()
    return [unit(vector) for vector in vectors]


def unit(vector):
    if not isinstance(vector, list) or not vector or any(
        not isinstance(value, (int, float)) or not math.isfinite(value) for value in vector
    ):
        raise ollama.InvalidResponse()
    norm = math.hypot(*vector)
    if not norm or not math.isfinite(norm):
        raise ollama.InvalidResponse()
    return [value / norm for value in vector]


def update(reference=None, path=CACHE):
    reference = reference if reference is not None else load_reference()
    records = reference["records"]
    vectors = embed([reference_text(record) for record in records])
    payload = {"model": ollama.EMBED_MODEL, "reference": fingerprint(reference),
               "vectors": dict(zip((record["id"] for record in records), vectors))}
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
        json.dump(payload, stream)
    try:
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def rank(reference, candidates, query, vectors=None):
    cache = vectors if vectors is not None else json.loads(CACHE.read_text(encoding="utf-8"))
    if (not isinstance(cache, dict) or cache.get("model") != ollama.EMBED_MODEL
            or cache.get("reference") != fingerprint(reference) or not isinstance(cache.get("vectors"), dict)):
        raise ValueError("Embedding cache is stale; run python -m advice.vectors")
    query_vector, = embed([query])
    scores = {}
    for record in candidates:
        vector = unit(cache["vectors"].get(record["id"]))
        if len(vector) != len(query_vector):
            raise ollama.InvalidResponse()
        scores[record["id"]] = sum(a * b for a, b in zip(vector, query_vector))
    return sorted(candidates, key=lambda record: -scores[record["id"]])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Rebuild local advice embeddings")
    parser.parse_args()
    update()
    print(CACHE)
