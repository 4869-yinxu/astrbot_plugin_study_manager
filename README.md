# astrbot_plugin_study_manager

> **新架构推荐：[Lumina](https://github.com/4869-yinxu/lumina)（一体化 QQ Harness Agent，免去 AstrBot + OpenClaw 双层部署）**
>
> 本插件的「Agent 定时联网查天气、多人任务催办与截止汇总、长期记忆与群聊管理」能力已完整内建到新项目 **[Lumina](https://github.com/4869-yinxu/lumina)** 中，直接连接 OneBot 11（[SnowLuma](https://github.com/4869-yinxu/SnowLuma)）即可单容器运行，自带 Vue 3 控制台。

AstrBot 智能学习群管理插件，通过 [OpenClaw](https://github.com/nicepkg/openclaw) AI Agent 实现学习群的自动化管理。

## 功能

- **消息智能分析** — 自动识别群管理员/群主发送的作业、考试、任务通知，创建备忘录并私聊提醒管理员
- **多城市天气提醒** — 每日定时发送天气提醒到指定群，每个群可配置不同城市（支持多城市合并发送）
- **每日总结** — 汇总当日管理员消息和待办任务，私聊发送给管理员
- **截止日期提醒** — 自动检测即将到期的任务，提前 24 小时私聊提醒管理员
- **备忘录管理** — SQLite 本地存储，自动清理过期数据

## 前置要求

- [AstrBot](https://github.com/Soulter/AstrBot) 已部署并连接 QQ（aiocqhttp 适配器）
- [OpenClaw](https://github.com/nicepkg/openclaw) Gateway 已运行
- OpenClaw 需配置搜索工具（如 Tavily）以支持天气查询

## 安装

在 AstrBot WebUI 的插件管理中，通过 GitHub 仓库地址安装：

```
https://github.com/4869-yinxu/astrbot_plugin_study_manager
```

## 配置

安装后在 WebUI 插件设置中配置：

| 配置项 | 说明 | 默认值 |
|--------|------|--------|
| `openclaw_gateway_url` | OpenClaw Gateway 地址 | `http://host.docker.internal:18789` |
| `openclaw_agent_id` | OpenClaw Agent ID | `clawdbotbot` |
| `gateway_auth_token` | Gateway 认证 Token | 空 |
| `admin_qq_ids` | 管理员 QQ 号列表（接收私聊提醒） | `[]` |
| `study_groups` | 学习群群号列表（消息分析） | `[]` |
| `weather_groups` | 天气群配置（JSON 格式，见下方说明） | `{}` |
| `default_city` | 默认天气城市 | `重庆市忠县` |
| `weather_cron_hour` / `minute` | 天气提醒时间 | `7:00` |
| `summary_cron_hour` / `minute` | 每日总结时间 | `21:00` |

### 天气群配置格式

`weather_groups` 使用 JSON 字符串，每个群可指定多个城市：

```json
{"951919935": ["重庆市忠县", "北京市"], "1146721829": ["重庆市忠县"]}
```

## 工作流程

```
群管理员发消息 → AI 分析意图 → 创建备忘录 → 私聊通知管理员
                                              ↓
定时任务 ─── 天气提醒（发到群） ─── 每日总结（私聊管理员） ─── 截止提醒（私聊管理员）
```

## 项目结构

```
├── main.py              # 插件主类
├── prompts.py           # AI 提示词模板
├── gateway/
│   └── client.py        # OpenClaw HTTP 客户端（SSE 流式解析）
├── scheduler/
│   └── scheduler.py     # asyncio 定时任务调度器
├── store/
│   └── memo_store.py    # SQLite 备忘录/消息存储
├── _conf_schema.json    # WebUI 配置表单定义
├── metadata.yaml        # 插件元数据
└── config.example.json  # 配置示例
```

## 许可证

MIT
