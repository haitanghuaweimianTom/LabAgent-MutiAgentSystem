"""
Unified LLM Gateway 单元测试
===========================
覆盖:
1. Mock 调用与 Token 统计 (同步与异步)
2. Auto-Fallback 优雅降级机制 (网络异常、HTTP 5xx、429、连续降级、全失败异常)
3. 推理模型思考过程剥离 (Reasoning / Thinking) 与空 content 回退
4. Token 预算管家 (全局预算、会话预算、pre-check 拦截、reset)
5. HTTP 协议解析与 Mock 网络错误
6. 全局单例管理
"""

import asyncio
import logging
from unittest.mock import MagicMock, patch

import httpx
import pytest

from src.llm.gateway import (
    AllProvidersFailedError,
    BudgetExceededError,
    LLMResponse,
    TokenBudgetManager,
    UnifiedLLMGateway,
    extract_reasoning_and_content,
    get_unified_gateway,
    reset_unified_gateway,
)


# ============================================================================
# 1. Mock 调用与 Token 统计测试
# ============================================================================

class TestMockAndTokenUsage:
    """测试 Mock 调用返回值、字典兼容性与 Token 消耗统计"""

    def test_sync_mock_call_basic(self):
        gateway = UnifiedLLMGateway(default_provider="mock")
        resp = gateway.call(
            system_prompt="You are a helpful math solver.",
            user_prompt="Solve 2x + 5 = 15.",
        )

        assert isinstance(resp, LLMResponse)
        assert resp.content.strip() != ""
        assert resp.provider_used == "mock"
        assert resp.model_used == "mock-model"
        assert resp.finish_reason == "stop"
        assert resp.prompt_tokens > 0
        assert resp.completion_tokens > 0
        assert resp.total_tokens == resp.prompt_tokens + resp.completion_tokens
        assert resp.duration_s >= 0.0

        # 测试字典式下标访问兼容性
        assert resp["content"] == resp.content
        assert resp["total_tokens"] == resp.total_tokens

        # 测试序列化
        d = resp.to_dict()
        assert isinstance(d, dict)
        assert d["content"] == resp.content

    @pytest.mark.asyncio
    async def test_async_mock_call_basic(self):
        gateway = UnifiedLLMGateway(default_provider="mock")
        resp = await gateway.acall(
            system_prompt="You are an assistant.",
            user_prompt="Hello async world!",
        )

        assert isinstance(resp, LLMResponse)
        assert "Hello async world!" in resp.content or "Mock response" in resp.content
        assert resp.provider_used == "mock"
        assert resp.total_tokens > 0

    def test_mock_response_custom_string(self):
        gateway = UnifiedLLMGateway(default_provider="mock")
        gateway.set_mock_response("Custom mocked response: x = 5")

        resp = gateway.call(system_prompt="sys", user_prompt="usr")
        assert resp.content == "Custom mocked response: x = 5"
        assert resp.raw_text == "Custom mocked response: x = 5"

    def test_mock_response_custom_dict(self):
        gateway = UnifiedLLMGateway(default_provider="mock")
        custom_data = {
            "content": "Result is 42",
            "reasoning_content": "Calculated 6 * 7 = 42",
            "prompt_tokens": 15,
            "completion_tokens": 8,
            "total_tokens": 23,
            "finish_reason": "stop",
        }
        resp = gateway.call(
            system_prompt="sys",
            user_prompt="usr",
            mock_response=custom_data,
        )

        assert resp.content == "Result is 42"
        assert resp.reasoning_content == "Calculated 6 * 7 = 42"
        assert resp.prompt_tokens == 15
        assert resp.completion_tokens == 8
        assert resp.total_tokens == 23

    def test_mock_response_callable(self):
        gateway = UnifiedLLMGateway(default_provider="mock")
        generator = lambda sys, usr: f"Echo: {usr} (sys={sys})"
        resp = gateway.call(
            system_prompt="sys_A",
            user_prompt="hello_B",
            mock_response=generator,
        )
        assert resp.content == "Echo: hello_B (sys=sys_A)"

    def test_token_usage_tracking_global_and_session(self):
        gateway = UnifiedLLMGateway(default_provider="mock")
        gateway.set_mock_response({"content": "A", "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})

        # 会话 1 调用
        gateway.call(system_prompt="s", user_prompt="u", session_id="sess_1")

        # 会话 2 调用
        gateway.set_mock_response({"content": "B", "prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30})
        gateway.call(system_prompt="s", user_prompt="u", session_id="sess_2")

        # 检查全局统计
        global_usage = gateway.budget_manager.get_usage()
        assert global_usage["total_tokens"] == 45
        assert global_usage["prompt_tokens"] == 30
        assert global_usage["completion_tokens"] == 15
        assert global_usage["request_count"] == 2

        # 检查会话级统计
        sess1_usage = gateway.budget_manager.get_usage(session_id="sess_1")
        assert sess1_usage["total_tokens"] == 15
        assert sess1_usage["request_count"] == 1

        sess2_usage = gateway.budget_manager.get_usage(session_id="sess_2")
        assert sess2_usage["total_tokens"] == 30
        assert sess2_usage["request_count"] == 1

        # 重置会话 1
        gateway.budget_manager.reset(session_id="sess_1")
        assert gateway.budget_manager.get_usage(session_id="sess_1")["total_tokens"] == 0
        # 会话 2 与全局未受影响
        assert gateway.budget_manager.get_usage(session_id="sess_2")["total_tokens"] == 30
        assert gateway.budget_manager.get_usage()["total_tokens"] == 45

        # 全局重置
        gateway.budget_manager.reset()
        assert gateway.budget_manager.get_usage()["total_tokens"] == 0
        assert gateway.budget_manager.get_usage(session_id="sess_2")["total_tokens"] == 0


# ============================================================================
# 2. 多 Provider 优雅降级链 (Auto-Fallback Chain) 测试
# ============================================================================

class TestAutoFallbackChain:
    """测试多 Provider 在 auto 模式下的自动降级与硬故障处理"""

    def test_fallback_on_first_failure(self, caplog):
        """测试第一个 provider 故障时自动切换到下一个 provider"""
        gateway = UnifiedLLMGateway(
            providers={
                "p_broken": {
                    "protocol": "mock",
                    "mock_error": RuntimeError("Network connection reset"),
                },
                "p_healthy": {
                    "protocol": "mock",
                    "mock_response": "Response from p_healthy",
                },
            },
            fallback_chain=["p_broken", "p_healthy"],
        )

        with caplog.at_level(logging.WARNING):
            resp = gateway.call(
                system_prompt="sys",
                user_prompt="usr",
                provider="auto",
            )

        assert resp.provider_used == "p_healthy"
        assert resp.content == "Response from p_healthy"
        # 验证产生了 warning 日志
        assert any("LLM auto-fallback: provider 'p_broken' failed" in record.message for record in caplog.records)

    def test_fallback_chain_multiple_failures(self):
        """测试连续多个 provider 失败，降级到最后的 provider"""
        gateway = UnifiedLLMGateway(
            providers={
                "p1": {"protocol": "mock", "mock_error": httpx.ConnectTimeout("Connect timeout")},
                "p2": {"protocol": "mock", "mock_error": RuntimeError("502 Bad Gateway")},
                "p3": {"protocol": "mock", "mock_error": RuntimeError("429 Too Many Requests")},
                "p4": {"protocol": "mock", "mock_response": "Success at p4"},
            },
            fallback_chain=["p1", "p2", "p3", "p4"],
        )

        resp = gateway.call(system_prompt="sys", user_prompt="usr", provider="auto")
        assert resp.provider_used == "p4"
        assert resp.content == "Success at p4"

    def test_all_providers_failed_raises_error(self):
        """测试所有 provider 均失败时抛出 AllProvidersFailedError"""
        gateway = UnifiedLLMGateway(
            providers={
                "p1": {"protocol": "mock", "mock_error": RuntimeError("p1 err")},
                "p2": {"protocol": "mock", "mock_error": RuntimeError("p2 err")},
            },
            fallback_chain=["p1", "p2"],
        )

        with pytest.raises(AllProvidersFailedError) as exc_info:
            gateway.call(system_prompt="sys", user_prompt="usr", provider="auto")

        err = exc_info.value
        assert "p1" in err.errors
        assert "p2" in err.errors
        assert "All LLM providers in fallback chain failed" in str(err)

    @pytest.mark.asyncio
    async def test_async_fallback_chain(self):
        """测试异步模式下的降级机制"""
        gateway = UnifiedLLMGateway(
            providers={
                "async_p1": {"protocol": "mock", "mock_error": RuntimeError("Async Timeout")},
                "async_p2": {"protocol": "mock", "mock_response": "Async success"},
            },
            fallback_chain=["async_p1", "async_p2"],
        )

        resp = await gateway.acall(system_prompt="sys", user_prompt="usr", provider="auto")
        assert resp.provider_used == "async_p2"
        assert resp.content == "Async success"

    def test_explicit_provider_does_not_fallback(self):
        """显式指定 provider 失败时不应该静默降级，必须直接抛出异常"""
        gateway = UnifiedLLMGateway(
            providers={
                "p_failing": {"protocol": "mock", "mock_error": ValueError("Specific provider error")},
                "p_healthy": {"protocol": "mock", "mock_response": "Should not reach here"},
            },
            fallback_chain=["p_failing", "p_healthy"],
        )

        with pytest.raises(ValueError, match="Specific provider error"):
            gateway.call(system_prompt="sys", user_prompt="usr", provider="p_failing")

    def test_budget_exceeded_not_swallowed_by_fallback(self):
        """预算超限为控制类异常，禁止被 fallback 降级链吞没"""
        gateway = UnifiedLLMGateway(
            providers={
                "p1": {
                    "protocol": "mock",
                    "mock_response": {"content": "Costly call", "total_tokens": 500},
                },
                "p2": {
                    "protocol": "mock",
                    "mock_response": "Fallback",
                },
            },
            fallback_chain=["p1", "p2"],
            max_budget_tokens=200,
        )

        # 调第一次消耗 500 超过 200，应直接抛出 BudgetExceededError，而不是 fallback 到 p2
        with pytest.raises(BudgetExceededError):
            gateway.call(system_prompt="s", user_prompt="u", provider="auto")


# ============================================================================
# 3. 推理模型思考过程剥离与回退 (Reasoning & Thinking Support)
# ============================================================================

class TestReasoningAndThinkingSupport:
    """测试推理模型思维链剥离与空 content 优雅回退"""

    def test_strip_think_tags_basic(self):
        raw = "<think>Let me compute 12 * 12 = 144.</think>The answer is 144."
        clean, reasoning, raw_out = extract_reasoning_and_content(raw)

        assert clean == "The answer is 144."
        assert reasoning == "Let me compute 12 * 12 = 144."
        assert raw_out == raw

    def test_strip_thought_tags_and_multiline(self):
        raw = """<thought>
Step 1: Check constraints.
Step 2: Apply dynamic programming.
</thought>
Here is the optimal strategy for the VRP problem."""
        clean, reasoning, raw_out = extract_reasoning_and_content(raw)

        assert "Step 1: Check constraints." in reasoning
        assert "Step 2: Apply dynamic programming." in reasoning
        assert clean == "Here is the optimal strategy for the VRP problem."
        assert "<thought>" not in clean

    def test_unclosed_think_tag(self):
        """测试未闭合的 <think> 标签（如由于 token 截断）"""
        raw = "<think>Drafting some reasoning that was cut off"
        clean, reasoning, raw_out = extract_reasoning_and_content(raw)

        assert "Drafting some reasoning that was cut off" in reasoning
        # 由于剥离后为空，应优雅兜底，保证 clean 不为空
        assert clean != ""

    def test_strip_natural_language_thinking_prefixes(self):
        raw = """The user wants me to design a mathematical model for bike sharing.
Let me analyze the supply and demand balance first.

【研究问题】共享单车重平衡调度问题
【模型】建立混合整数规划 (MIP) 模型。"""
        clean, reasoning, raw_out = extract_reasoning_and_content(raw)

        assert "The user wants me to" not in clean
        assert "Let me analyze" not in clean
        assert "【研究问题】共享单车重平衡调度问题" in clean
        assert "【模型】建立混合整数规划 (MIP) 模型。" in clean

    def test_empty_content_fallback_to_reasoning(self):
        """测试 API content 为空但 reasoning_content 存在时的优雅回退"""
        raw_content = ""
        raw_reasoning = "Detailed reasoning: The optimal value is lambda = 0.85."
        clean, reasoning, raw_out = extract_reasoning_and_content(raw_content, raw_reasoning)

        # 保证 content 不为空，且包含 reasoning
        assert clean == "Detailed reasoning: The optimal value is lambda = 0.85."
        assert reasoning == "Detailed reasoning: The optimal value is lambda = 0.85."
        assert raw_out == raw_reasoning

    def test_gateway_call_with_reasoning_fallback(self):
        """测试网关在 mock 或 API 返回空 content 时自动补全 content"""
        gateway = UnifiedLLMGateway(default_provider="mock")
        gateway.set_mock_response({
            "content": "",
            "reasoning_content": "Deep reasoning steps leading to conclusion: Success.",
        })

        resp = gateway.call(system_prompt="sys", user_prompt="usr")
        assert resp.content == "Deep reasoning steps leading to conclusion: Success."
        assert resp.reasoning_content == "Deep reasoning steps leading to conclusion: Success."
        assert resp.content.strip() != ""

    def test_content_with_both_think_tags_and_reasoning_field(self):
        """测试既有 think 标签又有外层 reasoning_content 的场景"""
        raw_content = "<think>Tag thinking</think>Final result."
        raw_reasoning = "API reasoning"
        clean, reasoning, _ = extract_reasoning_and_content(raw_content, raw_reasoning)

        assert clean == "Final result."
        assert "API reasoning" in reasoning
        assert "Tag thinking" in reasoning


# ============================================================================
# 4. Token 预算管家 (TokenBudgetManager) 测试
# ============================================================================

class TestTokenBudgetManager:
    """测试全局与会话级 Token 预算限制与拦截"""

    def test_global_budget_exceeded_post_call(self):
        gateway = UnifiedLLMGateway(default_provider="mock", max_budget_tokens=100)

        # 第一次调用消耗 60 tokens (未超)
        gateway.set_mock_response({"content": "A", "total_tokens": 60})
        resp1 = gateway.call(system_prompt="s", user_prompt="u")
        assert resp1.total_tokens == 60

        # 第二次调用消耗 50 tokens (累计 110 > 100，触发超限)
        gateway.set_mock_response({"content": "B", "total_tokens": 50})
        with pytest.raises(BudgetExceededError) as exc_info:
            gateway.call(system_prompt="s", user_prompt="u")

        err = exc_info.value
        assert err.current_tokens == 110
        assert err.budget == 100
        assert "global" in str(err)

    def test_global_budget_pre_check_interception(self):
        """一旦已超限，后续所有调用在 pre_check 阶段直接拦截，不再执行任何网络或模型操作"""
        gateway = UnifiedLLMGateway(default_provider="mock", max_budget_tokens=50)
        gateway.set_mock_response({"content": "A", "total_tokens": 60})

        # 第一次触发超限
        with pytest.raises(BudgetExceededError):
            gateway.call(system_prompt="s", user_prompt="u")

        # 第二次在调用前直接被 pre_check 拦截
        with pytest.raises(BudgetExceededError) as exc_info:
            gateway.call(system_prompt="s", user_prompt="u")
        assert exc_info.value.current_tokens == 60

    def test_session_budget_isolation(self):
        """测试会话级预算拦截与会话间隔离"""
        gateway = UnifiedLLMGateway(default_provider="mock")
        # 设置 session_A 预算为 100
        gateway.budget_manager.set_session_budget("session_A", 100)

        # session_A 消耗 80 (OK)
        gateway.set_mock_response({"content": "A1", "total_tokens": 80})
        gateway.call(system_prompt="s", user_prompt="u", session_id="session_A")

        # session_B 消耗 200 (未设限，正常执行)
        gateway.set_mock_response({"content": "B1", "total_tokens": 200})
        resp_b = gateway.call(system_prompt="s", user_prompt="u", session_id="session_B")
        assert resp_b.total_tokens == 200

        # session_A 再次消耗 30 (累计 110 > 100，拦截)
        gateway.set_mock_response({"content": "A2", "total_tokens": 30})
        with pytest.raises(BudgetExceededError) as exc_info:
            gateway.call(system_prompt="s", user_prompt="u", session_id="session_A")

        assert exc_info.value.session_id == "session_A"
        assert exc_info.value.current_tokens == 110

        # session_B 仍然不受影响
        gateway.set_mock_response({"content": "B2", "total_tokens": 50})
        resp_b2 = gateway.call(system_prompt="s", user_prompt="u", session_id="session_B")
        assert resp_b2.total_tokens == 50

    def test_budget_reset_recovers_execution(self):
        """测试预算重置后可继续调用"""
        gateway = UnifiedLLMGateway(default_provider="mock", max_budget_tokens=50)
        gateway.set_mock_response({"content": "A", "total_tokens": 60})

        with pytest.raises(BudgetExceededError):
            gateway.call(system_prompt="s", user_prompt="u")

        # 重置预算统计
        gateway.budget_manager.reset()
        assert gateway.budget_manager.get_usage()["total_tokens"] == 0

        # 重置后应能正常调用
        gateway.set_mock_response({"content": "Fresh", "total_tokens": 20})
        resp = gateway.call(system_prompt="s", user_prompt="u")
        assert resp.content == "Fresh"


# ============================================================================
# 5. HTTP OpenAI 兼容协议与模拟网络测试
# ============================================================================

class TestHttpProviderExecution:
    """测试真实的 HTTP 调用协议与模拟异常"""

    def test_http_call_sync_success(self):
        """模拟同步 HTTP 成功返回"""
        gateway = UnifiedLLMGateway(
            providers={
                "http_test": {
                    "base_url": "https://api.example.com/v1",
                    "default_model": "test-model-v1",
                    "api_key_default": "sk-test-key",
                    "protocol": "openai-chat",
                }
            }
        )

        fake_http_response = MagicMock()
        fake_http_response.status_code = 200
        fake_http_response.json.return_value = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "<think>Thinking through HTTP</think>HTTP response body",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 25,
                "completion_tokens": 10,
                "total_tokens": 35,
            },
            "model": "test-model-v1",
        }

        with patch("httpx.Client.post", return_value=fake_http_response) as mock_post:
            resp = gateway.call(
                system_prompt="system math prompt",
                user_prompt="user math question",
                provider="http_test",
                extra_headers={"X-Custom-Header": "val123"},
            )

            # 验证请求参数
            assert mock_post.called
            call_kwargs = mock_post.call_args[1]
            assert "X-Custom-Header" in call_kwargs["headers"]
            assert call_kwargs["headers"]["Authorization"] == "Bearer sk-test-key"
            assert call_kwargs["json"]["model"] == "test-model-v1"
            assert call_kwargs["json"]["messages"][0]["content"] == "system math prompt"

            # 验证响应解析
            assert resp.content == "HTTP response body"
            assert resp.reasoning_content == "Thinking through HTTP"
            assert resp.total_tokens == 35
            assert resp.provider_used == "http_test"

    @pytest.mark.asyncio
    async def test_http_call_async_success(self):
        """模拟异步 HTTP 成功返回"""
        gateway = UnifiedLLMGateway(
            providers={
                "async_http_test": {
                    "base_url": "https://api.example.com/v1",
                    "default_model": "async-model",
                    "api_key_default": "sk-async-key",
                    "protocol": "openai-chat",
                }
            }
        )

        fake_http_response = MagicMock()
        fake_http_response.status_code = 200
        fake_http_response.json.return_value = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "Async HTTP success",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10},
        }

        with patch("httpx.AsyncClient.post", return_value=fake_http_response) as mock_post:
            resp = await gateway.acall(
                system_prompt="async sys",
                user_prompt="async usr",
                provider="async_http_test",
            )
            assert resp.content == "Async HTTP success"
            assert resp.total_tokens == 10

    def test_http_fallback_on_429_or_500(self):
        """测试真实 HTTP 客户端返回 429 或 500 时自动降级"""
        gateway = UnifiedLLMGateway(
            providers={
                "http_failing": {
                    "base_url": "https://api.failing.com/v1",
                    "default_model": "fail-model",
                    "api_key_default": "sk-key-1",
                    "protocol": "openai-chat",
                },
                "http_backup": {
                    "protocol": "mock",
                    "mock_response": "Recovered via backup provider",
                },
            },
            fallback_chain=["http_failing", "http_backup"],
        )

        # 模拟 429 Too Many Requests
        request = httpx.Request("POST", "https://api.failing.com/v1/chat/completions")
        response_429 = httpx.Response(status_code=429, request=request)
        error_429 = httpx.HTTPStatusError("Rate limit exceeded", request=request, response=response_429)

        with patch("httpx.Client.post", side_effect=error_429):
            resp = gateway.call(system_prompt="s", user_prompt="u", provider="auto")
            assert resp.provider_used == "http_backup"
            assert resp.content == "Recovered via backup provider"


# ============================================================================
# 6. 单例与全局辅助函数测试
# ============================================================================

class TestGatewaySingleton:
    """测试全局网关单例生命周期"""

    def test_get_and_reset_unified_gateway(self):
        reset_unified_gateway()
        gw1 = get_unified_gateway()
        gw2 = get_unified_gateway()
        assert gw1 is gw2

        reset_unified_gateway()
        gw3 = get_unified_gateway()
        assert gw3 is not gw1

    def test_environment_variable_custom_chain_and_budget(self, monkeypatch):
        """测试从环境变量加载自定义 fallback_chain 与预算"""
        monkeypatch.setenv("LLM_FALLBACK_CHAIN", "mock, minimax")
        monkeypatch.setenv("LLM_MAX_BUDGET_TOKENS", "999")

        gw = UnifiedLLMGateway()
        assert gw.fallback_chain == ["mock", "minimax"]
        assert gw.budget_manager.max_budget_tokens == 999


# ============================================================================
# 7. 边缘与容错场景测试
# ============================================================================

class TestEdgeAndMalformedScenarios:
    """测试边界场景、畸形 API 返回以及极端思考文本"""

    def test_http_malformed_json_fallback(self):
        """模拟上游返回畸形 JSON 导致解析异常时触发 fallback"""
        gateway = UnifiedLLMGateway(
            providers={
                "malformed_p": {
                    "base_url": "https://api.test.com/v1",
                    "default_model": "test",
                    "api_key_default": "key",
                    "protocol": "openai-chat",
                },
                "fallback_mock": {
                    "protocol": "mock",
                    "mock_response": "Handled malformed response",
                },
            },
            fallback_chain=["malformed_p", "fallback_mock"],
        )

        fake_resp = MagicMock()
        fake_resp.status_code = 200
        # 模拟 choices 为空列表
        fake_resp.json.return_value = {"choices": []}

        with patch("httpx.Client.post", return_value=fake_resp):
            resp = gateway.call(system_prompt="s", user_prompt="u", provider="auto")
            assert resp.provider_used == "fallback_mock"
            assert resp.content == "Handled malformed response"

    def test_content_with_code_block_preserving_tags(self):
        """测试正文中带有代码段时正常保留正文代码"""
        raw = """<think>I should write a python function</think>
Here is the code:
```python
def solve():
    return 42
```
End of response."""
        clean, reasoning, raw_out = extract_reasoning_and_content(raw)
        assert reasoning == "I should write a python function"
        assert "def solve():" in clean
        assert "return 42" in clean
        assert "<think>" not in clean

