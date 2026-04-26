#!/usr/bin/env python3
"""
Navidrome AI 歌单 - Web 后端
FastAPI + SSE 流式进度推送
LLM 配置由前端传入，无需环境变量
"""

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import requests
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel
import uvicorn

app = FastAPI(title="Navidrome AI 歌单生成器")

# ── Config ────────────────────────────────────────────────────

NAVIDROME_URL = os.getenv("NAVIDROME_URL", "")
NAVIDROME_USER = os.getenv("NAVIDROME_USER", "")
NAVIDROME_PASS = os.getenv("NAVIDROME_PASS", "")
WEB_PORT = int(os.getenv("WEB_PORT", "8888"))

CACHE_FILE = Path(__file__).parent / ".song_cache.json"
CACHE_TTL = 3600


# ── Navidrome Client ──────────────────────────────────────────

class NavidromeClient:
    def __init__(self):
        self.base_url = NAVIDROME_URL.rstrip("/")
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "NavidromeAI-Web/1.0"
        self._token = None

    def _auth(self):
        if self._token:
            return self._token
        r = self.session.post(f"{self.base_url}/auth/login", json={
            "username": NAVIDROME_USER, "password": NAVIDROME_PASS
        })
        r.raise_for_status()
        self._token = r.json()["token"]
        self.session.headers["x-nd-authorization"] = f"Bearer {self._token}"
        return self._token

    def get_songs(self):
        now = time.time()
        if CACHE_FILE.exists():
            cache = json.loads(CACHE_FILE.read_text())
            if now - cache.get("ts", 0) < CACHE_TTL:
                return cache["songs"]

        self._auth()
        r = self.session.get(f"{self.base_url}/api/song", params={"_end": 1})
        total = int(r.headers.get("X-Total-Count", 0))
        songs = []
        offset = 0
        while offset < total:
            r = self.session.get(f"{self.base_url}/api/song", params={
                "_start": offset, "_end": offset + 500,
                "_order": "ASC", "_sort": "artist"
            })
            for s in r.json():
                songs.append({"id": s["id"], "artist": s.get("artist", ""), "title": s.get("title", "")})
            offset += 500
        CACHE_FILE.write_text(json.dumps({"ts": now, "songs": songs}))
        return songs

    def get_artists(self):
        songs = self.get_songs()
        return sorted(set(s["artist"] for s in songs if s["artist"]))

    def create_playlist(self, name, song_ids):
        self._auth()
        r = self.session.post(f"{self.base_url}/api/playlist", json={"name": name})
        r.raise_for_status()
        pl_id = r.json()["id"]
        if song_ids:
            r = self.session.post(f"{self.base_url}/api/playlist/{pl_id}/tracks", json={"ids": song_ids})
            r.raise_for_status()
        return pl_id

    def get_playlists(self):
        self._auth()
        r = self.session.get(f"{self.base_url}/api/playlist")
        r.raise_for_status()
        return [{"name": p["name"], "songCount": p["songCount"], "id": p["id"]} for p in r.json()]


nav = NavidromeClient()


# ── LLM 请求模型 ──────────────────────────────────────────────

class LLMConfig(BaseModel):
    base_url: str = ""
    api_key: str = ""
    model: str = ""

class GenerateRequest(BaseModel):
    theme: str
    count: int = 20
    name: str = ""
    llm: LLMConfig = LLMConfig()


# ── LLM 调用 ──────────────────────────────────────────────────

def llm_chat(base_url: str, api_key: str, model: str, system_prompt: str, user_prompt: str, retries: int = 2) -> str:
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.7, "max_tokens": 1024,
    }
    last_error = None
    for attempt in range(retries + 1):
        try:
            r = requests.post(url, headers=headers, json=payload, timeout=60)
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
        except requests.Timeout:
            last_error = f"请求超时 (第{attempt+1}次)"
            if attempt < retries:
                time.sleep(2)
        except requests.RequestException as e:
            last_error = str(e)
            if attempt < retries:
                time.sleep(2)
    raise RuntimeError(last_error or "未知错误")


# ── SSE ───────────────────────────────────────────────────────

def sse_event(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


# ── API Routes ────────────────────────────────────────────────

@app.get("/api/playlists")
async def list_playlists():
    return nav.get_playlists()


@app.post("/api/llm/test")
async def test_llm(config: LLMConfig):
    """测试 LLM 连接是否可用"""
    if not config.base_url or not config.api_key or not config.model:
        return {"ok": False, "message": "请填写完整的 LLM 配置"}
    try:
        resp = await asyncio.to_thread(llm_chat,
            config.base_url, config.api_key, config.model,
            "你是一个助手。", "回复：连接测试成功！用中文简短回复。"
        )
        return {"ok": True, "message": resp.strip()[:200]}
    except Exception as e:
        return {"ok": False, "message": str(e)}


@app.post("/api/generate")
async def generate_playlist(req: GenerateRequest):
    theme = req.theme.strip()
    count = req.count
    name = req.name.strip() or theme
    llm_cfg = req.llm

    if not theme:
        return StreamingResponse(
            iter([sse_event("error", {"message": "请输入歌单主题"})]),
            media_type="text/event-stream"
        )
    if not llm_cfg.base_url or not llm_cfg.api_key or not llm_cfg.model:
        return StreamingResponse(
            iter([sse_event("error", {"message": "请先配置 LLM 连接"})]),
            media_type="text/event-stream"
        )

    async def generate():
        try:
            yield sse_event("progress", {"stage": "loading", "message": "正在加载曲库..."})
            songs = await asyncio.to_thread(nav.get_songs)
            artists = await asyncio.to_thread(nav.get_artists)
            yield sse_event("progress", {"stage": "loading", "message": f"曲库就绪：{len(songs)} 首歌, {len(artists)} 位歌手"})

            # 阶段1
            yield sse_event("progress", {"stage": "stage1", "message": f"AI 正在从 {len(artists)} 位歌手中筛选..."})
            sys1 = "你是一个专业的音乐策展人。根据主题从歌手列表中选出最相关的歌手（不超过50个）。只返回歌手名字，每行一个。"
            usr1 = f"主题：{theme}\n\n歌手列表：\n" + "\n".join(artists) + f"\n\n请选出与「{theme}」最相关的歌手，每行一个。"
            resp1 = await asyncio.to_thread(llm_chat, llm_cfg.base_url, llm_cfg.api_key, llm_cfg.model, sys1, usr1)
            picked = [line.strip() for line in resp1.strip().split("\n") if line.strip()]
            yield sse_event("progress", {"stage": "stage1", "message": f"选出 {len(picked)} 位歌手，正在准备候选池..."})

            artist_set = set(picked)
            candidates = [s for s in songs if s["artist"] in artist_set]
            yield sse_event("progress", {"stage": "stage2", "message": f"候选池 {len(candidates)} 首歌，AI 正在精选 {count} 首..."})

            # 阶段2
            song_lines = "\n".join(f"{s['id']}|{s['artist']}|{s['title']}" for s in candidates)
            sys2 = "你是一个专业的音乐策展人。只返回一个JSON数组，包含选中的歌曲ID。不要任何解释。格式：[\"id1\",\"id2\"]"
            usr2 = f"主题：{theme}\n需要选取：{count} 首\n\n歌曲列表（ID|歌手|歌名）：\n{song_lines}\n\n请选出最符合「{theme}」主题的 {count} 首歌曲，返回 JSON 数组。"
            resp2 = await asyncio.to_thread(llm_chat, llm_cfg.base_url, llm_cfg.api_key, llm_cfg.model, sys2, usr2)

            resp2 = resp2.strip()
            if resp2.startswith("```"):
                resp2 = resp2.split("\n", 1)[1]
                if resp2.endswith("```"):
                    resp2 = resp2[:-3]
            start = resp2.find("[")
            end = resp2.rfind("]") + 1
            if start >= 0 and end > start:
                resp2 = resp2[start:end]

            import re
            ids = json.loads(resp2) if resp2.startswith("[") else list(dict.fromkeys(re.findall(r'[A-Za-z0-9_-]{15,30}', resp2)))[:count]
            yield sse_event("progress", {"stage": "stage2", "message": f"AI 已选出 {len(ids)} 首歌，正在上传..."})

            pl_id = await asyncio.to_thread(nav.create_playlist, name, ids)

            song_map = {s["id"]: s for s in songs}
            result_songs = []
            for sid in ids:
                s = song_map.get(sid, {"artist": "?", "title": "?"})
                result_songs.append({"id": sid, "artist": s["artist"], "title": s["title"]})

            yield sse_event("done", {"playlist_id": pl_id, "playlist_name": name, "songs": result_songs})

        except Exception as e:
            yield sse_event("error", {"message": str(e)})

    return StreamingResponse(generate(), media_type="text/event-stream")


# ── 前端页面 ──────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def index():
    return (Path(__file__).parent / "index.html").read_text(encoding="utf-8")


# ── Main ──────────────────────────────────────────────────────

if __name__ == "__main__":
    print(f"🎵 Navidrome AI 歌单 Web 服务")
    print(f"   地址: http://localhost:{WEB_PORT}")
    print(f"   Navidrome: {NAVIDROME_URL}")
    print(f"   LLM 配置由前端传入，无需环境变量")
    uvicorn.run(app, host="0.0.0.0", port=WEB_PORT, log_level="warning")
