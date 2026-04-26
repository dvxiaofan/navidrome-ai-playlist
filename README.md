# Navidrome AI 歌单生成器

输入歌单主题，AI 从 Navidrome 曲库中自动筛选歌曲并创建歌单。

## 项目结构

```
navidrome-ai-playlist/
├── backend.py   # FastAPI Web 后端 + SSE 流式进度
├── cli.py        # 命令行工具
├── index.html    # Vue3 前端页面（CDN 引入，无构建）
└── .song_cache.json  # 曲库缓存（自动生成，1小时有效）
```

## 快速启动

### 环境变量

```bash
# 必需
export NAVIDROME_URL="http://your-navidrome-host:port"
export NAVIDROME_USER="your-username"
export NAVIDROME_PASS="your-password"

# CLI 版还需要
export LLM_API_KEY="your-llm-api-key"
```

### Web 版

```bash
cd navidrome-ai-playlist
python3 backend.py
```

访问：`http://localhost:8888` 或 `http://your-ip:8888`

LLM 配置在 Web 界面填写，支持测试连接。

### CLI 版

```bash
cd navidrome-ai-playlist
python3 cli.py --theme "下雨天伤感歌曲" --count 20
```

参数：`--theme` 主题、`--count` 数量、`--name` 歌单名（可选）、`--dry-run` 预览不创建。

## 架构

```
浏览器 ──→ FastAPI (:8888) ──→ Navidrome
                    └──→ LLM API（由前端传入 base_url/api_key/model）
```

- **无数据库**：曲库缓存在本地 JSON 文件
- **SSE 推送**：生成过程实时推送进度
- **两阶段 AI 筛选**：先选相关歌手（≤50位）→ 再精选歌曲

## 依赖

- FastAPI + uvicorn（Web 版）
- requests（HTTP 调用）
- 无前端构建依赖（Vue3 CDN）

## API

### GET /api/playlists
返回现有歌单列表。

### POST /api/llm/test
测试 LLM 连接。Body: `{ "base_url": "...", "api_key": "***", "model": "..." }`

### POST /api/generate (SSE)
生成歌单。Body: `{ "theme": "...", "count": 20, "name": "?", "llm": {...} }`

SSE 事件：`progress`（进度）、`done`（完成）、`error`（错误）

## 注意事项

- 本机访问 127.0.0.1/localhost 需绕过代理（HTTP_PROXY 会拦截）
- LLM 配置保存在浏览器 localStorage，无需环境变量
