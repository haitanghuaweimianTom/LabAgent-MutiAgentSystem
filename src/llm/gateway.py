"""
统一 LLM 网关模块 (Unified LLM Gateway)
=====================================

提供跨多提供商的统一 LLM 调用接口，集成以下核心能力：
1. 统一接口与响应结构 (LLMResponse, call / acall)
2. 推理模型思考过程自动提取与剥离 (Reasoning / Thinking Support)
3. 思考模型空 content 优雅回退 (Reasoning Fallback)
4. 多 Provider 优雅降级链 (Auto-Fallback Chain)
5. 离线 Mock Provider 支持
6. Token 统计与预算管家 (TokenBudgetManager & BudgetExceededError)
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import httpx
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


# ============================================================================
# 1. 异常定义
# ============================================================================

class GatewayError(Exception):
    """网关通用基础异常"""
    pass


class BudgetExceededError(GatewayError):
    """Token 预算超限异常"""

    def __init__(
        self,
        current_tokens: int,
        budget: int,
        session_id: Optional[str] = None,
    ):
        self.current_tokens = current_tokens
        self.budget = budget
        self.session_id = session_id
        scope = f"session '{session_id}'" if session_id else "global"
        super().__init__(
            f"Token budget exceeded for {scope}: consumed {current_tokens} tokens, max allowed is {budget} tokens"
        )


class AllProvidersFailedError(GatewayError):
    """所有提供商均调用失败异常"""

    def __init__(self, errors: Dict[str, Exception]):
        self.errors = errors
        details = "; ".join(f"{p}: {repr(e)}" for p, e in errors.items())
        super().__init__(f"All LLM providers in fallback chain failed. Errors: {details}")


# ============================================================================
# 2. 统一数据结构定义
# ============================================================================

class LLMResponse(BaseModel):
    """统一 LLM 输出响应结构"""
    content: str = Field(description="最终干净的回复内容")
    reasoning_content: Optional[str] = Field(default=None, description="模型推理/思考过程")
    raw_text: str = Field(default="", description="未经剥离的原始回复文本")
    total_tokens: int = Field(default=0, description="总 Token 数")
    prompt_tokens: int = Field(default=0, description="提示词 Token 数")
    completion_tokens: int = Field(default=0, description="补全 Token 数")
    duration_s: float = Field(default=0.0, description="耗时（秒）")
    provider_used: str = Field(default="", description="实际使用的提供商名称")
    model_used: str = Field(default="", description="实际使用的模型名称")
    finish_reason: str = Field(default="stop", description="结束原因")

    def __getitem__(self, item: str) -> Any:
        return getattr(self, item)

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump()


@dataclass
class TokenUsage:
    """Token 消耗统计"""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    request_count: int = 0


# ============================================================================
# 3. 推理模型思考过程提取与文本后处理
# ============================================================================

_THINK_TAG_REGEX = re.compile(
    r"<(?:think|thought)>(.*?)(?:</(?:think|thought)>|$)",
    re.DOTALL | re.IGNORECASE,
)

_THINK_PREFIXES = [
    re.compile(r"^The user (?:is asking|wants|asked|has asked|provided).*?(?=\n\n|```|\n【|\n#|\Z)", re.DOTALL),
    re.compile(r"^I (?:need|will|am going|have) to .*?(?=\n\n|```|\n【|\n#|\Z)", re.DOTALL),
    re.compile(r"^Let me (?:think|try|write|draft|count|now|analyze|consider|design|start|begin|provide|outline).*?(?=\n\n|```|\n【|\n#|\Z)", re.DOTALL),
    re.compile(r"^Sure[,!.].*?(?=\n\n|```|\n【|\n#|\Z)", re.DOTALL),
    re.compile(r"^OK[,!.].*?(?=\n\n|```|\n【|\n#|\Z)", re.DOTALL),
    re.compile(r"^Counting.*?(?=\n\n|```|\n【|\n#|\Z)", re.DOTALL),
    re.compile(r"^Wait[,!.] the user.*?(?=\n\n|```|\n【|\n#|\Z)", re.DOTALL),
]

_THINK_LINE_PATTERNS = [
    re.compile(r"^The user (?:wants|asked|is asking|has asked|provided).*?$", re.MULTILINE),
    re.compile(r"^I (?:need|will|am going|have) to .*?$", re.MULTILINE),
    re.compile(r"^Let me (?:think|try|write|draft|count|now|analyze|consider|design|start|begin|provide|outline|carefully|count|verify).*?$", re.MULTILINE),
    re.compile(r"^Sure[,!.].*?$", re.MULTILINE),
    re.compile(r"^OK[,!.].*?$", re.MULTILINE),
    re.compile(r"^Counting.*?$", re.MULTILINE),
    re.compile(r"^Wait[,!.].*?$", re.MULTILINE),
    re.compile(r"^Actually[,!.].*?$", re.MULTILINE),
    re.compile(r"^Key challenges? (?:addressed|include).*?(?=\n\n|\Z)", re.DOTALL | re.MULTILINE),
    re.compile(r"^Main results? from .*?(?=\n\n|\Z)", re.DOTALL | re.MULTILINE),
    re.compile(r"^Now[, ]+.*?$", re.MULTILINE),
    re.compile(r"^Now I (?:will|need to|can).*?$", re.MULTILINE),
    re.compile(r"^About \d+ characters?\..*?(?=\n|\Z)", re.MULTILINE),
    re.compile(r"^\(.*?characters? counting.*?\).*?$", re.MULTILINE),
    re.compile(r"^Let me (?:try|count) .*?characters?.*?(?=\n\n|\nCount|\Z)", re.DOTALL | re.MULTILINE),
    re.compile(r"^让我.*?(?=\n\n|```|\n【|\n#|\Z)", re.DOTALL | re.MULTILINE),
    re.compile(r"^The output .*?should .*?(?=\n\n|\Z)", re.DOTALL | re.MULTILINE),
    re.compile(r"^Here'?s? (?:a|an|the) .*?(?=\n\n|\Z)", re.DOTALL | re.MULTILINE),
    re.compile(r"^In summary.*?(?=\n\n|\Z)", re.DOTALL | re.MULTILINE),
]


def extract_reasoning_and_content(
    raw_content: Optional[str],
    raw_reasoning: Optional[str] = None,
) -> Tuple[str, Optional[str], str]:
    """自动检测并剥离思考过程，并在 content 为空时优雅回退。

    返回: (clean_content, reasoning_content, raw_text)
    """
    raw_content_str = (raw_content or "").strip()
    raw_reasoning_str = (raw_reasoning or "").strip()

    # 1. 计算原始文本 (raw_text)
    if raw_content_str:
        raw_text = raw_content or ""
    elif raw_reasoning_str:
        raw_text = raw_reasoning or ""
    else:
        raw_text = ""

    # 2. 空 content 优雅回退：若 content 为空但 reasoning_content 存在，则用 reasoning 作为 candidate
    if not raw_content_str and raw_reasoning_str:
        candidate = raw_reasoning_str
        initial_reasoning = raw_reasoning_str
    else:
        candidate = raw_content_str
        initial_reasoning = raw_reasoning_str or None

    extracted_thinks: List[str] = []

    # 3. 剥离 <think>...</think> 或 <thought>...</thought> 标签
    def _replace_think(match: re.Match) -> str:
        think_text = match.group(1).strip()
        if think_text:
            extracted_thinks.append(think_text)
        return ""

    if "<think>" in candidate.lower() or "<thought>" in candidate.lower():
        cleaned_candidate = _THINK_TAG_REGEX.sub(_replace_think, candidate).strip()
    else:
        cleaned_candidate = candidate

    # 4. 剥离自然语言思考前缀与行匹配
    for pat in _THINK_PREFIXES:
        cleaned_candidate = pat.sub("", cleaned_candidate, count=1).lstrip()
    for pat in _THINK_LINE_PATTERNS:
        cleaned_candidate = pat.sub("", cleaned_candidate).rstrip()

    cleaned_candidate = cleaned_candidate.strip()

    # 5. 组合 reasoning_content
    combined_reasoning = initial_reasoning
    if extracted_thinks:
        thinks_str = "\n\n".join(extracted_thinks)
        if combined_reasoning and combined_reasoning not in thinks_str:
            combined_reasoning = f"{combined_reasoning}\n\n{thinks_str}"
        else:
            combined_reasoning = thinks_str

    # 6. 最终兜底：若剥离后内容全空，回退保证 content 不为空
    if not cleaned_candidate:
        if combined_reasoning:
            cleaned_candidate = combined_reasoning
        elif raw_text:
            cleaned_candidate = raw_text
        else:
            cleaned_candidate = ""

    return cleaned_candidate, combined_reasoning, raw_text


# ============================================================================
# 4. Token 预算管家 (TokenBudgetManager)
# ============================================================================

class TokenBudgetManager:
    """全局与会话级 Token 统计与预算管家"""

    def __init__(self, max_budget_tokens: Optional[int] = None):
        self.max_budget_tokens: Optional[int] = max_budget_tokens
        self.session_budgets: Dict[str, int] = {}
        self.global_usage: TokenUsage = TokenUsage()
        self.session_usages: Dict[str, TokenUsage] = {}

    def set_max_budget_tokens(self, budget: Optional[int]) -> None:
        """设置全局最大 Token 预算"""
        self.max_budget_tokens = budget

    def set_session_budget(self, session_id: str, budget: int) -> None:
        """设置指定会话的最大 Token 预算"""
        self.session_budgets[session_id] = budget

    def pre_check(self, session_id: Optional[str] = None) -> None:
        """请求发起前检查当前已用 Token 是否已超过预算"""
        if self.max_budget_tokens is not None and self.global_usage.total_tokens >= self.max_budget_tokens:
            raise BudgetExceededError(self.global_usage.total_tokens, self.max_budget_tokens, None)

        if session_id and session_id in self.session_budgets:
            sess_usage = self.session_usages.get(session_id, TokenUsage())
            if sess_usage.total_tokens >= self.session_budgets[session_id]:
                raise BudgetExceededError(
                    sess_usage.total_tokens, self.session_budgets[session_id], session_id
                )

    def record_usage(
        self,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: Optional[int] = None,
        session_id: Optional[str] = None,
    ) -> None:
        """记录 Token 消耗，若累积超过上限则立即抛出 BudgetExceededError"""
        if total_tokens is None:
            total_tokens = prompt_tokens + completion_tokens

        # 累加全局统计
        self.global_usage.prompt_tokens += prompt_tokens
        self.global_usage.completion_tokens += completion_tokens
        self.global_usage.total_tokens += total_tokens
        self.global_usage.request_count += 1

        # 累加会话统计
        if session_id:
            if session_id not in self.session_usages:
                self.session_usages[session_id] = TokenUsage()
            sess = self.session_usages[session_id]
            sess.prompt_tokens += prompt_tokens
            sess.completion_tokens += completion_tokens
            sess.total_tokens += total_tokens
            sess.request_count += 1

        # 预算超限检查
        if self.max_budget_tokens is not None and self.global_usage.total_tokens > self.max_budget_tokens:
            raise BudgetExceededError(self.global_usage.total_tokens, self.max_budget_tokens, None)

        if session_id and session_id in self.session_budgets:
            sess = self.session_usages[session_id]
            if sess.total_tokens > self.session_budgets[session_id]:
                raise BudgetExceededError(
                    sess.total_tokens, self.session_budgets[session_id], session_id
                )

    def get_usage(self, session_id: Optional[str] = None) -> Dict[str, Any]:
        """获取全局或会话级消耗统计"""
        if session_id:
            u = self.session_usages.get(session_id, TokenUsage())
            return {
                "session_id": session_id,
                "prompt_tokens": u.prompt_tokens,
                "completion_tokens": u.completion_tokens,
                "total_tokens": u.total_tokens,
                "request_count": u.request_count,
            }
        return {
            "prompt_tokens": self.global_usage.prompt_tokens,
            "completion_tokens": self.global_usage.completion_tokens,
            "total_tokens": self.global_usage.total_tokens,
            "request_count": self.global_usage.request_count,
        }

    def reset(self, session_id: Optional[str] = None) -> None:
        """重置全局或指定会话的统计数据"""
        if session_id:
            self.session_usages.pop(session_id, None)
        else:
            self.global_usage = TokenUsage()
            self.session_usages.clear()


# ============================================================================
# 5. 预设提供商配置 (Provider Endpoints)
# ============================================================================

DEFAULT_PROVIDERS: Dict[str, Dict[str, Any]] = {
    "opencode": {
        "base_url": os.getenv("OPENCODE_API_HOST") or "http://127.0.0.1:9870/v1",
        "default_model": os.getenv("OPENCODE_MODEL") or "claude-sonnet-5-5-medium",
        "api_key_env": "OPENCODE_API_KEY",
        "api_key_default": None,
        "protocol": "openai-chat",
        "verify_ssl": True,
        "timeout": 120.0,
    },
    "opencode-gemini": {
        "base_url": os.getenv("OPENCODE_API_HOST") or "http://127.0.0.1:9870/v1",
        "default_model": "gemini-3-flash",
        "api_key_env": "OPENCODE_API_KEY",
        "api_key_default": None,
        "protocol": "openai-chat",
        "verify_ssl": True,
        "timeout": 120.0,
    },
    "minimax": {
        "base_url": os.getenv("MINIMAX_API_HOST") or "https://113.45.216.217/v1",
        "default_model": os.getenv("MINIMAX_MODEL") or "MiniMax-M3",
        "api_key_env": "MINIMAX_API_KEY",
        "api_key_default": None,
        "protocol": "openai-chat",
        "verify_ssl": False,
        "timeout": 60.0,
    },
    "minimax-local": {
        "base_url": os.getenv("MINIMAX_LOCAL_API_HOST") or "http://localhost:4000/v1",
        "default_model": os.getenv("MINIMAX_LOCAL_MODEL") or "MiniMax-M3",
        "api_key_env": "MINIMAX_API_KEY",
        "api_key_default": None,
        "protocol": "openai-chat",
        "verify_ssl": True,
        "timeout": 60.0,
    },
    "spark": {
        "base_url": os.getenv("SPARK_API_HOST") or "https://maas-api.cn-huabei-1.xf-yun.com/v2",
        "default_model": os.getenv("SPARK_MODEL") or "spark-x2.5-4b",
        "api_key_env": "SPARK_API_KEY",
        "api_key_default": None,
        "protocol": "openai-chat",
        "verify_ssl": True,
        "timeout": 60.0,
    },
    "deepseek": {
        "base_url": os.getenv("DEEPSEEK_API_HOST") or "http://localhost:4000/v1",
        "default_model": os.getenv("DEEPSEEK_MODEL") or "deepseek-v4-flash-260425",
        "api_key_env": "DEEPSEEK_API_KEY",
        "api_key_default": None,
        "protocol": "openai-chat",
        "verify_ssl": True,
        "timeout": 60.0,
    },
    "mock": {
        "base_url": None,
        "default_model": "mock-model",
        "api_key_env": None,
        "api_key_default": None,
        "protocol": "mock",
        "verify_ssl": True,
        "timeout": 1.0,
    },
}

DEFAULT_FALLBACK_CHAIN = ["opencode", "opencode-gemini", "minimax-local", "spark", "deepseek"]


# ============================================================================
# 6. 统一 LLM 网关 (UnifiedLLMGateway)
# ============================================================================

class UnifiedLLMGateway:
    """全局统一 LLM 网关"""

    def __init__(
        self,
        providers: Optional[Dict[str, Dict[str, Any]]] = None,
        fallback_chain: Optional[List[str]] = None,
        max_budget_tokens: Optional[int] = None,
        default_provider: str = "auto",
        default_timeout: float = 180.0,
    ):
        # 初始化 providers 配置字典
        self.providers: Dict[str, Dict[str, Any]] = {}
        for name, cfg in DEFAULT_PROVIDERS.items():
            self.providers[name] = dict(cfg)
        if providers:
            for name, cfg in providers.items():
                if name in self.providers:
                    self.providers[name].update(cfg)
                else:
                    self.providers[name] = dict(cfg)

        # 降级链读取：优先入参，次选环境变量 LLM_FALLBACK_CHAIN，最后默认 DEFAULT_FALLBACK_CHAIN
        if fallback_chain is not None:
            self.fallback_chain = list(fallback_chain)
        elif os.getenv("LLM_FALLBACK_CHAIN"):
            self.fallback_chain = [p.strip() for p in os.getenv("LLM_FALLBACK_CHAIN").split(",") if p.strip()]
        else:
            self.fallback_chain = list(DEFAULT_FALLBACK_CHAIN)

        # 预算读取：优先入参，次选环境变量 LLM_MAX_BUDGET_TOKENS
        budget = max_budget_tokens
        if budget is None and os.getenv("LLM_MAX_BUDGET_TOKENS"):
            try:
                budget = int(os.getenv("LLM_MAX_BUDGET_TOKENS"))
            except ValueError:
                budget = None

        self.default_provider = default_provider
        self.default_timeout = default_timeout
        self.budget_manager = TokenBudgetManager(max_budget_tokens=budget)
        self._mock_responses: Dict[str, Any] = {}

    def set_mock_response(self, response: Union[str, Dict[str, Any], Callable, Exception]) -> None:
        """设置默认 mock 回复内容（文本、字典、生成函数或异常）"""
        self._mock_responses["default"] = response

    def set_provider_mock(self, provider_name: str, response: Union[str, Dict[str, Any], Callable, Exception]) -> None:
        """针对特定 provider 设置 mock 行为"""
        self._mock_responses[provider_name] = response

    # ------------------------------------------------------------------------
    # 同步调用接口
    # ------------------------------------------------------------------------
    def call(
        self,
        system_prompt: str,
        user_prompt: str,
        model: Optional[str] = None,
        provider: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4000,
        extra_headers: Optional[Dict[str, str]] = None,
        session_id: Optional[str] = None,
        timeout: Optional[float] = None,
        mock_response: Optional[Union[str, Dict[str, Any], Callable]] = None,
        **kwargs: Any,
    ) -> LLMResponse:
        """同步统一 LLM 调用方法"""
        self.budget_manager.pre_check(session_id=session_id)

        target_provider = provider if provider is not None else self.default_provider
        timeout_val = timeout or self.default_timeout

        if target_provider == "auto":
            return self._call_auto_chain_sync(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                extra_headers=extra_headers,
                session_id=session_id,
                timeout=timeout_val,
                mock_response=mock_response,
                **kwargs,
            )

        # 单一指定 Provider 调用
        return self._execute_provider_sync(
            provider_name=target_provider,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            extra_headers=extra_headers,
            session_id=session_id,
            timeout=timeout_val,
            mock_response=mock_response,
            **kwargs,
        )

    # ------------------------------------------------------------------------
    # 异步调用接口
    # ------------------------------------------------------------------------
    async def acall(
        self,
        system_prompt: str,
        user_prompt: str,
        model: Optional[str] = None,
        provider: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: int = 4000,
        extra_headers: Optional[Dict[str, str]] = None,
        session_id: Optional[str] = None,
        timeout: Optional[float] = None,
        mock_response: Optional[Union[str, Dict[str, Any], Callable]] = None,
        **kwargs: Any,
    ) -> LLMResponse:
        """异步统一 LLM 调用方法"""
        self.budget_manager.pre_check(session_id=session_id)

        target_provider = provider if provider is not None else self.default_provider
        timeout_val = timeout or self.default_timeout

        if target_provider == "auto":
            return await self._call_auto_chain_async(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                extra_headers=extra_headers,
                session_id=session_id,
                timeout=timeout_val,
                mock_response=mock_response,
                **kwargs,
            )

        # 单一指定 Provider 调用
        return await self._execute_provider_async(
            provider_name=target_provider,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            extra_headers=extra_headers,
            session_id=session_id,
            timeout=timeout_val,
            mock_response=mock_response,
            **kwargs,
        )

    # ------------------------------------------------------------------------
    # 同步降级链执行
    # ------------------------------------------------------------------------
    def _call_auto_chain_sync(
        self,
        system_prompt: str,
        user_prompt: str,
        model: Optional[str],
        temperature: float,
        max_tokens: int,
        extra_headers: Optional[Dict[str, str]],
        session_id: Optional[str],
        timeout: float,
        mock_response: Optional[Union[str, Dict[str, Any], Callable]],
        **kwargs: Any,
    ) -> LLMResponse:
        errors: Dict[str, Exception] = {}
        for provider_name in self.fallback_chain:
            try:
                logger.debug("Attempting LLM provider in fallback chain: %s", provider_name)
                return self._execute_provider_sync(
                    provider_name=provider_name,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    model=model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    extra_headers=extra_headers,
                    session_id=session_id,
                    timeout=timeout,
                    mock_response=mock_response,
                    **kwargs,
                )
            except BudgetExceededError:
                # 预算超限为控制类异常，禁止降级吞没，直接上抛
                raise
            except Exception as e:
                errors[provider_name] = e
                logger.warning(
                    "LLM auto-fallback: provider '%s' failed (%s: %s), attempting next...",
                    provider_name,
                    type(e).__name__,
                    e,
                )

        raise AllProvidersFailedError(errors)

    # ------------------------------------------------------------------------
    # 异步降级链执行
    # ------------------------------------------------------------------------
    async def _call_auto_chain_async(
        self,
        system_prompt: str,
        user_prompt: str,
        model: Optional[str],
        temperature: float,
        max_tokens: int,
        extra_headers: Optional[Dict[str, str]],
        session_id: Optional[str],
        timeout: float,
        mock_response: Optional[Union[str, Dict[str, Any], Callable]],
        **kwargs: Any,
    ) -> LLMResponse:
        errors: Dict[str, Exception] = {}
        for provider_name in self.fallback_chain:
            try:
                logger.debug("Attempting LLM provider in async fallback chain: %s", provider_name)
                return await self._execute_provider_async(
                    provider_name=provider_name,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    model=model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    extra_headers=extra_headers,
                    session_id=session_id,
                    timeout=timeout,
                    mock_response=mock_response,
                    **kwargs,
                )
            except BudgetExceededError:
                raise
            except Exception as e:
                errors[provider_name] = e
                logger.warning(
                    "LLM auto-fallback: provider '%s' failed in async call (%s: %s), attempting next...",
                    provider_name,
                    type(e).__name__,
                    e,
                )

        raise AllProvidersFailedError(errors)

    # ------------------------------------------------------------------------
    # 单一 Provider 同步执行
    # ------------------------------------------------------------------------
    def _execute_provider_sync(
        self,
        provider_name: str,
        system_prompt: str,
        user_prompt: str,
        model: Optional[str],
        temperature: float,
        max_tokens: int,
        extra_headers: Optional[Dict[str, str]],
        session_id: Optional[str],
        timeout: float,
        mock_response: Optional[Union[str, Dict[str, Any], Callable]],
        **kwargs: Any,
    ) -> LLMResponse:
        cfg = self._resolve_provider_cfg(provider_name)
        protocol = cfg.get("protocol", "openai-chat")
        model_to_use = model or cfg.get("default_model") or "unknown-model"

        start_time = time.perf_counter()

        # Mock Provider
        if protocol == "mock":
            resp = self._handle_mock(
                provider_name=provider_name,
                model_to_use=model_to_use,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                mock_override=mock_response,
                start_time=start_time,
                session_id=session_id,
            )
            return resp

        # HTTP OpenAI 兼容协议
        base_url, api_key = self._extract_endpoint_auth(cfg)
        url = self._format_chat_url(base_url)
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        if extra_headers:
            headers.update(extra_headers)

        body = {
            "model": model_to_use,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        verify_ssl = cfg.get("verify_ssl", False)

        with httpx.Client(verify=verify_ssl, timeout=timeout) as client:
            http_resp = client.post(url, json=body, headers=headers)
            http_resp.raise_for_status()
            data = http_resp.json()

        return self._parse_and_record_response(
            data=data,
            provider_name=provider_name,
            model_to_use=model_to_use,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            start_time=start_time,
            session_id=session_id,
        )

    # ------------------------------------------------------------------------
    # 单一 Provider 异步执行
    # ------------------------------------------------------------------------
    async def _execute_provider_async(
        self,
        provider_name: str,
        system_prompt: str,
        user_prompt: str,
        model: Optional[str],
        temperature: float,
        max_tokens: int,
        extra_headers: Optional[Dict[str, str]],
        session_id: Optional[str],
        timeout: float,
        mock_response: Optional[Union[str, Dict[str, Any], Callable]],
        **kwargs: Any,
    ) -> LLMResponse:
        cfg = self._resolve_provider_cfg(provider_name)
        protocol = cfg.get("protocol", "openai-chat")
        model_to_use = model or cfg.get("default_model") or "unknown-model"

        start_time = time.perf_counter()

        # Mock Provider
        if protocol == "mock":
            return self._handle_mock(
                provider_name=provider_name,
                model_to_use=model_to_use,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                mock_override=mock_response,
                start_time=start_time,
                session_id=session_id,
            )

        # HTTP OpenAI 兼容协议
        base_url, api_key = self._extract_endpoint_auth(cfg)
        url = self._format_chat_url(base_url)
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        if extra_headers:
            headers.update(extra_headers)

        body = {
            "model": model_to_use,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        verify_ssl = cfg.get("verify_ssl", False)

        async with httpx.AsyncClient(verify=verify_ssl, timeout=timeout) as client:
            http_resp = await client.post(url, json=body, headers=headers)
            http_resp.raise_for_status()
            data = http_resp.json()

        return self._parse_and_record_response(
            data=data,
            provider_name=provider_name,
            model_to_use=model_to_use,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            start_time=start_time,
            session_id=session_id,
        )

    # ------------------------------------------------------------------------
    # 辅助与解析逻辑
    # ------------------------------------------------------------------------
    def _resolve_provider_cfg(self, provider_name: str) -> Dict[str, Any]:
        if provider_name not in self.providers:
            raise ValueError(f"Unknown LLM provider: {provider_name!r}")
        return self.providers[provider_name]

    def _extract_endpoint_auth(self, cfg: Dict[str, Any]) -> Tuple[str, str]:
        base_url = cfg.get("base_url")
        key_env = cfg.get("api_key_env")
        api_key = os.getenv(key_env) if key_env else None
        if not api_key:
            api_key = cfg.get("api_key_default")

        if not base_url:
            raise ValueError("Provider config missing base_url")
        if not api_key:
            raise ValueError("Provider config missing API key")
        return base_url, api_key

    def _format_chat_url(self, base_url: str) -> str:
        base = base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def _handle_mock(
        self,
        provider_name: str,
        model_to_use: str,
        system_prompt: str,
        user_prompt: str,
        mock_override: Optional[Union[str, Dict[str, Any], Callable, Exception]],
        start_time: float,
        session_id: Optional[str],
    ) -> LLMResponse:
        """处理 mock 调用与统计"""
        # 判断是否有注入的 mock 行为
        cfg = self.providers.get(provider_name, {})
        target = mock_override
        if target is None:
            target = cfg.get("mock_error")
        if target is None:
            target = cfg.get("mock_response")
        if target is None:
            target = self._mock_responses.get(provider_name)
        if target is None:
            target = self._mock_responses.get("default")

        # 检查是否为异常模拟
        if isinstance(target, Exception):
            raise target

        # 检查是否为 Callable
        if callable(target):
            target = target(system_prompt, user_prompt)

        # 解析 mock 输出与思考
        raw_reasoning: Optional[str] = None
        finish_reason = "stop"

        if isinstance(target, dict):
            raw_content = target.get("content", "")
            raw_reasoning = target.get("reasoning_content") or target.get("reasoning")
            finish_reason = target.get("finish_reason", "stop")
            prompt_tokens = target.get("prompt_tokens")
            completion_tokens = target.get("completion_tokens")
            total_tokens = target.get("total_tokens")
        elif isinstance(target, str):
            raw_content = target
            prompt_tokens = None
            completion_tokens = None
            total_tokens = None
        else:
            raw_content = f"Mock response for: {user_prompt[:60]}"
            prompt_tokens = None
            completion_tokens = None
            total_tokens = None

        clean_content, reasoning_content, raw_text = extract_reasoning_and_content(
            raw_content=raw_content,
            raw_reasoning=raw_reasoning,
        )

        if prompt_tokens is None:
            prompt_tokens = max(1, len(system_prompt + user_prompt) // 4)
        if completion_tokens is None:
            completion_tokens = max(1, len(clean_content + (reasoning_content or "")) // 4)
        if total_tokens is None:
            total_tokens = prompt_tokens + completion_tokens

        duration_s = max(0.001, time.perf_counter() - start_time)

        # 记录 Token 预算
        self.budget_manager.record_usage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            session_id=session_id,
        )

        return LLMResponse(
            content=clean_content,
            reasoning_content=reasoning_content,
            raw_text=raw_text,
            total_tokens=total_tokens,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            duration_s=duration_s,
            provider_used=provider_name,
            model_used=model_to_use,
            finish_reason=finish_reason,
        )

    def _parse_and_record_response(
        self,
        data: Dict[str, Any],
        provider_name: str,
        model_to_use: str,
        system_prompt: str,
        user_prompt: str,
        start_time: float,
        session_id: Optional[str],
    ) -> LLMResponse:
        """解析标准响应并更新 Token 消耗"""
        try:
            choice = data["choices"][0]
            message = choice["message"]
            raw_content = message.get("content") or ""
            raw_reasoning = message.get("reasoning_content") or message.get("reasoning")
            finish_reason = choice.get("finish_reason") or "stop"
        except (KeyError, IndexError, TypeError) as e:
            raise RuntimeError(f"Malformed LLM API response: {e}")

        # 思考剥离与回退
        clean_content, reasoning_content, raw_text = extract_reasoning_and_content(
            raw_content=raw_content,
            raw_reasoning=raw_reasoning,
        )

        if not clean_content.strip():
            raise RuntimeError(f"{provider_name}: received empty content from API")

        usage = data.get("usage", {})
        prompt_tokens = usage.get("prompt_tokens")
        if prompt_tokens is None:
            prompt_tokens = max(1, len(system_prompt + user_prompt) // 4)

        completion_tokens = usage.get("completion_tokens")
        if completion_tokens is None:
            completion_tokens = max(1, len(clean_content + (reasoning_content or "")) // 4)

        total_tokens = usage.get("total_tokens")
        if total_tokens is None:
            total_tokens = prompt_tokens + completion_tokens

        duration_s = max(0.001, time.perf_counter() - start_time)

        # 记录 Token 消耗
        self.budget_manager.record_usage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            session_id=session_id,
        )

        return LLMResponse(
            content=clean_content,
            reasoning_content=reasoning_content,
            raw_text=raw_text,
            total_tokens=total_tokens,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            duration_s=duration_s,
            provider_used=provider_name,
            model_used=data.get("model") or model_to_use,
            finish_reason=finish_reason,
        )


# ============================================================================
# 7. 全局单例管理器
# ============================================================================

_global_gateway: Optional[UnifiedLLMGateway] = None


def get_unified_gateway() -> UnifiedLLMGateway:
    """获取或初始化全局统一 LLM 网关实例"""
    global _global_gateway
    if _global_gateway is None:
        _global_gateway = UnifiedLLMGateway()
    return _global_gateway


def reset_unified_gateway() -> None:
    """重置全局统一 LLM 网关实例"""
    global _global_gateway
    _global_gateway = None
