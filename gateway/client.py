"""OpenClaw Gateway 客户端 - 用于学习群管理"""

import json
import asyncio
from typing import Optional, Dict, Any

import aiohttp
from astrbot.api import logger


class OpenClawClient:
    """OpenClaw Gateway HTTP 客户端"""

    def __init__(self, gateway_url: str, agent_id: str, auth_token: str = "", timeout: int = 120):
        self.gateway_url = gateway_url.rstrip("/")
        self.agent_id = agent_id
        self.auth_token = auth_token
        self.timeout = timeout

    def _build_headers(self, session_key: str) -> Dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "x-openclaw-agent-id": self.agent_id,
            "x-openclaw-session-key": session_key,
        }
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"
        return headers

    async def send_message(self, message: str, session_key: str) -> Optional[str]:
        """发送消息到 OpenClaw 并获取 AI 响应"""
        url = f"{self.gateway_url}/v1/responses"
        headers = self._build_headers(session_key)
        payload = {
            "model": f"openclaw:{self.agent_id}",
            "input": message,
            "user": session_key,
            "stream": True,
        }

        logger.info(f"[study_manager] 📤 发送到 OpenClaw: {message[:80]}")

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    url, json=payload, headers=headers,
                    timeout=aiohttp.ClientTimeout(total=self.timeout),
                ) as response:
                    if response.status != 200:
                        error_text = await response.text()
                        logger.error(f"[study_manager] API 错误: {response.status} - {error_text[:200]}")
                        return None
                    return await self._parse_sse(response)
        except asyncio.TimeoutError:
            logger.error(f"[study_manager] 请求超时 ({self.timeout}s)")
            return None
        except Exception as e:
            logger.error(f"[study_manager] 请求错误: {e}", exc_info=True)
            return None

    async def _parse_sse(self, response: aiohttp.ClientResponse) -> Optional[str]:
        """解析 SSE 流式响应"""
        accumulated = ""
        final_text = ""
        buffer = ""

        async for chunk in response.content.iter_any():
            if not chunk:
                continue
            buffer += chunk.decode("utf-8", errors="ignore")

            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                line = line.strip()
                if not line or line.startswith("event:") or line == "data: [DONE]":
                    continue
                if line.startswith("data: "):
                    try:
                        data = json.loads(line[6:])
                        dtype = data.get("type", "")
                        if dtype == "response.output_text.delta":
                            accumulated += data.get("delta", "")
                        elif dtype == "response.output_text.done":
                            text = data.get("text", "")
                            if len(text) >= len(accumulated):
                                accumulated = text
                        elif dtype == "response.completed":
                            # 从完整响应中提取文本
                            resp = data.get("response", {})
                            for item in resp.get("output", []):
                                if item.get("type") == "message":
                                    for c in item.get("content", []):
                                        if c.get("type") == "output_text":
                                            final_text = c.get("text", "")
                    except json.JSONDecodeError:
                        continue

        return final_text if final_text else (accumulated or None)
