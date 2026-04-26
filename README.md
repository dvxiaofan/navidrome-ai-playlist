# Navidrome AI 歌单生成器

输入歌单主题，AI 从 Navidrome 曲库中自动筛选歌曲并创建歌单。

## 项目结构

```
navidrome-ai-playlist/
├── backend.py         # FastAPI Web 后端 + SSE 流式进度
├── cli.py            # 命令行工具
├── index.html        # Vue3 前端页面（CDN 引入，无构建）
├── Dockerfile        # Docker 镜像构建
├── docker-compose.yml # Docker 部署编排
├── Caddyfile         # Caddy 反向代理配置
└── .env              # 环境变量配置（需手动创建）
```

## 快速启动

### 方式一：Docker 部署（推荐）

```bash
# 克隆仓库
git clone git@github.com:dvxiaofan/navidrome-ai-playlist.git
cd navidrome-ai-playlist

# 配置 Navidrome 账号
cp .env.example .env
vi .env  # 填入 NAVIDROME_USER 和 NAVIDROME_PASS

# 启动服务
docker compose up -d
```

访问：`http://your-server:8888`

### 方式二：本地开发

```bash
# 环境变量
export NAVIDROME_URL="http://your-navidrome-host:port"
export NAVIDROME_USER="your-username"
export NAVIDROME_PASS="your-password"

# 启动
python3 backend.py
```

访问：`http://localhost:8888`

LLM 配置在 Web 界面填写（API Key 不落地，保存在浏览器 localStorage）。

### CLI 版

```bash
python3 cli.py --theme "下雨天伤感歌曲" --count 20
```

参数：`--theme` 主题、`--count` 数量、`--name` 歌单名（可选）、`--dry-run` 预览不创建。

## 架构

```
浏览器 ──→ Caddy (:8888) ──→ FastAPI (:8889) ──→ Navidrome
                             │
                             └──→ LLM API（由前端传入 base_url/api_key/model）
```

- **无数据库**：曲库缓存在本地 JSON 文件（1小时有效）
- **SSE 推送**：生成过程实时推送进度
- **两阶段 AI 筛选**：先选相关歌手（≤50位）→ 再精选歌曲

## API

### GET /api/playlists
返回现有歌单列表。

### POST /api/llm/test
测试 LLM 连接。Body: `{ "base_url": "...", "api_key": "***", "model": "..." }`

### POST /api/generate (SSE)
生成歌单。Body: `{ "theme": "...", "count": 20, "name": "?", "llm": {...} }`

SSE 事件：`progress`（进度）、`done`（完成）、`error`（错误）

## 注意事项

- `network_mode: host` 部署时，Navidrome 需使用宿主机真实 IP（不可用 `localhost`）
- LLM 配置保存在浏览器 localStorage，无需环境变量
- 国内部署建议使用国内 PyPI 镜像源（已配置清华镜像）
