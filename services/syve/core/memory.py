import os

QDRANT_HOST = os.getenv("QDRANT_HOST", "localhost")
QDRANT_PORT = int(os.getenv("QDRANT_PORT", "6333"))

class VectorMemorySystem:
    """Dual vector memory: LanceDB (local) + Qdrant (fast retrieval)."""

    def __init__(self):
        self.qdrant_client = None
        self.lancedb_conn = None
        self._connect()

    def _connect(self):
        """Initialize connections to vector databases."""
        try:
            from qdrant_client import QdrantClient
            self.qdrant_client = QdrantClient(host=QDRANT_HOST, port=QDRANT_PORT)
        except Exception:
            self.qdrant_client = None
        try:
            import lancedb
            self.lancedb_conn = lancedb.connect("/tmp/trex-lancedb")
        except Exception:
            self.lancedb_conn = None

    def get_stats(self) -> dict:
        """Return memory system statistics."""
        stats = {"lancedb": {"status": "offline"}, "qdrant": {"status": "offline"}}
        if self.qdrant_client:
            try:
                self.qdrant_client.get_collections()
                stats["qdrant"]["status"] = "online"
            except Exception:
                pass
        if self.lancedb_conn:
            stats["lancedb"]["status"] = "online"
        return stats

memory = VectorMemorySystem()
