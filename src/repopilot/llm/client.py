"""Open-weight LLM client and structured tool-call parser (Module 2).

Talks to any OpenAI-compatible ``/chat/completions`` endpoint (OpenRouter, Together,
Ollama, vLLM) and turns the model's reply into a typed :class:`Message`. Tool calls are
recognized in three forms:

1. The native ``tool_calls`` field of the response.
2. Text-embedded ``<tool_call>`` blocks, in either the generic Qwen3 JSON form
   (``<tool_call>{"name": ..., "arguments": {...}}</tool_call>``) or the Qwen3-Coder
   XML form (``<tool_call><function=NAME><parameter=ARG>value</parameter></function>``).
3. Freeform JSON in the content (``{"name": ..., "arguments": ...}``, optionally inside
   a fenced code block, or wrapped as ``{"function": {...}}``).

Provider quirks (verified against each provider's API reference):

- OpenRouter: ``max_completion_tokens`` (``max_tokens`` is marked deprecated).
- Together: ``max_tokens`` only.
- Ollama: ``max_tokens`` only, and ``tool_choice`` is not supported, so it is never sent
  (VERIFICATION_FINDINGS F11b).
- Vercel AI Gateway: ``max_tokens``, ``tools`` and ``tool_choice`` (listed in the model's
  ``supported_parameters`` from ``GET /v1/models``). Its key is read from
  ``AI_GATEWAY_API_KEY``, never from ``REPOPILOT_API_KEY`` (VERIFICATION_FINDINGS F19).
"""

from __future__ import annotations

import ast
import asyncio
import json
import logging
import os
import re
import time
import uuid
from types import TracebackType
from typing import Any

import httpx
from tenacity import (
    AsyncRetrying,
    RetryError,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)
from tenacity.wait import wait_base

from repopilot.exceptions import ModelError
from repopilot.llm.codex import ENDPOINT, PROVIDER, CodexCLI
from repopilot.models import Message, MessageRole, ModelConfig, ToolCall, ToolDefinition

logger = logging.getLogger(__name__)

API_KEY_ENV_VAR = "REPOPILOT_API_KEY"
# Providers whose key lives in their own env var, so another provider's key is never sent.
PROVIDER_API_KEY_ENV_VARS = {"vercel": "AI_GATEWAY_API_KEY"}


def api_key_env_var(provider: str) -> str:
    """The environment variable holding the API key for ``provider``."""
    return PROVIDER_API_KEY_ENV_VARS.get(provider, API_KEY_ENV_VAR)


# Transient statuses worth retrying. 429/500/502/503 come from the plan; 408, 504, 524 and
# 529 are documented by OpenRouter or Together as timeout/overload conditions.
RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504, 524, 529})

# Key used in ToolCall.arguments when the model's arguments could not be parsed as JSON.
# The router turns this into an error the model can see and correct.
INVALID_ARGUMENTS_KEY = "__invalid_arguments__"

# Providers whose API takes `max_completion_tokens`; everyone else gets `max_tokens`.
_MAX_COMPLETION_TOKENS_PROVIDERS = frozenset({"openrouter"})
# Providers that reject or ignore `tool_choice`.
_NO_TOOL_CHOICE_PROVIDERS = frozenset({"ollama"})
_TOOL_CHOICE_MODES = frozenset({"auto", "none", "required"})

_TOOL_CALL_BLOCK_RE = re.compile(r"<tool_call>(.*?)</tool_call>", re.DOTALL)
_FUNCTION_RE = re.compile(r"<function=([^>\s]+)\s*>(.*?)(?:</function>|$)", re.DOTALL)
_PARAMETER_RE = re.compile(
    r"<parameter=([^>\s]+)\s*>(.*?)(?:</parameter>|(?=<parameter=)|(?=</function>)|$)",
    re.DOTALL,
)
_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*\n(.*?)```", re.DOTALL)

_JSON_TYPE_CHECKS: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list,),
    "object": (dict,),
}


class _RetryableError(Exception):
    """A transient failure that should be retried.

    ``retry_after`` is the wait in seconds the server asked for (429 ``retry-after``
    header, or "Retry after Ns" in the body), if any.
    """

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


# Longest server-requested wait honored before a retry; longer requests use the cap.
MAX_RETRY_AFTER_SECONDS = 120.0
_RETRY_AFTER_TEXT_RE = re.compile(r"retry after (\d+(?:\.\d+)?)\s*s", re.IGNORECASE)


def retry_after_seconds(response: httpx.Response) -> float | None:
    """The wait a 429/503 response asks for: ``retry-after`` header, else body text."""
    header = response.headers.get("retry-after", "").strip()
    try:
        if header:
            return max(0.0, float(header))
    except ValueError:
        pass  # An HTTP-date; fall back to the body.
    match = _RETRY_AFTER_TEXT_RE.search(response.text)
    return float(match.group(1)) if match else None


class wait_retry_after(wait_base):
    """Wait what the server asked for (capped); otherwise defer to ``fallback``."""

    def __init__(self, fallback: wait_base, cap: float = MAX_RETRY_AFTER_SECONDS) -> None:
        self.fallback = fallback
        self.cap = cap

    def __call__(self, retry_state: Any) -> float:
        exc = retry_state.outcome.exception() if retry_state.outcome else None
        if isinstance(exc, _RetryableError) and exc.retry_after is not None:
            return min(exc.retry_after, self.cap)
        return float(self.fallback(retry_state))


class LLMClient:
    """Async client for open-weight LLMs with tool-call parsing."""

    def __init__(
        self,
        config: ModelConfig,
        *,
        http_client: httpx.AsyncClient | None = None,
        max_attempts: int = 5,
        retry_wait: wait_base | None = None,
        timeout_seconds: float = 120.0,
    ) -> None:
        """Create a client.

        Args:
            config: Model endpoint settings.
            http_client: Optional pre-built httpx client (tests inject one with a
                MockTransport). If omitted, the client creates and owns one.
            max_attempts: Total attempts per chat call, including the first.
            retry_wait: Tenacity wait strategy between attempts. Defaults to exponential
                backoff from 1s up to 30s.
            timeout_seconds: Per-request HTTP timeout.
        """
        self.config = config
        self.codex = CodexCLI(config) if config.provider.lower() == PROVIDER else None
        self._owns_http_client = http_client is None and self.codex is None
        self._http = http_client
        if self._owns_http_client:
            self._http = httpx.AsyncClient(timeout=timeout_seconds)
        self._max_attempts = max_attempts
        self._retry_wait = retry_wait or wait_retry_after(
            wait_exponential(multiplier=1, min=1, max=30)
        )
        self._last_request_start: float | None = None

    # --- Lifecycle ---

    async def aclose(self) -> None:
        """Close the underlying HTTP client if this instance created it."""
        if self._owns_http_client and self._http is not None:
            await self._http.aclose()

    async def __aenter__(self) -> LLMClient:
        """Enter an async context; the HTTP client is closed on exit."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Close the HTTP client."""
        await self.aclose()

    # --- Request building ---

    @property
    def endpoint(self) -> str:
        """The full chat completions URL."""
        if self.codex:
            return ENDPOINT
        return self.config.base_url.rstrip("/") + "/chat/completions"

    def _headers(self) -> dict[str, str]:
        """Request headers. The API key falls back to the provider's env var."""
        if self.codex:
            return {}
        headers = {"Content-Type": "application/json"}
        api_key = self.config.api_key or os.environ.get(api_key_env_var(self.config.provider), "")
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    def format_tools_for_model(self, tools: list[ToolDefinition]) -> list[dict[str, Any]]:
        """Convert internal ToolDefinitions to the OpenAI-compatible ``tools`` format."""
        formatted: list[dict[str, Any]] = []
        for tool in tools:
            properties: dict[str, Any] = {}
            required: list[str] = []
            for param in tool.parameters:
                prop: dict[str, Any] = {"type": param.type, "description": param.description}
                if param.enum is not None:
                    prop["enum"] = list(param.enum)
                properties[param.name] = prop
                if param.required:
                    required.append(param.name)
            formatted.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": {
                            "type": "object",
                            "properties": properties,
                            "required": required,
                        },
                    },
                }
            )
        return formatted

    @staticmethod
    def format_messages(messages: list[Message]) -> list[dict[str, Any]]:
        """Convert typed Messages to OpenAI-compatible message dicts."""
        out: list[dict[str, Any]] = []
        for msg in messages:
            item: dict[str, Any] = {"role": msg.role.value, "content": msg.content}
            if msg.role is MessageRole.ASSISTANT and msg.tool_calls:
                item["tool_calls"] = [
                    {
                        "id": call.call_id,
                        "type": "function",
                        "function": {
                            "name": call.tool_name,
                            "arguments": json.dumps(call.arguments),
                        },
                    }
                    for call in msg.tool_calls
                ]
            if msg.role is MessageRole.TOOL and msg.tool_call_id is not None:
                item["tool_call_id"] = msg.tool_call_id
            out.append(item)
        return out

    def build_payload(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        tool_choice: str = "auto",
    ) -> dict[str, Any]:
        """Build the JSON request body for the configured provider.

        Args:
            messages: Conversation so far.
            tools: Tools to offer the model. When empty, neither ``tools`` nor
                ``tool_choice`` is sent.
            tool_choice: "auto", "none", "required", or the name of a single tool to force.
        """
        provider = self.config.provider.lower()
        payload: dict[str, Any] = {
            "model": self.config.model_name,
            "messages": self.format_messages(messages),
        }
        if not self.codex:
            payload["temperature"] = self.config.temperature
        token_field = (
            "max_completion_tokens"
            if provider in _MAX_COMPLETION_TOKENS_PROVIDERS
            else "max_tokens"
        )
        payload[token_field] = (
            getattr(self, "completion_cap", None) or self.config.max_completion_tokens
        )
        if tools:
            payload["tools"] = self.format_tools_for_model(tools)
            if provider not in _NO_TOOL_CHOICE_PROVIDERS:
                if tool_choice in _TOOL_CHOICE_MODES:
                    payload["tool_choice"] = tool_choice
                else:
                    payload["tool_choice"] = {
                        "type": "function",
                        "function": {"name": tool_choice},
                    }
        return payload

    # --- Chat ---

    async def chat(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        tool_choice: str = "auto",
        *,
        prepared_payload: dict[str, Any] | None = None,
    ) -> tuple[Message, int, int, float]:
        """Send a chat completion request.

        Transient failures (see ``RETRYABLE_STATUS_CODES``, timeouts, connection errors)
        are retried with backoff up to ``max_attempts`` times. Anything else, or running
        out of attempts, raises :class:`ModelError`.

        Returns:
            (assistant_message, prompt_tokens, completion_tokens, duration_ms). The message
            has ``tool_calls`` set when the model called tools, else ``tool_calls=None``.
            ``duration_ms`` covers all attempts.
        """
        payload = (
            prepared_payload
            if prepared_payload is not None
            else self.build_payload(messages, tools, tool_choice)
        )
        start = time.perf_counter()
        if self.codex:
            self.transport_retries = 0
            self.codex.metadata = {}
            await self._pace()
            stop = getattr(self, "campaign_stop", None)
            if stop and stop.is_set():
                raise ModelError("Codex campaign paused")
            try:
                message, prompt, completion = await self.codex.complete(payload, tools)
            except (ModelError, asyncio.CancelledError):
                if stop:
                    stop.set()
                raise
            return message, prompt, completion, (time.perf_counter() - start) * 1000
        try:
            async for attempt in AsyncRetrying(
                stop=stop_after_attempt(self._max_attempts),
                wait=self._retry_wait,
                retry=retry_if_exception_type(_RetryableError),
                reraise=False,
            ):
                with attempt:
                    self.transport_retries = attempt.retry_state.attempt_number - 1
                    if getattr(self, "campaign_stop", None) and self.campaign_stop.is_set():
                        raise ModelError("HTTP 402: campaign paused")
                    await self._pace()
                    if getattr(self, "campaign_stop", None) and self.campaign_stop.is_set():
                        raise ModelError("HTTP 402: campaign paused")
                    raw = await self._post_once(payload)
        except RetryError as err:
            last = err.last_attempt.exception()
            raise ModelError(
                f"LLM request failed after {self._max_attempts} attempts: {last}"
            ) from last
        duration_ms = (time.perf_counter() - start) * 1000.0

        choices = raw.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise ModelError(f"LLM response has no choices: {_snippet(raw)}")
        raw_message = choices[0].get("message") or {}
        content = raw_message.get("content") or ""

        calls = self.parse_tool_calls(raw, tools)
        if calls and not raw_message.get("tool_calls"):
            # Calls were parsed out of the text: drop the markup from the visible content.
            content = _TOOL_CALL_BLOCK_RE.sub("", content).strip()
        for call in calls:
            for warning in self.validate_tool_call(call, tools or []):
                logger.warning("Tool call schema mismatch: %s", warning)

        usage = raw.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        if not usage:
            logger.warning("LLM response has no usage field; token counts recorded as 0")

        message = Message(
            role=MessageRole.ASSISTANT,
            content=content,
            tool_calls=calls or None,
        )
        return message, prompt_tokens, completion_tokens, duration_ms

    async def _pace(self) -> None:
        """Keep request starts at least ``min_request_interval_seconds`` apart."""
        interval = self.config.min_request_interval_seconds
        now = time.monotonic()
        if interval > 0 and self._last_request_start is not None:
            remaining = self._last_request_start + interval - now
            if remaining > 0:
                await asyncio.sleep(remaining)
                now = time.monotonic()
        self._last_request_start = now

    async def review_once(self, payload: dict, receipt: dict) -> str:
        """One content-only dispatch. Never use chat's tool parser or retry loop."""
        if "tools" in payload or "tool_choice" in payload:
            raise ValueError("review cannot use tools")
        if self.codex:
            transport = CodexCLI(self.config)
            try:
                msg, _, _ = await transport.complete(payload, [])
            finally:
                receipt.update(transport.metadata)
            if msg.tool_calls:
                raise ValueError("unexpected action")
            return msg.content
        try:
            body = await self._post_once(payload, strict=True)
        except _RetryableError:
            raise ModelError("Review transport unavailable") from None
        usage = body.get("usage")
        if isinstance(usage, dict):
            receipt.update(
                input_tokens=usage.get("prompt_tokens"),
                output_tokens=usage.get("completion_tokens"),
            )
        choices = body.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise ValueError("invalid review choices")
        message = choices[0].get("message")
        if (
            not isinstance(message, dict)
            or message.get("role", "assistant") != "assistant"
            or any(message.get(k) is not None for k in ("tool_calls", "function_call", "refusal"))
            or choices[0].get("finish_reason") not in (None, "stop")
        ):
            raise ValueError("invalid review envelope")
        return message.get("content")

    async def _post_once(self, payload: dict[str, Any], *, strict: bool = False) -> dict[str, Any]:
        """Make one HTTP attempt. Raises _RetryableError for transient failures."""
        if self.codex or self._http is None:
            raise ModelError("HTTP transport unavailable")
        try:
            response = await self._http.post(self.endpoint, json=payload, headers=self._headers())
        except (httpx.TimeoutException, httpx.TransportError) as err:
            raise _RetryableError(f"{type(err).__name__}: {err}") from err

        if response.status_code in RETRYABLE_STATUS_CODES:
            raise _RetryableError(
                f"HTTP {response.status_code}: {_snippet(response.text)}",
                retry_after=retry_after_seconds(response),
            )
        if response.status_code == 402:
            if getattr(self, "campaign_stop", None):
                self.campaign_stop.set()
            raise ModelError("HTTP 402: provider credit unavailable")
        if response.status_code >= 400:
            raise ModelError(f"HTTP {response.status_code}: {_snippet(response.text)}")
        try:
            if strict:
                from repopilot.llm.codex import _object

                body = _object(response.content)
            else:
                body = response.json()
        except ValueError as err:
            raise ModelError(f"LLM response is not JSON: {_snippet(response.text)}") from err
        if not isinstance(body, dict):
            raise ModelError(f"LLM response is not a JSON object: {_snippet(body)}")

        # Some gateways return HTTP 200 with an error object instead of choices.
        if "error" in body and not body.get("choices"):
            error = body["error"] if isinstance(body["error"], dict) else {"message": body["error"]}
            code = error.get("code")
            if str(code) == "402":
                if getattr(self, "campaign_stop", None):
                    self.campaign_stop.set()
                raise ModelError("HTTP 402: provider credit unavailable")
            if isinstance(code, int) and code in RETRYABLE_STATUS_CODES:
                raise _RetryableError(f"Provider error {code}: {_snippet(error)}")
            raise ModelError(f"Provider error: {_snippet(error)}")
        return body

    # --- Parsing ---

    def parse_tool_calls(
        self, raw_response: dict[str, Any], tools: list[ToolDefinition] | None = None
    ) -> list[ToolCall]:
        """Parse tool calls from the model's raw response.

        Handles, in order of precedence:

        - The native OpenAI ``tool_calls`` field.
        - Text-embedded ``<tool_call>`` blocks (Qwen3 JSON form or Qwen3-Coder XML form).
        - Freeform JSON function calls in the content (DeepSeek style).

        Args:
            raw_response: Full API response (with ``choices``) or a bare message dict.
            tools: Tools offered to the model. Used to convert Qwen3-Coder parameter
                values to their schema types and, for freeform JSON, to accept only
                objects naming a known tool. Optional.

        Returns:
            Parsed calls; an empty list when there are none. Calls without an ID get a
            generated ``call_<hex>`` ID.
        """
        message = raw_response
        if "choices" in raw_response:
            choices = raw_response.get("choices") or []
            message = (choices[0].get("message") if choices else None) or {}

        native = message.get("tool_calls") or []
        if native:
            return [c for c in (_parse_native_call(item) for item in native) if c is not None]

        content = message.get("content") or ""
        if not isinstance(content, str) or not content.strip():
            return []
        schema = {t.name: t for t in tools or []}

        calls = _parse_tagged_calls(content, schema)
        if calls:
            return calls
        return _parse_freeform_json_calls(content, schema)

    @staticmethod
    def validate_tool_call(call: ToolCall, tools: list[ToolDefinition]) -> list[str]:
        """Check a parsed call against the tool schemas (best effort).

        Returns:
            Human-readable problems: unknown tool, unparseable arguments, missing
            required parameters, unexpected parameters, or wrong JSON types. Empty when
            the call matches, or when no tools were offered.
        """
        if not tools:
            return []
        tool = next((t for t in tools if t.name == call.tool_name), None)
        if tool is None:
            return [f"unknown tool '{call.tool_name}'"]
        if INVALID_ARGUMENTS_KEY in call.arguments:
            return [f"{call.tool_name}: arguments are not valid JSON"]

        problems: list[str] = []
        params = {p.name: p for p in tool.parameters}
        for param in tool.parameters:
            if param.required and param.name not in call.arguments:
                problems.append(f"{call.tool_name}: missing required parameter '{param.name}'")
        for name, value in call.arguments.items():
            param = params.get(name)
            if param is None:
                problems.append(f"{call.tool_name}: unexpected parameter '{name}'")
                continue
            expected = _JSON_TYPE_CHECKS.get(param.type)
            if expected is None:
                continue
            bool_as_number = isinstance(value, bool) and param.type in {"integer", "number"}
            if not isinstance(value, expected) or bool_as_number:
                problems.append(
                    f"{call.tool_name}: parameter '{name}' should be {param.type}, "
                    f"got {type(value).__name__}"
                )
            elif param.enum is not None and value not in param.enum:
                problems.append(f"{call.tool_name}: parameter '{name}' must be one of {param.enum}")
        return problems


# --- Module-level parsing helpers ---


def _new_call_id() -> str:
    """Generate an ID for a tool call that arrived without one."""
    return f"call_{uuid.uuid4().hex[:12]}"


def _snippet(value: Any, limit: int = 300) -> str:
    """Short printable form of a value for error messages."""
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text if len(text) <= limit else text[:limit] + "..."


def _normalize_arguments(raw: Any) -> dict[str, Any]:
    """Turn a tool call's arguments (JSON string, dict, or None) into a dict."""
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {INVALID_ARGUMENTS_KEY: raw}
        if isinstance(parsed, dict):
            return parsed
        return {INVALID_ARGUMENTS_KEY: raw}
    return {INVALID_ARGUMENTS_KEY: repr(raw)}


def _parse_native_call(item: Any) -> ToolCall | None:
    """Parse one entry of a native ``tool_calls`` list."""
    if not isinstance(item, dict):
        return None
    function = item.get("function") or {}
    name = function.get("name") if isinstance(function, dict) else None
    if not name:
        logger.warning("Ignoring native tool call without a function name: %s", _snippet(item))
        return None
    return ToolCall(
        tool_name=name,
        arguments=_normalize_arguments(function.get("arguments")),
        call_id=str(item.get("id") or _new_call_id()),
    )


def _call_from_json_object(obj: Any) -> ToolCall | None:
    """Build a ToolCall from a JSON object in any supported shape, else None."""
    if not isinstance(obj, dict):
        return None
    if isinstance(obj.get("function"), dict):  # {"type": "function", "function": {...}}
        inner = obj["function"]
        name = inner.get("name")
        args = inner.get("arguments", inner.get("parameters"))
        call_id = obj.get("id")
    else:
        name = obj.get("name")
        args = obj.get("arguments", obj.get("parameters"))
        call_id = obj.get("id")
    if not isinstance(name, str) or not name:
        return None
    return ToolCall(
        tool_name=name,
        arguments=_normalize_arguments(args),
        call_id=str(call_id or _new_call_id()),
    )


def _convert_coder_value(raw: str, param_type: str | None) -> Any:
    """Convert a Qwen3-Coder ``<parameter>`` value to its schema type (like vLLM's parser)."""
    # The template wraps values in newlines; strip exactly one on each side.
    value = raw[1:] if raw.startswith("\n") else raw
    value = value[:-1] if value.endswith("\n") else value
    if value.strip() == "null":
        return None
    try:
        if param_type == "integer":
            return int(value.strip())
        if param_type == "number":
            number = float(value.strip())
            return int(number) if number.is_integer() else number
        if param_type == "boolean":
            lowered = value.strip().lower()
            if lowered in {"true", "false"}:
                return lowered == "true"
            return value
        if param_type in {"object", "array"}:
            try:
                return json.loads(value)
            except json.JSONDecodeError:
                return ast.literal_eval(value.strip())
    except (ValueError, SyntaxError):
        return value  # Leave as text; validate_tool_call will flag the type mismatch.
    return value


def _parse_coder_function(name: str, body: str, schema: dict[str, ToolDefinition]) -> ToolCall:
    """Parse the body of a Qwen3-Coder ``<function=NAME>`` block."""
    tool = schema.get(name)
    types = {p.name: p.type for p in tool.parameters} if tool else {}
    arguments = {
        pname: _convert_coder_value(pvalue, types.get(pname))
        for pname, pvalue in _PARAMETER_RE.findall(body)
    }
    return ToolCall(tool_name=name, arguments=arguments, call_id=_new_call_id())


def _parse_tagged_calls(content: str, schema: dict[str, ToolDefinition]) -> list[ToolCall]:
    """Parse ``<tool_call>`` blocks (JSON or Qwen3-Coder XML), or bare ``<function=>``."""
    calls: list[ToolCall] = []
    blocks = _TOOL_CALL_BLOCK_RE.findall(content)
    if not blocks and "<function=" in content:
        blocks = [content]  # Qwen3-Coder output that lost its <tool_call> wrapper.
    for block in blocks:
        inner = block.strip()
        if inner.startswith("{"):
            try:
                call = _call_from_json_object(json.loads(inner))
            except json.JSONDecodeError:
                logger.warning("Unparseable JSON in <tool_call> block: %s", _snippet(inner))
                continue
            if call is not None:
                calls.append(call)
            continue
        for name, body in _FUNCTION_RE.findall(inner):
            calls.append(_parse_coder_function(name, body, schema))
    return calls


def _iter_json_values(text: str) -> list[Any]:
    """Find every top-level JSON object or array embedded in free text."""
    decoder = json.JSONDecoder()
    values: list[Any] = []
    pos = 0
    while pos < len(text):
        starts = [i for i in (text.find("{", pos), text.find("[", pos)) if i != -1]
        if not starts:
            break
        start = min(starts)
        try:
            value, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            pos = start + 1
            continue
        values.append(value)
        pos = end
    return values


def _parse_freeform_json_calls(content: str, schema: dict[str, ToolDefinition]) -> list[ToolCall]:
    """Parse JSON function calls written in the content (fenced or bare).

    When tools are known, only objects naming one of them count, so ordinary JSON in the
    model's prose is not mistaken for a call.
    """
    fenced = _FENCED_JSON_RE.findall(content)
    candidates: list[Any] = []
    for chunk in fenced or [content]:
        candidates.extend(_iter_json_values(chunk))

    calls: list[ToolCall] = []
    for value in candidates:
        for obj in value if isinstance(value, list) else [value]:
            call = _call_from_json_object(obj)
            if call is None:
                continue
            if schema:
                if call.tool_name not in schema:
                    continue
            elif not ("arguments" in obj or "parameters" in obj or "function" in obj):
                continue  # Without schemas, require an explicit arguments field.
            calls.append(call)
    return calls
