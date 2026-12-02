"""Chunk uploaded lessons and store them in Qdrant.

A QDRANT_URL uses that server. Otherwise vectors stay in the local Qdrant
folder, outside the web root. Embeddings use the same local model as the
portal textbook index.
"""

from __future__ import annotations

import hashlib
import io
import logging
import threading
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path

from backend.config import ROOT, qdrant_api_key, qdrant_path, qdrant_url
from backend.data import AdminError

log = logging.getLogger(__name__)

COLLECTION = "knowledge"
CHUNK_SIZE = 500
MAX_BYTES = 20 * 1024 * 1024
MAX_PAGES = 200
MAX_CHARS = 1_000_000
MAX_CHUNKS = 1500
MAX_ZIP_ENTRIES = 200
MAX_ZIP_UNCOMPRESSED = 40 * 1024 * 1024
VECTOR_SIZE = 384
_ALLOWED = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".text": "text/plain",
}
_PDF = b"%PDF"
_ZIP = b"PK\x03\x04"
_embedder = None
_remote = None
_lock = threading.Lock()


def chunk_text(text: str, size: int = CHUNK_SIZE) -> list[str]:
    text = " ".join(text.split())
    if not text:
        return []
    chunks: list[str] = []
    start = 0
    while start < len(text) and len(chunks) < MAX_CHUNKS:
        end = min(start + size, len(text))
        if end < len(text):
            split = text.rfind(" ", start, end)
            if split > start + size // 2:
                end = split
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end <= start:
            end = start + 1
        start = end
    return chunks


def safe_file_name(filename: str | None) -> tuple[str, str]:
    """Return a display name and an allow-listed extension."""
    raw = (filename or "").replace("\\", "/").split("/")[-1].replace("\x00", "")
    suffix = Path(raw).suffix.lower()
    if suffix not in _ALLOWED:
        raise AdminError("Upload a PDF, Word (.docx), or text file.")
    stem = Path(raw).stem
    cleaned = "".join(ch if ch.isalnum() or ch in " ._-()" else "_" for ch in stem).strip(" .")
    if not cleaned or ".." in cleaned:
        raise AdminError("That file name is not allowed.")
    return f"{cleaned[:100]}{suffix}", suffix


def read_upload(filename: str | None, data: bytes) -> tuple[str, str, str]:
    display, suffix = safe_file_name(filename)
    if not data:
        raise AdminError("That file is empty.")
    if len(data) > MAX_BYTES:
        raise AdminError("That file is larger than 20 MB.")
    if suffix == ".pdf":
        body = _pdf_text(data)
    elif suffix == ".docx":
        body = _docx_text(data)
    else:
        body = _plain_text(data)
    body = " ".join(body.split())[:MAX_CHARS].strip()
    if not body:
        raise AdminError("No readable text was found in that file.")
    return display, suffix, body


def index_document(target: dict, filename: str | None, data: bytes) -> dict:
    display, suffix, body = read_upload(filename, data)
    chunks = chunk_text(body)
    if not chunks:
        raise AdminError("No readable text was found in that file.")
    stored = _store_original(data, suffix)
    try:
        count = _upsert(target, display, stored.name, chunks)
    except AdminError:
        raise
    except Exception as exc:
        log.exception("Qdrant upsert failed for module %s", target.get("module_id"))
        raise AdminError("The file could not be added to the vector index.") from exc
    log.info(
        "Indexed %s chunks for module %s (%s)",
        count,
        target.get("module_id"),
        suffix,
    )
    return {"file_name": display, "chunks": count, "module_title": target["module_title"]}


def list_indexed(limit_files: int = 50) -> list[dict]:
    try:
        with _open() as client:
            if not _ready(client):
                return []
            grouped: dict[tuple[str, str], dict] = {}
            offset = None
            seen = 0
            while seen < 2000:
                points, offset = client.scroll(
                    collection_name=COLLECTION,
                    limit=256,
                    offset=offset,
                    with_payload=True,
                    with_vectors=False,
                )
                for point in points:
                    payload = point.payload or {}
                    key = (str(payload.get("module_id") or ""), str(payload.get("file_name") or ""))
                    row = grouped.get(key)
                    if row is None and len(grouped) >= limit_files:
                        continue
                    if row is None:
                        row = {
                            "file_name": payload.get("file_name") or "Document",
                            "board": payload.get("board_code") or "—",
                            "class_name": payload.get("class_name") or "—",
                            "module_title": payload.get("module_title") or "—",
                            "module_id": payload.get("module_id") or "",
                            "subject": payload.get("subject") or "",
                            "chunks": 0,
                        }
                        grouped[key] = row
                    row["chunks"] += 1
                seen += len(points)
                if offset is None or not points:
                    break
            return list(grouped.values())
    except Exception:
        log.exception("Qdrant list failed")
        return []


def search(query: str, limit: int = 4, module_id: str | None = None) -> list[dict]:
    text = " ".join(query.split())
    if not text:
        return []
    try:
        vector = _embed([text])[0]
        query_filter = None
        if module_id:
            from qdrant_client.models import FieldCondition, Filter, MatchValue

            query_filter = Filter(
                must=[FieldCondition(key="module_id", match=MatchValue(value=module_id))]
            )
        with _open() as client:
            if not _ready(client):
                return []
            found = client.query_points(
                collection_name=COLLECTION,
                query=vector,
                query_filter=query_filter,
                limit=limit,
                with_payload=True,
            )
        chunks = []
        for point in found.points:
            score = float(point.score or 0)
            if score < 0.25:
                continue
            payload = point.payload or {}
            source = payload.get("file_name") or "document"
            board = payload.get("board_code") or ""
            class_name = payload.get("class_name") or ""
            label = " · ".join(part for part in (source, board, class_name) if part)
            chunks.append(
                {
                    "source": label or "Qdrant",
                    "text": str(payload.get("text") or "")[:420],
                    "score": f"{min(1.0, max(0.0, score)):.0%}",
                    "rank": score,
                }
            )
        return chunks
    except Exception:
        log.exception("Qdrant search failed")
        return []


def count() -> int | None:
    try:
        with _open() as client:
            if not _ready(client):
                return 0
            return int(client.count(collection_name=COLLECTION, exact=True).count)
    except Exception:
        log.exception("Qdrant count failed")
        return None


def using_remote() -> bool:
    return bool(qdrant_url())


def _pdf_text(data: bytes) -> str:
    if not data.startswith(_PDF):
        raise AdminError("That file is not a PDF.")
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if getattr(reader, "is_encrypted", False):
        raise AdminError("That PDF is encrypted.")
    if len(reader.pages) > MAX_PAGES:
        raise AdminError("That PDF has too many pages.")
    parts = []
    for page in reader.pages:
        parts.append(page.extract_text() or "")
        if sum(len(part) for part in parts) > MAX_CHARS:
            break
    return "\n".join(parts)


def _docx_text(data: bytes) -> str:
    if not data.startswith(_ZIP):
        raise AdminError("That file is not a Word document.")
    _guard_zip(data)
    from docx import Document

    document = Document(io.BytesIO(data))
    parts = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return "\n".join(parts)


def _plain_text(data: bytes) -> str:
    if b"\x00" in data:
        raise AdminError("Text files must be plain UTF-8.")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AdminError("Text files must be plain UTF-8.") from exc


def _guard_zip(data: bytes) -> None:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise AdminError("That file is not a Word document.") from exc
    with archive:
        infos = archive.infolist()
    if len(infos) > MAX_ZIP_ENTRIES:
        raise AdminError("That Word file is not supported.")
    total = 0
    for info in infos:
        if info.file_size < 0 or info.file_size > MAX_ZIP_UNCOMPRESSED:
            raise AdminError("That Word file is not supported.")
        total += info.file_size
        if total > MAX_ZIP_UNCOMPRESSED:
            raise AdminError("That Word file is not supported.")


def _store_original(data: bytes, suffix: str) -> Path:
    folder = ROOT / "data" / "uploads"
    folder.mkdir(parents=True, exist_ok=True)
    folder = folder.resolve()
    target = (folder / f"{uuid.uuid4().hex}{suffix}").resolve()
    if target.parent != folder:
        raise AdminError("The file could not be stored.")
    target.write_bytes(data)
    return target


def _upsert(target: dict, display: str, stored_name: str, chunks: list[str]) -> int:
    from qdrant_client.models import FieldCondition, Filter, MatchValue, PointStruct

    vectors = _embed(chunks)
    if len(vectors) != len(chunks) or any(len(vector) != VECTOR_SIZE for vector in vectors):
        raise AdminError("The file could not be added to the vector index.")
    points = []
    for index, (chunk, vector) in enumerate(zip(chunks, vectors)):
        identity = hashlib.sha256(f"{target['module_id']}:{display}:{index}:{chunk}".encode("utf-8")).digest()
        points.append(
            PointStruct(
                id=str(uuid.UUID(bytes=identity[:16])),
                vector=vector,
                payload={
                    "text": chunk,
                    "file_name": display,
                    "stored_name": stored_name,
                    "chunk_index": index,
                    "board_id": target["board_id"],
                    "board_code": target["board_code"],
                    "board_name": target["board_name"],
                    "class_id": target["class_id"],
                    "class_name": target["class_name"],
                    "grade": target["grade"],
                    "module_id": target["module_id"],
                    "module_title": target["module_title"],
                    "subject": target["subject"],
                },
            )
        )
    with _open() as client:
        _ensure(client)
        client.delete(
            collection_name=COLLECTION,
            points_selector=Filter(
                must=[
                    FieldCondition(key="module_id", match=MatchValue(value=target["module_id"])),
                    FieldCondition(key="file_name", match=MatchValue(value=display)),
                ]
            ),
        )
        client.upsert(collection_name=COLLECTION, points=points)
    return len(points)


def _embed(texts: list[str]) -> list[list[float]]:
    global _embedder
    if _embedder is None:
        from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

        _embedder = DefaultEmbeddingFunction()
    vectors = _embedder(texts)
    return [[float(value) for value in vector] for vector in vectors]


@contextmanager
def _open():
    """Open Qdrant on this thread. The local database cannot be shared across threads."""
    global _remote
    from qdrant_client import QdrantClient

    url = qdrant_url()
    if url:
        with _lock:
            if _remote is None:
                key = qdrant_api_key()
                _remote = QdrantClient(url=url, api_key=key or None, timeout=20)
            client = _remote
        yield client
        return
    path = qdrant_path()
    path.mkdir(parents=True, exist_ok=True)
    with _lock:
        client = QdrantClient(path=str(path))
        try:
            yield client
        finally:
            client.close()


def _ready(client) -> bool:
    try:
        return bool(client.collection_exists(collection_name=COLLECTION))
    except Exception:
        return False


def _ensure(client) -> None:
    from qdrant_client.models import Distance, VectorParams

    if client.collection_exists(collection_name=COLLECTION):
        return
    client.create_collection(
        collection_name=COLLECTION,
        vectors_config=VectorParams(size=VECTOR_SIZE, distance=Distance.COSINE),
    )
