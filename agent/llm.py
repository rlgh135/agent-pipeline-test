"""Amazon Bedrock 클라이언트 · 사용량(토큰) 집계 — 두 방식이 같이 쓴다.

환경변수
  AWS_REGION       Bedrock 리전 (예: us-east-1, ap-northeast-2)
  AWS_PROFILE 등   AWS 표준 자격 증명. 코드 · 로그에 남기지 않는다
  BEDROCK_MODEL    기본 anthropic.claude-sonnet-5
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field

import anthropic
from anthropic import AnthropicBedrockMantle

MODEL = os.environ.get("BEDROCK_MODEL", "anthropic.claude-sonnet-5")
REGION = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1"

# 비용 추정용 단가(USD / 100만 토큰, Claude API 공개 단가 기준 추정). Bedrock 실제 청구는 AWS 가격표를 따른다.
PRICE = {"input": 2.00, "cache_write": 2.50, "cache_read": 0.20, "output": 10.00}

_client = None
_lock = threading.Lock()


def client() -> AnthropicBedrockMantle:
    global _client
    with _lock:
        if _client is None:
            _client = AnthropicBedrockMantle(aws_region=REGION, max_retries=3, timeout=300.0)
        return _client


@dataclass
class Usage:
    """질문 하나에 쓴 토큰을 노드별로 모은다(응답의 usage = 영수증)."""
    calls: int = 0
    input: int = 0
    cache_write: int = 0
    cache_read: int = 0
    output: int = 0
    llm_seconds: float = 0.0
    by_node: dict = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, u, secs: float, node: str) -> None:
        vals = {"input": u.input_tokens or 0,
                "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0,
                "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
                "output": u.output_tokens or 0}
        with self._lock:
            self.calls += 1
            self.llm_seconds += secs
            for k, v in vals.items():
                setattr(self, k, getattr(self, k) + v)
            n = self.by_node.setdefault(node, {"calls": 0, "seconds": 0.0, **{k: 0 for k in vals}})
            n["calls"] += 1
            n["seconds"] = round(n["seconds"] + secs, 1)
            for k, v in vals.items():
                n[k] += v

    def cost(self) -> float:
        return sum(getattr(self, k) * p for k, p in PRICE.items()) / 1e6

    def as_dict(self) -> dict:
        return {"calls": self.calls, "input": self.input, "cache_write": self.cache_write,
                "cache_read": self.cache_read, "output": self.output,
                "total_input": self.input + self.cache_write + self.cache_read,
                "llm_seconds": round(self.llm_seconds, 1), "cost_usd_est": round(self.cost(), 4),
                "by_node": self.by_node}


def create(usage: Usage, node: str, **kw):
    """messages.create 한 번 + 사용량 기록."""
    kw.setdefault("model", MODEL)
    kw.setdefault("max_tokens", 16000)
    t0 = time.time()
    try:
        r = client().beta.messages.create(**kw)
    except anthropic.APIStatusError as e:
        raise RuntimeError(f"Bedrock 호출 실패({node}): HTTP {e.status_code}") from e
    except anthropic.APIConnectionError as e:
        raise RuntimeError(f"Bedrock 연결 실패({node})") from e
    usage.add(r.usage, time.time() - t0, node)
    return r


def text_of(r) -> str:
    return "".join(b.text for b in r.content if b.type == "text").strip()


def system_block(text: str) -> list[dict]:
    """고정 시스템 프롬프트 + 캐시 지점. 질문이 바뀌어도 이 앞부분은 캐시에서 읽힌다."""
    return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]
