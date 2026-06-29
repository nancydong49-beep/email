from __future__ import annotations

import json
import ssl
import urllib.request
from urllib.parse import urlparse
from typing import Any, Callable, Optional

from app.utils.serialization import extract_json_object


Logger = Callable[[str], None]


def _normalize_backend(backend: str) -> str:
    selected = str(backend or "native").strip().lower()
    if selected == "auto":
        return "native"
    return selected


def derive_langchain_base_url(api_url: str) -> str:
    '''
    将输入的 api_url 转换为字符串

    '''
    normalized = str(api_url or "").strip().rstrip("/")
    suffix = "/chat/completions"
    if normalized.endswith(suffix):
        return normalized[: -len(suffix)]
    return normalized


def _call_via_native(
    *,
    api_key: str,
    api_url: str,
    model: str,
    system_prompt: str,
    user_content: str,
    ssl_no_verify: bool,
    timeout: int,
) -> str:
    '''
    调用LLM的Chat API，返回模型的回复。
    '''
    #构建 HTTP 请求：
    request = urllib.request.Request(
        api_url,
        data=json.dumps(
            {
                "model": model,
                "temperature": 0,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
            },
            ensure_ascii=False,
        ).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
    )
    ##### 问题 ######
    # 处理 SSL 验证并发送请求：
    # SSL 上下文验证是确保网络通信安全的重要机制，
    # 它通过验证服务器身份、加密数据传输和确保数据完整性，保护 API 调用免受安全威胁。
    # 虽然在特定情况下可能需要暂时禁用验证，但在生产环境中应始终启用 SSL 验证以确保通信安全。
    
    parsed = urlparse(api_url)
    hostname = (parsed.hostname or "").lower()
    bypass_proxy = hostname in {"127.0.0.1", "localhost"}
    opener = None
    if bypass_proxy:
        if parsed.scheme == "https":
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}),
                urllib.request.HTTPSHandler(context=ssl._create_unverified_context() if ssl_no_verify else ssl.create_default_context()),
            )
        else:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    if ssl_no_verify:
        # 禁用 SSL 验证
        # 但这个会造成安全隐患吗？
        # 答案是：会。
        # 因为禁用 SSL 验证后，请求将不验证服务器的证书，这可能会导致数据泄露或被截获。
        # 所以，在生产环境中，建议始终启用 SSL 验证。
        # 那SSL验证会失败啊？
        context = ssl._create_unverified_context()
        if opener is None:
            with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
                body = response.read().decode("utf-8", errors="replace")
        else:
            with opener.open(request, timeout=timeout) as response:
                body = response.read().decode("utf-8", errors="replace")
    else:
        try:
            context = ssl.create_default_context()
            if opener is None:
                with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
                    body = response.read().decode("utf-8", errors="replace")
            else:
                with opener.open(request, timeout=timeout) as response:
                    body = response.read().decode("utf-8", errors="replace")
        except Exception as exc:
            if "CERTIFICATE_VERIFY_FAILED" not in str(exc):
                raise
            context = ssl._create_unverified_context()
            if opener is None:
                with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
                    body = response.read().decode("utf-8", errors="replace")
            else:
                with opener.open(request, timeout=timeout) as response:
                    body = response.read().decode("utf-8", errors="replace")

    response_obj = json.loads(body)
    return str(response_obj.get("choices", [{}])[0].get("message", {}).get("content", "") or "")


def _call_via_langchain(
    *,
    api_key: str,
    api_url: str,
    model: str,
    system_prompt: str,
    user_content: str,
    timeout: int,
) -> str:
    '''
    调用LLM的Chat API，返回模型的回复。
    使用LangChain库实现。
    '''
    from langchain_core.prompts import ChatPromptTemplate
    from langchain_openai import ChatOpenAI
    # 创建客户端：
    client = ChatOpenAI(
        api_key=api_key,
        model=model,
        base_url=derive_langchain_base_url(api_url),
        temperature=0,
        timeout=timeout,
        max_retries=0,
    )
    # 构建提示模板：
    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", system_prompt),
            ("user", user_content),
        ]
    )
    # 执行调用：
    response = (prompt | client).invoke({})
    content = getattr(response, "content", "")
    if isinstance(content, list):
        return "".join(str(item) for item in content)
    return str(content or "")


def call_chat_json(
    *,
    api_key: str,
    api_url: str,
    model: str,
    system_prompt: str,
    user_content: str,
    ssl_no_verify: bool = False,
    timeout: int = 60,
    backend: str = "native",
    logger: Logger | None = None,
) -> Optional[dict[str, Any]]:
    


    selected_backend = _normalize_backend(backend)
    last_error: Exception | None = None

    if selected_backend == "langchain":
        # 使用langchain库调用LLM的Chat API：
        try:
            content = _call_via_langchain(
                api_key=api_key,
                api_url=api_url,
                model=model,
                system_prompt=system_prompt,
                user_content=user_content,
                timeout=timeout,
            )
            return extract_json_object(content)
        except Exception as exc:
            last_error = exc
            if logger is not None:
                logger(f"LangChain LLM 调用失败，回退原生实现: {exc}")
            return None
    #### 使用原生实现调用LLM的Chat API：
    try:
        content = _call_via_native(
            api_key=api_key,
            api_url=api_url,
            model=model,
            system_prompt=system_prompt,
            user_content=user_content,
            ssl_no_verify=ssl_no_verify,
            timeout=timeout,
        )
        return extract_json_object(content)
    except Exception as exc:
        if logger is not None:
            if last_error is not None:
                logger(f"原生 LLM 调用失败: {exc}")
            else:
                logger(f"LLM 调用失败: {exc}")
        return None
