"""Durable, session-scoped semantic memory for Syve agent runs."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from qdrant_client import QdrantClient, models

from core.config import Settings, get_settings
from core.schemas import MemoryInput, MemoryStatsResponse

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetrievedMemory:
    """A retrieved context item with a similarity score."""

    content: str
    score: float
    metadata: dict[str, Any]


class VectorMemorySystem:
    """Qdrant-backed memory with explicit session isolation and graceful degradation."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.client = QdrantClient(
            host=self.settings.qdrant_host,
            port=self.settings.qdrant_port,
            api_key=self.settings.qdrant_api_key,
            timeout=self.settings.request_timeout_seconds,
            check_compatibility=False,
        )
        self._collection_ready = False
        self._collection_lock = asyncio.Lock()

    async def _embed(self, text: str) -> list[float]:
        """Create a local embedding through the configured Ollama endpoint."""

        async with httpx.AsyncClient(
            timeout=self.settings.request_timeout_seconds
        ) as client:
            response = await client.post(
                f"{self.settings.ollama_base_url}/api/embed",
                json={"model": self.settings.embedding_model, "input": text},
            )
            response.raise_for_status()
            payload = response.json()

        embeddings = payload.get("embeddings")
        if not embeddings or not embeddings[0]:
            raise RuntimeError("Ollama returned no embedding vector")
        return embeddings[0]

    async def _ensure_collection(self, vector_size: int) -> None:
        if self._collection_ready:
            return

        async with self._collection_lock:
            if self._collection_ready:
                return
            exists = await asyncio.to_thread(
                self.client.collection_exists, self.settings.memory_collection
            )
            if not exists:
                await asyncio.to_thread(
                    self.client.create_collection,
                    collection_name=self.settings.memory_collection,
                    vectors_config=models.VectorParams(
                        size=vector_size,
                        distance=models.Distance.COSINE,
                    ),
                )
                await asyncio.to_thread(
                    self.client.create_payload_index,
                    collection_name=self.settings.memory_collection,
                    field_name="session_id",
                    field_schema=models.PayloadSchemaType.KEYWORD,
                )
            self._collection_ready = True

    async def add(self, session_id: str, item: MemoryInput) -> str:
        """Persist a memory item after creating its local embedding."""

        if not self.settings.memory_enabled:
            return "memory-disabled"

        content = item.content[: self.settings.memory_max_item_chars]
        vector = await self._embed(content)
        await self._ensure_collection(len(vector))
        point_id = str(uuid.uuid4())
        payload = {
            "session_id": session_id,
            "content": content,
            "metadata": item.metadata,
            "created_at": int(time.time()),
        }
        await asyncio.to_thread(
            self.client.upsert,
            collection_name=self.settings.memory_collection,
            points=[models.PointStruct(id=point_id, vector=vector, payload=payload)],
            wait=True,
        )
        return point_id

    async def search(
        self, session_id: str, query: str, limit: int | None = None
    ) -> list[RetrievedMemory]:
        """Retrieve only context belonging to the caller's session namespace."""

        if not self.settings.memory_enabled:
            return []
        try:
            vector = await self._embed(query)
            await self._ensure_collection(len(vector))
            points = await asyncio.to_thread(
                self.client.search,
                collection_name=self.settings.memory_collection,
                query_vector=vector,
                query_filter=models.Filter(
                    must=[
                        models.FieldCondition(
                            key="session_id",
                            match=models.MatchValue(value=session_id),
                        )
                    ]
                ),
                limit=limit or self.settings.memory_top_k,
                with_payload=True,
            )
            return [
                RetrievedMemory(
                    content=str(point.payload.get("content", "")),
                    score=point.score,
                    metadata=dict(point.payload.get("metadata", {})),
                )
                for point in points
                if point.payload
            ]
        except Exception as exc:  # noqa: BLE001 - memory must never prevent a normal agent response.
            logger.warning("semantic memory retrieval unavailable: %s", exc)
            return []

    async def get_stats(self) -> MemoryStatsResponse:
        """Return collection health without exposing memory contents."""

        if not self.settings.memory_enabled:
            return MemoryStatsResponse(
                status="disabled", collection=self.settings.memory_collection
            )
        try:
            exists = await asyncio.to_thread(
                self.client.collection_exists, self.settings.memory_collection
            )
            if not exists:
                return MemoryStatsResponse(
                    status="ready",
                    collection=self.settings.memory_collection,
                    points_count=0,
                )
            collection = await asyncio.to_thread(
                self.client.get_collection, self.settings.memory_collection
            )
            return MemoryStatsResponse(
                status="ready",
                collection=self.settings.memory_collection,
                points_count=collection.points_count,
            )
        except Exception as exc:  # noqa: BLE001 - readiness must report arbitrary client failures.
            return MemoryStatsResponse(
                status="unavailable",
                collection=self.settings.memory_collection,
                detail=str(exc),
            )


memory = VectorMemorySystem()
