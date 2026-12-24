"""Qdrant over its REST API (decision 44): one collection, cosine distance, keyword indexes."""

import uuid
from typing import Any

import httpx
from pydantic import BaseModel

FILTER_FIELDS = ("doc_id", "source_type", "split", "service", "category", "severity", "alert")
Filters = dict[str, str | list[str]]


class StoredPoint(BaseModel):
    chunk_id: str
    vector: list[float]
    payload: dict[str, Any]


class ScoredPayload(BaseModel):
    score: float
    payload: dict[str, Any]


class StoreError(RuntimeError):
    """Qdrant did not answer or refused a request."""


def point_id(chunk_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"incidentpilot:{chunk_id}"))


def _filter(filters: Filters) -> dict[str, Any]:
    must = [
        {"key": key, "match": {"any": value} if isinstance(value, list) else {"value": value}}
        for key, value in filters.items()
    ]
    return {"must": must}


class QdrantStore:
    def __init__(self, url: str, collection: str, timeout_s: float = 10.0) -> None:
        self.collection = collection
        self._http = httpx.Client(base_url=url.rstrip("/"), timeout=timeout_s)

    def close(self) -> None:
        self._http.close()

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        try:
            response = self._http.request(method, path, json=body)
        except httpx.HTTPError as exc:
            raise StoreError(f"Qdrant request failed: {type(exc).__name__}") from None
        if response.status_code >= 400:
            raise StoreError(f"Qdrant answered HTTP {response.status_code} to {method} {path}")
        return response.json().get("result")

    def recreate(self, size: int) -> None:
        """Drop and create the collection, so an index run never mixes old and new documents."""
        path = f"/collections/{self.collection}"
        if self._http.get(path).status_code == 200:
            self._call("DELETE", path)
        self._call("PUT", path, {"vectors": {"size": size, "distance": "Cosine"}})
        for field in FILTER_FIELDS:
            self._call(
                "PUT", f"{path}/index?wait=true", {"field_name": field, "field_schema": "keyword"}
            )

    def upsert(self, points: list[StoredPoint]) -> None:
        body = {
            "points": [
                {"id": point_id(p.chunk_id), "vector": p.vector, "payload": p.payload}
                for p in points
            ]
        }
        self._call("PUT", f"/collections/{self.collection}/points?wait=true", body)

    def search(self, vector: list[float], filters: Filters, limit: int) -> list[ScoredPayload]:
        body: dict[str, Any] = {"vector": vector, "limit": limit, "with_payload": True}
        if filters:
            body["filter"] = _filter(filters)
        found = self._call("POST", f"/collections/{self.collection}/points/search", body)
        return [ScoredPayload(score=hit["score"], payload=hit["payload"]) for hit in found]

    def payloads(self) -> list[dict[str, Any]]:
        """Every stored payload (for checks such as "no evaluation run is indexed")."""
        payloads: list[dict[str, Any]] = []
        offset: Any = None
        while True:
            body: dict[str, Any] = {"limit": 256, "with_payload": True, "with_vector": False}
            if offset is not None:
                body["offset"] = offset
            page = self._call("POST", f"/collections/{self.collection}/points/scroll", body)
            payloads += [point["payload"] for point in page["points"]]
            offset = page.get("next_page_offset")
            if offset is None:
                return payloads
