from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from app.core.paths import DEFAULT_OUTPUT_ROOT, DEFAULT_RAG_DIR

LOCAL_VLLM_API_URL = "http://127.0.0.1:8000/v1/chat/completions"
LOCAL_VLLM_MODEL = "Qwen3.5-35B-A3B"
LOCAL_VLLM_API_KEY = "EMPTY"
_TRUTHY_ENV_VALUES = {"1", "true", "TRUE", "yes", "YES"}


def env_flag_enabled(name: str) -> bool:
    return os.getenv(name, "").strip() in _TRUTHY_ENV_VALUES


def default_local_llm_api_key(*, disabled_env_vars: tuple[str, ...] = ()) -> str:
    if any(env_flag_enabled(name) for name in disabled_env_vars):
        return ""
    return LOCAL_VLLM_API_KEY


@dataclass
class ExcelAutofixSettings:
    rag_corpus_dir: Path = DEFAULT_RAG_DIR
    output_root: Path = DEFAULT_OUTPUT_ROOT
    max_retries: int = 1
    min_llm_confidence: float = 0.75
    rag_top_k: int = 3
    review_batch_size: int = 3
    default_allowed_fields: list[str] = field(
        default_factory=list
    )


@dataclass
class LLMSettings:
    api_url: str = field(default_factory=lambda: os.getenv("MES_FIX_LLM_API_URL", LOCAL_VLLM_API_URL).strip())
    model: str = field(default_factory=lambda: os.getenv("MES_FIX_LLM_MODEL", LOCAL_VLLM_MODEL).strip())
    backend: str = field(default_factory=lambda: os.getenv("MES_FIX_LLM_BACKEND", "native").strip().lower())
    ssl_no_verify: bool = field(
        default_factory=lambda: env_flag_enabled("MES_FIX_LLM_SSL_NO_VERIFY")
    )
