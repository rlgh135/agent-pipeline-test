"""에이전트 구조 실험 — 단일 에이전트(single) vs 코드 파이프라인(pipeline).

import 할 때 저장소 루트의 .env 를 읽어 환경변수로 넣는다(이미 있는 값은 덮지 않는다).
다른 위치의 파일을 쓰려면 DOTENV_PATH 에 경로를 준다.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_env(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = (s.strip().strip('"').strip("'") for s in line.split("=", 1))
        if key and val and key not in os.environ:
            os.environ[key] = val


_load_env(Path(os.environ.get("DOTENV_PATH") or ROOT / ".env"))
