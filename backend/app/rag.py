"""Tenant-isolated Chroma retrieval with deterministic local feature vectors.

These vectors preserve token and character n-gram overlap without downloading a
model. They work offline, but are lexical features rather than a pretrained
semantic embedding model; teams can replace embed_text with their preferred
embedding provider without changing document/chunk persistence.
"""
import hashlib
import json
import math
import os
import re
from threading import RLock
import uuid
from pathlib import Path

DIMENSIONS = 384
_client = None
_collection = None

class _LocalVectorCollection:
    """Small persistent cosine-search fallback for offline local development.

    ChromaDB remains the production/default implementation whenever it is
    installed. This adapter keeps the same narrow methods used below so an
    offline checkout can still upload, retrieve, and remove documents.
    """
    def __init__(self, path: Path):
        self.path = path / "gammaai_local_vectors.json"
        self.lock = RLock()
        try:
            self.items = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            self.items = {}

    def _save(self):
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.items), encoding="utf-8")
        temp.replace(self.path)

    def upsert(self, *, ids, documents, embeddings, metadatas):
        with self.lock:
            for item_id, document, embedding, metadata in zip(ids, documents, embeddings, metadatas):
                self.items[item_id] = {"document": document, "embedding": embedding, "metadata": metadata}
            self._save()

    def delete(self, *, where):
        clauses = where.get("$and", [])
        with self.lock:
            remove = []
            for item_id, item in self.items.items():
                metadata = item["metadata"]
                if all(metadata.get(key) == expression.get("$eq") if "$eq" in expression else metadata.get(key) in expression.get("$in", []) for clause in clauses for key, expression in clause.items()):
                    remove.append(item_id)
            for item_id in remove:
                self.items.pop(item_id, None)
            if remove:
                self._save()

    def query(self, *, query_embeddings, n_results, where):
        clauses = where.get("$and", [])
        query = query_embeddings[0]
        with self.lock:
            matches = []
            for item_id, item in self.items.items():
                metadata = item["metadata"]
                if not all(metadata.get(key) == expression.get("$eq") if "$eq" in expression else metadata.get(key) in expression.get("$in", []) for clause in clauses for key, expression in clause.items()):
                    continue
                vector = item["embedding"]
                score = sum(a*b for a, b in zip(query, vector))
                matches.append((score, item_id, item))
            matches.sort(key=lambda entry: entry[0], reverse=True)
            matches = matches[:n_results]
        return {
            "documents": [[item["document"] for _, _, item in matches]],
            "metadatas": [[item["metadata"] for _, _, item in matches]],
            "distances": [[1-score for score, _, _ in matches]],
        }

def embed_text(text: str) -> list[float]:
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    features: dict[int, float] = {}
    for token in tokens:
        grams = ["w:" + token] + ["c:" + token[i:i+3] for i in range(max(1, len(token)-2))]
        for gram in grams:
            digest = hashlib.blake2b(gram.encode(), digest_size=8).digest()
            value = int.from_bytes(digest[:4], "little") % DIMENSIONS
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            features[value] = features.get(value, 0.0) + sign
    norm = math.sqrt(sum(v*v for v in features.values())) or 1.0
    vector = [0.0] * DIMENSIONS
    for i, value in features.items(): vector[i] = value / norm
    return vector

def collection():
    global _client, _collection
    if _collection is None:
        path = os.getenv("CHROMA_PATH", "./data/chroma")
        Path(path).mkdir(parents=True, exist_ok=True)
        mode=os.getenv("EMBEDDING_PROVIDER","local_hashing").lower()
        if mode not in {"local_hashing","gemini"}: raise ValueError("EMBEDDING_PROVIDER must be local_hashing or gemini")
        try:
            import chromadb
            _client = chromadb.PersistentClient(path=path)
            _collection = _client.get_or_create_collection(f"gammaai_document_chunks_{mode}", metadata={"hnsw:space":"cosine"})
        except ImportError:
            _collection = _LocalVectorCollection(Path(path))
    return _collection

def embed_many(texts: list[str], task_type: str) -> list[list[float]]:
    if os.getenv("EMBEDDING_PROVIDER","local_hashing").lower()=="gemini":
        from .ai_client import get_gemini_api_key
        key=get_gemini_api_key()
        if not key: raise RuntimeError("GEMINI_API_KEY is required for Gemini embeddings")
        from google import genai
        from google.genai import types
        client=genai.Client(api_key=key)
        result=client.models.embed_content(
            model=os.getenv("GEMINI_EMBEDDING_MODEL","gemini-embedding-001"),
            contents=texts,
            config=types.EmbedContentConfig(output_dimensionality=DIMENSIONS,task_type=task_type),
        )
        return [list(item.values) for item in result.embeddings]
    return [embed_text(text) for text in texts]

def split_text(text: str, size: int = 1100, overlap: int = 160) -> list[str]:
    clean = re.sub(r"\s+", " ", text).strip()
    chunks=[]; start=0
    while start < len(clean):
        end=min(len(clean),start+size)
        if end < len(clean):
            boundary=clean.rfind(". ",start+size//2,end)
            if boundary > start: end=boundary+1
        chunks.append(clean[start:end].strip())
        if end >= len(clean): break
        start=max(start+1,end-overlap)
    return [c for c in chunks if c]

def index_document(user_id: str, document_id: str, filename: str, text: str) -> int:
    chunks=split_text(text)
    if chunks:
        ids=[f"{document_id}:{i}" for i in range(len(chunks))]
        vectors=[]
        for start in range(0,len(chunks),64): vectors.extend(embed_many(chunks[start:start+64],"RETRIEVAL_DOCUMENT"))
        collection().upsert(ids=ids,documents=chunks,embeddings=vectors,metadatas=[{"user_id":user_id,"document_id":document_id,"filename":filename,"chunk":i} for i in range(len(chunks))])
    return len(chunks)

def delete_document(document_id: str, user_id: str) -> None:
    collection().delete(where={"$and":[{"document_id":{"$eq":document_id}},{"user_id":{"$eq":user_id}}]})

def retrieve(user_id: str, document_ids: list[str], query: str, limit: int = 8) -> list[dict]:
    if not document_ids: return []
    query_vector=embed_many([query],"RETRIEVAL_QUERY")[0]
    result=collection().query(query_embeddings=[query_vector],n_results=limit,where={"$and":[{"user_id":{"$eq":user_id}},{"document_id":{"$in":document_ids}}]})
    output=[]
    for doc, meta, distance in zip(result.get("documents",[[]])[0],result.get("metadatas",[[]])[0],result.get("distances",[[]])[0]):
        score=1-float(distance)
        if score >= float(os.getenv("MIN_DOCUMENT_RELEVANCE","0.05")):
            output.append({"text":doc,"filename":meta["filename"],"document_id":meta["document_id"],"chunk":meta["chunk"],"score":score})
    return output
