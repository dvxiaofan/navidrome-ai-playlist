#!/usr/bin/env python3
"""
Navidrome AI 歌单生成器
用法: python navidrome-ai-playlist.py --theme "下雨天听的伤感歌曲" --count 20

环境变量:
  LLM_BASE_URL   - LLM API 地址 (默认 AnyRouter)
  LLM_API_KEY    - LLM API Key
  LLM_MODEL      - 模型名 (默认 claude-sonnet-4)

Navidrome 配置通过命令行参数或默认值。
"""

import argparse
import json
import os
import sys
import requests

# ── Navidrome Client ──────────────────────────────────────────

class NavidromeClient:
    def __init__(self, base_url, username, password):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "NavidromeAI/1.0"
        self._token = None

    def _auth(self):
        if self._token:
            return self._token
        r = self.session.post(f"{self.base_url}/auth/login", json={
            "username": self.username,
            "password": self.password
        })
        r.raise_for_status()
        self._token = r.json()["token"]
        self.session.headers["x-nd-authorization"] = f"Bearer {self._token}"
        return self._token

    def _get(self, path, **params):
        self._auth()
        r = self.session.get(f"{self.base_url}{path}", params=params)
        r.raise_for_status()
        return r

    def get_song_count(self):
        r = self._get("/api/song", _end=1)
        return int(r.headers.get("X-Total-Count", 0))

    def fetch_all_songs(self, batch_size=500):
        """分页获取所有歌曲，返回 [{id, artist, title, album}, ...]"""
        total = self.get_song_count()
        songs = []
        offset = 0
        while offset < total:
            r = self._get("/api/song", _start=offset, _end=offset + batch_size, _order="ASC", _sort="artist")
            batch = r.json()
            for s in batch:
                songs.append({
                    "id": s["id"],
                    "artist": s.get("artist", ""),
                    "title": s.get("title", ""),
                    "album": s.get("album", ""),
                })
            offset += len(batch)
            print(f"\r  加载歌曲: {offset}/{total}", end="", file=sys.stderr)
        print("", file=sys.stderr)
        return songs

    def create_playlist(self, name, song_ids):
        """创建歌单并添加歌曲"""
        self._auth()
        # 创建空歌单
        r = self.session.post(f"{self.base_url}/api/playlist", json={"name": name})
        r.raise_for_status()
        playlist = r.json()
        pl_id = playlist["id"]

        # 添加歌曲
        if song_ids:
            r = self.session.post(f"{self.base_url}/api/playlist/{pl_id}/tracks", json={"ids": song_ids})
            r.raise_for_status()

        return pl_id, len(song_ids)


# ── LLM Client ────────────────────────────────────────────────

class LLMClient:
    def __init__(self, base_url=None, api_key=None, model=None):
        self.base_url = (base_url or os.getenv("LLM_BASE_URL", "https://a-ocnfniawgw.cn-shanghai.fcapp.run/v1")).rstrip("/")
        self.api_key = api_key or os.getenv("LLM_API_KEY", "")
        self.model = model or os.getenv("LLM_MODEL", "claude-sonnet-4")

        if not self.api_key:
            print("错误: 未设置 LLM_API_KEY 环境变量", file=sys.stderr)
            sys.exit(1)

    def chat(self, system_prompt, user_prompt, retries=2):
        """调用 LLM，返回文本回复，支持重试"""
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.7,
            "max_tokens": 4096,
        }
        last_error = None
        for attempt in range(retries + 1):
            try:
                r = requests.post(
                    f"{self.base_url}/chat/completions",
                    headers=headers, json=payload,
                    timeout=180
                )
                r.raise_for_status()
                return r.json()["choices"][0]["message"]["content"]
            except requests.Timeout:
                last_error = f"超时 (attempt {attempt+1}/{retries+1})"
                print(f"  ⚠ {last_error}, 重试中...", file=sys.stderr)
            except requests.RequestException as e:
                last_error = str(e)
                print(f"  ⚠ API错误: {e}", file=sys.stderr)
                if attempt < retries:
                    import time
                    time.sleep(3)
        raise RuntimeError(f"LLM 调用失败: {last_error}")


# ── AI 歌单生成逻辑 ───────────────────────────────────────────

def stage1_pick_artists(llm: LLMClient, all_artists: list, theme: str) -> list:
    """第一阶段：从歌手列表中选出与主题相关的歌手"""
    artist_list = "\n".join(all_artists)
    system = """你是一个专业的音乐策展人。用户会给你一个主题和一个歌手列表。
请根据主题，从列表中选择最相关的歌手（不超过50个）。
只返回歌手名字，每行一个，不要任何解释。"""

    user = f"""主题：{theme}

以下是歌手列表：
{artist_list}

请选出与「{theme}」最相关的歌手，每行一个。"""

    print("  [阶段1] 正在分析歌手...", file=sys.stderr)
    response = llm.chat(system, user)
    picked = [line.strip() for line in response.strip().split("\n") if line.strip()]
    print(f"  [阶段1] 从 {len(all_artists)} 位歌手中选出 {len(picked)} 位", file=sys.stderr)
    return picked


def stage2_pick_songs(llm: LLMClient, songs_by_artist: dict, theme: str, count: int) -> list:
    """第二阶段：从相关歌手的歌曲中精选 N 首"""
    lines = []
    for artist, songs in songs_by_artist.items():
        for s in songs:
            lines.append(f"{s['id']}|{artist}|{s['title']}")

    song_list = "\n".join(lines)

    system = """你是一个专业的音乐策展人。用户会给你一个主题、一个歌曲列表（格式：歌曲ID|歌手|歌名），
以及需要选取的数量。请根据主题，精确选出最合适的歌曲。

重要规则：
1. 只返回一个 JSON 数组，包含选中的歌曲ID
2. 不要任何解释、不要 markdown、不要其他文字
3. 格式示例：["abc123","def456","ghi789"]"""

    user = f"""主题：{theme}
需要选取：{count} 首

歌曲列表（ID|歌手|歌名）：
{song_list}

请选出最符合「{theme}」主题的 {count} 首歌曲，返回 JSON 数组。"""

    print(f"  [阶段2] 正在从 {len(lines)} 首歌中精选 {count} 首...", file=sys.stderr)
    response = llm.chat(system, user)

    # 提取 JSON 数组
    response = response.strip()
    # 处理可能的 markdown 包裹
    if response.startswith("```"):
        response = response.split("\n", 1)[1]
        if response.endswith("```"):
            response = response[:-3]
    # 查找 JSON 数组
    start = response.find("[")
    end = response.rfind("]") + 1
    if start >= 0 and end > start:
        response = response[start:end]

    try:
        ids = json.loads(response)
        print(f"  [阶段2] 已选出 {len(ids)} 首歌", file=sys.stderr)
        return ids
    except json.JSONDecodeError:
        print(f"  警告: LLM 返回格式异常，尝试提取...\n  原始回复: {response[:200]}", file=sys.stderr)
        # 尝试从文本中提取ID
        import re
        ids = re.findall(r'[A-Za-z0-9_-]{15,30}', response)
        ids = list(dict.fromkeys(ids))[:count]
        print(f"  提取到 {len(ids)} 个ID", file=sys.stderr)
        return ids


# ── 主流程 ────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Navidrome AI 歌单生成器")
    parser.add_argument("--theme", "-t", required=True, help="歌单主题，如 '下雨天的伤感歌曲'")
    parser.add_argument("--count", "-n", type=int, default=20, help="歌曲数量 (默认 20)")
    parser.add_argument("--name", help="歌单名称 (默认用主题)")
    parser.add_argument("--navidrome-url", default=os.getenv("NAVIDROME_URL", ""), help="Navidrome 地址")
    parser.add_argument("--username", default=os.getenv("NAVIDROME_USER", ""), help="Navidrome 用户名")
    parser.add_argument("--password", default=os.getenv("NAVIDROME_PASS", ""), help="Navidrome 密码")
    parser.add_argument("--dry-run", action="store_true", help="只生成不创建歌单")
    parser.add_argument("--llm-model", help="LLM 模型名")
    parser.add_argument("--llm-key", help="LLM API Key")
    args = parser.parse_args()

    playlist_name = args.name or args.theme

    print(f"🎵 Navidrome AI 歌单生成器", file=sys.stderr)
    print(f"  主题: {args.theme}", file=sys.stderr)
    print(f"  数量: {args.count} 首", file=sys.stderr)
    print(f"  歌单名: {playlist_name}", file=sys.stderr)
    print("", file=sys.stderr)

    # 1. 连接 Navidrome
    print("📀 连接 Navidrome...", file=sys.stderr)
    nav = NavidromeClient(args.navidrome_url, args.username, args.password)
    songs = nav.fetch_all_songs()
    print(f"  曲库共 {len(songs)} 首歌", file=sys.stderr)

    # 2. 获取去重歌手列表
    artists = sorted(set(s["artist"] for s in songs if s["artist"]))
    print(f"  共 {len(artists)} 位歌手", file=sys.stderr)

    # 3. LLM 客户端
    llm = LLMClient(
        model=args.llm_model,
        api_key=args.llm_key,
    )

    # 4. 第一阶段：选歌手
    picked_artists = stage1_pick_artists(llm, artists, args.theme)

    # 5. 构建候选歌曲池
    songs_by_artist = {}
    for artist in picked_artists:
        matched = [s for s in songs if s["artist"] == artist]
        if matched:
            songs_by_artist[artist] = matched

    total_candidates = sum(len(v) for v in songs_by_artist.values())
    print(f"  候选池: {total_candidates} 首歌", file=sys.stderr)

    if total_candidates == 0:
        print("错误: 未找到匹配的歌曲", file=sys.stderr)
        sys.exit(1)

    # 6. 第二阶段：精选歌曲
    selected_ids = stage2_pick_songs(llm, songs_by_artist, args.theme, args.count)

    if not selected_ids:
        print("错误: 未能选出歌曲", file=sys.stderr)
        sys.exit(1)

    # 7. 显示结果
    print(f"\n✅ 选中 {len(selected_ids)} 首歌:", file=sys.stderr)
    id_to_song = {s["id"]: s for s in songs}
    for sid in selected_ids[:10]:
        s = id_to_song.get(sid, {"artist": "?", "title": "?"})
        print(f"  {s['artist']} - {s['title']}", file=sys.stderr)
    if len(selected_ids) > 10:
        print(f"  ... 还有 {len(selected_ids) - 10} 首", file=sys.stderr)

    # 8. 创建歌单
    if not args.dry_run:
        print(f"\n📤 上传到 Navidrome...", file=sys.stderr)
        pl_id, actual_count = nav.create_playlist(playlist_name, selected_ids)
        print(f"✅ 歌单已创建！", file=sys.stderr)
        print(f"  名称: {playlist_name}", file=sys.stderr)
        print(f"  歌曲: {actual_count} 首", file=sys.stderr)
        print(f"  ID: {pl_id}", file=sys.stderr)
    else:
        print(f"\n🔍 [dry-run] 未实际创建歌单", file=sys.stderr)

    # 输出 JSON 结果
    result = {
        "playlist_name": playlist_name,
        "theme": args.theme,
        "song_count": len(selected_ids),
        "song_ids": selected_ids,
    }
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
