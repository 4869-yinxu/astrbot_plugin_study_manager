"""
智能学习群管理插件

功能：
- 自动分析群管理员/群主消息（作业、考试、任务）
- 自动创建备忘录
- 定时天气提醒
- 每日总结（私聊发送给管理员）
- 截止日期提前提醒
- 仅@回复（在学习群中只响应 @ 提及的消息）
- 任务创建监控（检测任务创建关键词并私信管理员）
"""

import asyncio
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Optional

from astrbot.api import logger
from astrbot.api.all import *
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools, register
from astrbot.core.message.components import Plain

from .gateway.client import OpenClawClient
from .store.memo_store import MemoStore
from .scheduler.scheduler import TaskScheduler
from . import prompts


@register(
    "astrbot_plugin_study_manager",
    "4869-yinxu",
    "智能学习群管理插件 - 作业提醒、天气播报、备忘录管理",
    "1.0.0",
)
class StudyManagerPlugin(Star):

    def __init__(self, context: Context, config: dict = None):
        super().__init__(context, config)
        self.config = config or {}

        # 读取配置
        gateway_url = self._cfg("openclaw_gateway_url", "http://host.docker.internal:18789")
        agent_id = self._cfg("openclaw_agent_id", "clawdbotbot")
        auth_token = self._cfg("gateway_auth_token", "")
        timeout = self._cfg("timeout", 120)

        self.admin_qq_ids = self._cfg("admin_qq_ids", ["2337302325"])
        self.study_groups = [str(g) for g in self._cfg("study_groups", ["1146721829"])]
        self.default_city = self._cfg("default_city", "重庆市忠县")
        self.weather_hour = self._cfg("weather_cron_hour", 7)
        self.weather_minute = self._cfg("weather_cron_minute", 0)
        self.summary_hour = self._cfg("summary_cron_hour", 21)
        self.summary_minute = self._cfg("summary_cron_minute", 0)

        # 解析天气群配置: {群号: [城市列表]}
        self.weather_groups = self._parse_weather_groups()

        # 初始化组件
        self.client = OpenClawClient(
            gateway_url=gateway_url,
            agent_id=agent_id,
            auth_token=auth_token,
            timeout=timeout,
        )

        # 数据库路径
        data_dir = os.path.join(os.path.dirname(__file__), "data")
        self.store = MemoStore(os.path.join(data_dir, "study_manager.db"))

        # 调度器
        self.scheduler = TaskScheduler()

        # 群管理员/群主缓存: {group_id: set(user_id)}
        self._group_admins_cache: dict[str, set] = {}

        # 启动调度器（延迟启动，等事件循环就绪）
        asyncio.get_event_loop().call_soon(lambda: asyncio.ensure_future(self._setup_scheduler()))

        logger.info(
            f"[study_manager] 初始化完成 - 学习群: {self.study_groups}, "
            f"天气群: {dict(self.weather_groups)}, 管理员: {self.admin_qq_ids}, 默认城市: {self.default_city}"
        )

    def _cfg(self, key: str, default):
        if isinstance(self.config, dict):
            return self.config.get(key, default)
        return getattr(self.config, key, default)

    def _parse_weather_groups(self) -> dict:
        """解析天气群配置，返回 {群号: [城市列表]}"""
        raw = self._cfg("weather_groups", "{}")
        if isinstance(raw, dict):
            # 已经是 dict（WebUI 可能直接传 dict）
            return {str(k): v for k, v in raw.items()}
        if isinstance(raw, str):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    return {str(k): v for k, v in parsed.items()}
            except json.JSONDecodeError:
                pass
        # 兼容旧格式（纯列表）
        if isinstance(raw, list):
            return {str(g): [self.default_city] for g in raw}
        return {}

    async def _setup_scheduler(self):
        """启动定时任务"""
        await self.scheduler.start()

        # 天气提醒
        self.scheduler.schedule_daily(
            "weather", self.weather_hour, self.weather_minute,
            self._task_weather,
        )
        # 每日总结
        self.scheduler.schedule_daily(
            "daily_summary", self.summary_hour, self.summary_minute,
            self._task_daily_summary,
        )
        # 截止日期提醒 - 每小时检查一次
        self.scheduler.schedule_interval(
            "deadline_check", 3600, self._task_deadline_check,
        )
        # 旧消息清理 - 每天凌晨 3 点
        self.scheduler.schedule_daily(
            "cleanup", 3, 0, self._task_cleanup,
        )

        logger.info("[study_manager] 定时任务已注册")

    # ==================== 消息处理 ====================

    def _is_mentioned(self, event: AstrMessageEvent) -> bool:
        """检查消息是否 @ 了机器人"""
        # 检查消息组件中是否有 At 类型
        if hasattr(event, 'message_obj') and event.message_obj:
            for component in event.message_obj:
                # 检查是否为 At 类型的消息组件
                if hasattr(component, '__class__') and component.__class__.__name__ == 'At':
                    if hasattr(component, 'target') or hasattr(component, 'qq'):
                        return True
        
        # 备用方案：检查消息文本中是否包含 @
        message_str = event.message_str
        if '@' in message_str or '＠' in message_str:
            return True
        
        return False
    
    def _contains_task_creation(self, message: str) -> bool:
        """检查消息是否包含创建任务的关键词"""
        task_keywords = [
            "创建任务", "新建任务", "添加任务", "已创建任务", 
            "任务已创建", "成功创建任务", "task created", "create task"
        ]
        message_lower = message.lower()
        for keyword in task_keywords:
            if keyword.lower() in message_lower:
                return True
        return False
    
    async def _notify_admin_task_creation(self, group_id: str, sender_id: str, message: str):
        """通知管理员有创建任务的提示"""
        if not self.admin_qq_ids:
            return
        
        notification = f"[任务创建提示]\n群号: {group_id}\n发送者: {sender_id}\n\n{message[:500]}"
        
        for admin_id in self.admin_qq_ids:
            try:
                await self.context.send_message(
                    target_id=admin_id,
                    message=[Plain(notification)],
                    message_type=EventMessageType.FRIEND_MESSAGE
                )
                logger.info(f"[study_manager] 已通知管理员 {admin_id} 任务创建提示")
            except Exception as e:
                logger.error(f"[study_manager] 发送任务创建通知失败: {e}")

    @filter.event_message_type(EventMessageType.GROUP_MESSAGE, priority=sys.maxsize - 1)
    async def on_group_message(self, event: AstrMessageEvent, *args, **kwargs):
        """处理学习群消息"""
        group_id = str(event.get_group_id())

        # 只处理配置的学习群
        if group_id not in self.study_groups:
            return

        sender_id = str(event.get_sender_id())
        sender_name = event.get_sender_name()
        message = event.message_str.strip()

        if not message:
            return
        
        # 检查是否包含创建任务的关键词
        if self._contains_task_creation(message):
            logger.info(f"[study_manager] 群 {group_id} 检测到任务创建提示")
            await self._notify_admin_task_creation(group_id, sender_id, message)
        
        # 检查是否被 @（仅@回复功能）
        is_mentioned = self._is_mentioned(event)
        
        # 如果没有被 @，停止事件传播（不让其他插件处理）
        if not is_mentioned:
            logger.debug(f"[study_manager] 群 {group_id} 消息未 @ 机器人，忽略处理")
            event.stop_event()
            event.should_call_llm(False)
            event.call_llm = False
            return
        
        logger.info(f"[study_manager] 群 {group_id} 消息 @ 了机器人，继续处理")

        # 检查是否为群管理员/群主
        is_group_admin = await self._is_group_admin(event, group_id, sender_id)

        # 记录管理员消息
        if is_group_admin:
            self.store.log_message(group_id, sender_id, sender_name, message, is_admin=True)
            # 分析管理员消息意图
            await self._analyze_admin_message(event, group_id, message)

    async def _is_group_admin(self, event: AstrMessageEvent, group_id: str, sender_id: str) -> bool:
        """检查发送者是否为群管理员或群主"""
        # 先查缓存
        if group_id in self._group_admins_cache:
            return sender_id in self._group_admins_cache[group_id]

        # 查询群信息
        try:
            group = await event.get_group(group_id)
            if group:
                admin_set = set()
                if group.group_owner:
                    admin_set.add(str(group.group_owner))
                for aid in (group.group_admins or []):
                    admin_set.add(str(aid))
                self._group_admins_cache[group_id] = admin_set
                logger.info(f"[study_manager] 群 {group_id} 管理员: {admin_set}")
                return sender_id in admin_set
        except Exception as e:
            logger.warning(f"[study_manager] 获取群信息失败: {e}")

        return False

    async def _analyze_admin_message(self, event: AstrMessageEvent, group_id: str, message: str):
        """用 AI 分析管理员消息"""
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M %A")
        prompt = prompts.ANALYZE_ADMIN_MESSAGE.format(message=message, current_time=now_str)
        session_key = f"study_manager_{group_id}_analyze"

        response = await self.client.send_message(prompt, session_key)
        if not response:
            logger.warning("[study_manager] AI 分析无响应")
            return

        # 解析 JSON 响应
        parsed = self._parse_json_response(response)
        if not parsed:
            logger.warning(f"[study_manager] AI 响应解析失败: {response[:200]}")
            return

        intent = parsed.get("intent", "other")
        if intent == "other":
            return

        need_memo = parsed.get("need_memo", False)
        title = parsed.get("title", "")
        content = parsed.get("content", "")
        deadline = parsed.get("deadline", "")
        summary = parsed.get("summary", "")

        logger.info(f"[study_manager] 消息分析: intent={intent}, title={title}, deadline={deadline}")

        # 创建备忘录
        if need_memo and title:
            memo_id = self.store.add_memo(group_id, intent, title, content, deadline)

            # 通知管理员
            notify_text = f"📝 已自动创建备忘录 #{memo_id}\n"
            notify_text += f"类型: {self._intent_label(intent)}\n"
            notify_text += f"标题: {title}\n"
            if deadline:
                notify_text += f"截止: {deadline}\n"
            if summary:
                notify_text += f"摘要: {summary}"

            await self._notify_admins(notify_text)

    def _parse_json_response(self, text: str) -> Optional[dict]:
        """从 AI 响应中提取 JSON"""
        text = text.strip()
        # 尝试直接解析
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
        # 尝试提取 ```json ... ``` 块
        if "```json" in text:
            start = text.index("```json") + 7
            end = text.index("```", start)
            try:
                return json.loads(text[start:end].strip())
            except (json.JSONDecodeError, ValueError):
                pass
        # 尝试提取 { ... }
        start = text.find("{")
        end = text.rfind("}") + 1
        if start >= 0 and end > start:
            try:
                return json.loads(text[start:end])
            except json.JSONDecodeError:
                pass
        return None

    @staticmethod
    def _intent_label(intent: str) -> str:
        return {"homework": "📚 作业", "exam": "📝 考试", "task": "📋 任务", "notice": "📢 通知"}.get(intent, intent)

    @staticmethod
    def _extract_chinese_content(text: str) -> str:
        """从 AI 响应中提取中文内容，去掉英文思考过程"""
        import re
        lines = text.strip().split("\n")
        # 找到第一行包含中文的内容，取从那里开始的连续中文段落
        chinese_lines = []
        started = False
        for line in lines:
            # 判断这行是否主要是中文（含中文字符、emoji、标点）
            has_chinese = bool(re.search(r'[\u4e00-\u9fff]', line))
            if has_chinese:
                started = True
                chinese_lines.append(line)
            elif started:
                # 遇到纯英文行，如果已经收集了中文内容就看是否是结尾说明
                stripped = line.strip()
                if not stripped:
                    chinese_lines.append("")  # 保留空行
                elif re.match(r'^(This|The|I |Let me|Based on|Here)', stripped):
                    break  # 英文说明，停止
                else:
                    chinese_lines.append(line)
        result = "\n".join(chinese_lines).strip()
        return result if result else text.strip()

    # ==================== 定时任务 ====================

    async def _task_weather(self):
        """天气提醒任务 - 每个群查询各自配置的多个城市"""
        if not self.weather_groups:
            return

        for group_id, cities in self.weather_groups.items():
            if not cities:
                cities = [self.default_city]
            try:
                weather_text = await self._query_multi_city_weather(cities)
                if not weather_text:
                    continue
                chain = MessageChain([Plain(weather_text)])
                await StarTools.send_message_by_id(
                    type="GroupMessage", id=group_id,
                    message_chain=chain, platform="aiocqhttp",
                )
                logger.info(f"[study_manager] 天气提醒已发送到群 {group_id} ({len(cities)} 个城市)")
            except Exception as e:
                logger.error(f"[study_manager] 发送天气到群 {group_id} 失败: {e}")

    async def _query_multi_city_weather(self, cities: list) -> Optional[str]:
        """查询多个城市天气，合并为一条消息"""
        results = []
        for city in cities:
            prompt = prompts.WEATHER_QUERY.format(city=city)
            session_key = f"study_manager_weather_{city}"
            response = await self.client.send_message(prompt, session_key)
            if response:
                clean = self._extract_chinese_content(response)
                results.append(clean)
            else:
                results.append(f"⚠️ {city} 天气查询失败")

        if not results:
            return None

        header = f"🌤️ 今日天气 ({datetime.now(timezone(timedelta(hours=8))).strftime('%m月%d日')})\n"
        if len(cities) == 1:
            return header + "\n" + results[0]
        # 多城市用分隔线
        parts = []
        for city, result in zip(cities, results):
            parts.append(f"📍 {city}\n{result}")
        return header + "\n" + "\n\n".join(parts)

    async def _task_daily_summary(self):
        """每日总结任务 - 私聊发送给管理员"""
        for group_id in self.study_groups:
            try:
                # 获取今日管理员消息
                today_msgs = self.store.get_today_admin_messages(group_id)
                active_memos = self.store.get_active_memos(group_id)

                if not today_msgs and not active_memos:
                    continue

                # 格式化消息记录
                msg_text = "\n".join(
                    f"[{m['created_at']}] {m['sender_name']}: {m['message']}"
                    for m in today_msgs
                ) if today_msgs else "今日无管理员消息"

                memo_text = "\n".join(
                    f"- [{self._intent_label(m['memo_type'])}] {m['title']}"
                    + (f" (截止: {m['deadline']})" if m.get('deadline') else "")
                    for m in active_memos
                ) if active_memos else "无活跃任务"

                # AI 生成总结
                prompt = prompts.DAILY_SUMMARY.format(messages=msg_text, active_memos=memo_text)
                session_key = f"study_manager_{group_id}_summary"
                response = await self.client.send_message(prompt, session_key)

                if not response:
                    continue

                summary_text = f"📊 学习群每日总结 (群 {group_id})\n\n{response}"

                # 私聊发送给管理员
                for admin_id in self.admin_qq_ids:
                    try:
                        chain = MessageChain([Plain(summary_text)])
                        await StarTools.send_message_by_id(
                            type="PrivateMessage", id=str(admin_id),
                            message_chain=chain, platform="aiocqhttp",
                        )
                    except Exception as e:
                        logger.error(f"[study_manager] 发送总结给 {admin_id} 失败: {e}")

                logger.info(f"[study_manager] 群 {group_id} 每日总结已发送")
            except Exception as e:
                logger.error(f"[study_manager] 生成群 {group_id} 总结失败: {e}", exc_info=True)

    async def _task_deadline_check(self):
        """检查即将到期的备忘录，提前提醒管理员"""
        upcoming = self.store.get_upcoming_deadlines(hours=24)
        if not upcoming:
            return

        for memo in upcoming:
            notify_text = (
                f"⏰ 截止提醒\n"
                f"{self._intent_label(memo['memo_type'])} {memo['title']}\n"
                f"截止时间: {memo['deadline']}\n"
                f"所属群: {memo['group_id']}"
            )
            await self._notify_admins(notify_text)
            self.store.mark_reminded(memo['id'])

        logger.info(f"[study_manager] 已发送 {len(upcoming)} 条截止提醒")

    async def _task_cleanup(self):
        """清理旧消息记录"""
        self.store.cleanup_old_messages(days=7)
        logger.info("[study_manager] 旧消息清理完成")

    # ==================== 工具方法 ====================

    async def _notify_admins(self, text: str):
        """私聊通知所有管理员"""
        for admin_id in self.admin_qq_ids:
            try:
                chain = MessageChain([Plain(text)])
                await StarTools.send_message_by_id(
                    type="PrivateMessage", id=str(admin_id),
                    message_chain=chain, platform="aiocqhttp",
                )
            except Exception as e:
                logger.error(f"[study_manager] 通知管理员 {admin_id} 失败: {type(e).__name__}: {e!r}")

    async def terminate(self):
        """插件终止"""
        await self.scheduler.stop()
        logger.info("[study_manager] 插件已终止")
