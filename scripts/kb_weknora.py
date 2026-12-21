"""Read-only WeKnora retrieval; every hit must map to a published evidence ID."""
from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from pathlib import Path


class KBUnavailable(RuntimeError):
    pass


class KBAuthError(KBUnavailable):
    pass


class KBTimeout(KBUnavailable):
    pass


class WeKnoraSearch:
    def __init__(self, base_url: str, api_key: str, knowledge_base_ids: list[str],
                 mapping_file: Path, tenant_id: str | None = None, timeout: float = 8):
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("WeKnora base URL must be HTTP(S)")
        self.url = base_url.rstrip("/") + "/knowledge-search"
        self.api_key = api_key
        self.ids = knowledge_base_ids
        self.tenant_id = tenant_id
        self.timeout = timeout
        self.mapping: dict[tuple[str, str], dict] = {}
        if mapping_file.exists():
            for line in mapping_file.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                key = (row["knowledge_id"], row["chunk_id"])
                if key in self.mapping and self.mapping[key] != row:
                    raise ValueError(f"conflicting chunk mapping: {key}")
                self.mapping[key] = row

    def search_ids(self, query: str, k: int) -> list[str]:
        if not self.ids:
            raise KBUnavailable("WeKnora 未配置允许检索的知识库编号")
        payload = json.dumps({"query": query, "knowledge_base_ids": self.ids},
                             ensure_ascii=False).encode()
        headers = {"Content-Type": "application/json", "X-API-Key": self.api_key}
        if self.tenant_id:
            headers["X-Tenant-ID"] = self.tenant_id
        request = urllib.request.Request(self.url, data=payload, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                envelope = json.load(response)
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                raise KBAuthError("WeKnora 凭据或权限错误") from error
            raise KBUnavailable(f"WeKnora HTTP {error.code}") from error
        except (socket.timeout, TimeoutError) as error:
            raise KBTimeout("WeKnora 检索超时") from error
        except urllib.error.URLError as error:
            if isinstance(error.reason, (socket.timeout, TimeoutError)):
                raise KBTimeout("WeKnora 检索超时") from error
            raise KBUnavailable("WeKnora 服务不可达") from error
        if envelope.get("success") is False:
            raise KBUnavailable("WeKnora 检索返回失败")
        hits = envelope.get("data") or []
        if not isinstance(hits, list):
            raise KBUnavailable("WeKnora 检索响应格式错误")
        out = []
        for hit in hits:
            key = (str(hit.get("knowledge_id", "")), str(hit.get("id", "")))
            mapping = self.mapping.get(key)
            if mapping and mapping["hit_id"] not in out:
                out.append(mapping["hit_id"])
            if len(out) >= k:
                break
        return out
