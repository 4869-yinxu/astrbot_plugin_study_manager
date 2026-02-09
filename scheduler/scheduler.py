"""定时任务调度器 - 天气提醒、每日总结、截止日期提醒"""

import asyncio
from datetime import datetime, timedelta
from typing import Callable, Awaitable, List, Dict, Optional

from astrbot.api import logger


class TaskScheduler:
    """基于 asyncio 的轻量级定时任务调度器"""

    def __init__(self):
        self._tasks: Dict[str, asyncio.Task] = {}
        self._running = False

    async def start(self):
        self._running = True
        logger.info("[study_manager] 调度器已启动")

    async def stop(self):
        self._running = False
        for name, task in self._tasks.items():
            task.cancel()
            logger.info(f"[study_manager] 取消任务: {name}")
        self._tasks.clear()
        logger.info("[study_manager] 调度器已停止")

    def schedule_daily(self, name: str, hour: int, minute: int,
                       callback: Callable[[], Awaitable]):
        """注册每日定时任务"""
        if name in self._tasks:
            self._tasks[name].cancel()

        async def _loop():
            while self._running:
                now = datetime.now()
                target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                if target <= now:
                    target += timedelta(days=1)
                wait_seconds = (target - now).total_seconds()
                logger.info(f"[study_manager] 任务 [{name}] 将在 {target.strftime('%H:%M')} 执行 (等待 {wait_seconds:.0f}s)")
                try:
                    await asyncio.sleep(wait_seconds)
                    if self._running:
                        logger.info(f"[study_manager] 执行任务: {name}")
                        await callback()
                except asyncio.CancelledError:
                    break
                except Exception as e:
                    logger.error(f"[study_manager] 任务 [{name}] 执行失败: {e}", exc_info=True)
                    await asyncio.sleep(60)  # 出错后等 1 分钟再重试

        self._tasks[name] = asyncio.create_task(_loop())

    def schedule_interval(self, name: str, interval_seconds: int,
                          callback: Callable[[], Awaitable]):
        """注册间隔执行任务"""
        if name in self._tasks:
            self._tasks[name].cancel()

        async def _loop():
            while self._running:
                try:
                    await asyncio.sleep(interval_seconds)
                    if self._running:
                        await callback()
                except asyncio.CancelledError:
                    break
                except Exception as e:
                    logger.error(f"[study_manager] 任务 [{name}] 执行失败: {e}", exc_info=True)
                    await asyncio.sleep(60)

        self._tasks[name] = asyncio.create_task(_loop())

    def schedule_once(self, name: str, delay_seconds: int,
                      callback: Callable[[], Awaitable]):
        """注册一次性延迟任务"""
        if name in self._tasks:
            self._tasks[name].cancel()

        async def _run():
            try:
                logger.info(f"[study_manager] 一次性任务 [{name}] 将在 {delay_seconds}s 后执行")
                await asyncio.sleep(delay_seconds)
                if self._running:
                    logger.info(f"[study_manager] 执行一次性任务: {name}")
                    await callback()
            except asyncio.CancelledError:
                pass
            except Exception as e:
                logger.error(f"[study_manager] 一次性任务 [{name}] 执行失败: {e}", exc_info=True)

        self._tasks[name] = asyncio.create_task(_run())
