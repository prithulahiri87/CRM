"""Textbook chunk search.

Uploaded Knowledge Studio files are stored in Qdrant. The portal textbook
index remains the local Chroma collection and is included in the same search.
"""

from __future__ import annotations

from backend.config import chroma_path

_collection = None


def index_label() -> str:
    from backend.vectors import using_remote

    if using_remote():
        return "Qdrant knowledge index"
    if chroma_path() is None:
        return "Local Qdrant knowledge index"
    return "Qdrant and portal textbook index"


def count() -> int | None:
    chroma = _chroma_count()
    qdrant = qdrant_count()
    if chroma is None and qdrant is None:
        return None
    return (chroma or 0) + (qdrant or 0)


def search(query: str, limit: int = 4, module_id: str | None = None) -> list[dict]:
    found = _chroma_search(query, limit)
    found.extend(qdrant_search(query, limit, module_id))
    found.sort(key=lambda item: item.get("rank") or 0, reverse=True)
    return found[:limit]


def qdrant_count() -> int | None:
    from backend.vectors import count as vector_count

    return vector_count()


def qdrant_search(query: str, limit: int, module_id: str | None) -> list[dict]:
    from backend.vectors import search as vector_search

    return vector_search(query, limit, module_id)


def _chroma_count() -> int | None:
    collection = _open()
    if collection is None:
        return None
    try:
        return collection.count()
    except Exception:
        return None


def _chroma_search(query: str, limit: int) -> list[dict]:
    text = " ".join(query.split())
    collection = _open()
    if not text or collection is None:
        return []
    try:
        total = collection.count()
        if total == 0:
            return []
        result = collection.query(query_texts=[text], n_results=min(limit, total))
    except Exception:
        return []
    documents = (result.get("documents") or [[]])[0]
    metadatas = (result.get("metadatas") or [[]])[0]
    distances = (result.get("distances") or [[]])[0]
    chunks = []
    for index, document in enumerate(documents):
        meta = metadatas[index] if index < len(metadatas) and metadatas[index] else {}
        distance = distances[index] if index < len(distances) else None
        if distance is None or float(distance) > 0.85:
            continue
        score = max(0.0, 1 - float(distance))
        chunks.append(
            {
                "source": meta.get("source") or "textbook",
                "text": (document or "")[:420],
                "score": f"{score:.0%}",
                "rank": score,
            }
        )
    return chunks


def _open():
    global _collection
    if _collection is not None:
        return _collection
    path = chroma_path()
    if path is None:
        return None
    try:
        import chromadb

        client = chromadb.PersistentClient(path=str(path))
        _collection = client.get_or_create_collection(name="docs")
    except Exception:
        return None
    return _collection
