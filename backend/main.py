import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
import aiofiles
import edge_tts

from database import init_db, get_db_connection

app = FastAPI(title="解压视频生成器 API")

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Paths
BASE_DIR = Path(__file__).parent
PRESETS_DIR = BASE_DIR / "presets"
UPLOADS_DIR = BASE_DIR / "uploads"
STATIC_DIR = BASE_DIR / "static"
BGM_DIR = BASE_DIR / "presets" / "bgm"
BG_DIR = BASE_DIR / "presets" / "bg-images"
os.makedirs(UPLOADS_DIR / "bgm", exist_ok=True)
os.makedirs(UPLOADS_DIR / "bg-images", exist_ok=True)
os.makedirs(UPLOADS_DIR / "videos", exist_ok=True)

# Serve built frontend
if (BASE_DIR / "static" / "index.html").exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# ─── Init ───────────────────────────────────────────────────
@app.on_event("startup")
async def startup():
    init_db()

# ─── Voice Presets ──────────────────────────────────────────
VOICES = [
    {"id": "zh-CN-XiaochenNeural",  "name": "晓辰", "gender": "女", "style": "温暖治愈"},
    {"id": "zh-CN-YunxiNeural",     "name": "云希", "gender": "男", "style": "阳光活力"},
    {"id": "zh-CN-XiaomoNeural",    "name": "晓默", "gender": "女", "style": "温柔知性"},
    {"id": "zh-CN-XiaoxuanNeural",  "name": "晓萱", "gender": "女", "style": "亲切甜美"},
    {"id": "zh-CN-YunyangNeural",   "name": "云扬", "gender": "男", "style": "深沉磁性"},
]

# ─── Helpers ─────────────────────────────────────────────────
def list_preset_files(directory: Path, subdir: str) -> list:
    files = []
    if directory.exists():
        for f in sorted(directory.iterdir()):
            if f.suffix.lower() in (".mp3", ".wav", ".ogg", ".flac", ".jpg", ".jpeg", ".png", ".webp"):
                files.append({
                    "name": f.stem,
                    "url": f"/presets/{subdir}/{f.name}",
                    "filename": f.name,
                })
    return files

# ─── API Routes ──────────────────────────────────────────────

@app.get("/api/presets/voices")
async def get_voices():
    return VOICES

@app.get("/api/presets/bgm")
async def get_bgm():
    return list_preset_files(BGM_DIR, "bgm")

@app.get("/api/presets/bg-images")
async def get_bg_images():
    return list_preset_files(BG_DIR, "bg-images")


@app.post("/api/tts-preview")
async def tts_preview(text: str = Form(...), voice: str = Form(...)):
    """生成一小段 TTS 音频预览（最多 50 字）"""
    preview_text = text[:50]
    if not preview_text.strip():
        raise HTTPException(400, "请输入文案")

    tmp_path = os.path.join(tempfile.gettempdir(), f"tts_preview_{uuid.uuid4().hex}.mp3")
    try:
        communicate = edge_tts.Communicate(preview_text, voice)
        await communicate.save(tmp_path)
        return FileResponse(tmp_path, media_type="audio/mpeg", filename="preview.mp3")
    except Exception as e:
        raise HTTPException(500, f"TTS 生成失败: {str(e)}")
    finally:
        # Schedule cleanup after response is sent
        async def cleanup():
            await asyncio.sleep(60)
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        asyncio.create_task(cleanup())


@app.post("/api/synthesize")
async def synthesize(
    text: str = Form(...),
    voice: str = Form(...),
    bgm: str = Form(""),
    bg_image: str = Form(""),
    subtitle_enabled: bool = Form(False),
    subtitle_font: str = Form("SimHei"),
    subtitle_color: str = Form("#FFFFFF"),
    subtitle_position: str = Form("bottom"),
    subtitle_size: str = Form("medium"),
    target_duration: str = Form("medium"),
):
    """
    全量合成视频：
    1. edge-tts 生成配音
    2. ffmpeg 拼合底图+配音+BGM+字幕
    """
    if not text.strip():
        raise HTTPException(400, "文案不能为空")

    video_id = uuid.uuid4().hex[:12]
    output_path = UPLOADS_DIR / "videos" / f"{video_id}.mp4"

    # Determine file paths
    bgm_path = None
    if bgm:
        bgm_path = resolve_media_path(bgm, "bgm")
    bg_path = None
    if bg_image:
        bg_path = resolve_media_path(bg_image, "bg-images")

    if not bg_path or not bg_path.exists():
        # Use first preset bg as fallback
        presets = list_preset_files(BG_DIR, "bg-images")
        if presets:
            bg_path = BG_DIR / presets[0]["filename"]
        else:
            raise HTTPException(400, "没有可用的底图，请先上传底图")

    # Duration mapping
    duration_map = {"short": 30, "medium": 60, "long": 120}
    target_sec = duration_map.get(target_duration, 60)

    # Step 1: Generate TTS
    tts_path = os.path.join(tempfile.gettempdir(), f"tts_{video_id}.mp3")
    try:
        communicate = edge_tts.Communicate(text, voice)
        await communicate.save(tts_path)
    except Exception as e:
        raise HTTPException(500, f"TTS 生成失败: {str(e)}")

    # Step 2: Get TTS duration via ffprobe
    tts_duration = get_audio_duration(tts_path)

    # Step 3: ffmpeg composite
    try:
        build_video(
            bg_path=str(bg_path),
            narration_path=tts_path,
            bgm_path=str(bgm_path) if bgm_path else None,
            output_path=str(output_path),
            target_duration=tts_duration if tts_duration > 0 else target_sec,
            subtitle_text=text if subtitle_enabled else None,
            subtitle_font=subtitle_font,
            subtitle_color=subtitle_color,
            subtitle_position=subtitle_position,
            subtitle_size=subtitle_size,
        )
    except Exception as e:
        raise HTTPException(500, f"视频合成失败: {str(e)}")
    finally:
        if os.path.exists(tts_path):
            os.remove(tts_path)

    # Save to history
    conn = get_db_connection()
    conn.execute(
        "INSERT INTO videos (id, filename, config) VALUES (?, ?, ?)",
        (video_id, f"{video_id}.mp4", json.dumps({
            "text": text[:200], "voice": voice, "bgm": bgm,
            "bg_image": bg_image,
            "subtitle": {"enabled": subtitle_enabled, "font": subtitle_font,
                         "color": subtitle_color, "position": subtitle_position,
                         "size": subtitle_size},
            "target_duration": target_duration,
        }, ensure_ascii=False))
    )
    conn.commit()
    conn.close()

    return {"video_id": video_id, "url": f"/api/videos/{video_id}.mp4"}


# ─── Templates ───────────────────────────────────────────────

@app.get("/api/templates")
async def list_templates():
    conn = get_db_connection()
    rows = conn.execute("SELECT * FROM templates ORDER BY updated_at DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]

@app.post("/api/templates")
async def create_template(name: str = Form(...), config: str = Form(...)):
    if not name.strip():
        raise HTTPException(400, "模板名称不能为空")
    try:
        config_obj = json.loads(config)
    except json.JSONDecodeError:
        raise HTTPException(400, "配置格式错误")
    conn = get_db_connection()
    now = datetime.now().isoformat()
    cur = conn.execute(
        "INSERT INTO templates (name, config, created_at, updated_at) VALUES (?, ?, ?, ?)",
        (name, json.dumps(config_obj, ensure_ascii=False), now, now)
    )
    conn.commit()
    tid = cur.lastrowid
    row = conn.execute("SELECT * FROM templates WHERE id = ?", (tid,)).fetchone()
    conn.close()
    return dict(row)

@app.put("/api/templates/{tid}")
async def update_template(tid: int, name: str = Form(...), config: str = Form(None)):
    conn = get_db_connection()
    existing = conn.execute("SELECT * FROM templates WHERE id = ?", (tid,)).fetchone()
    if not existing:
        conn.close()
        raise HTTPException(404, "模板不存在")
    now = datetime.now().isoformat()
    if name:
        conn.execute("UPDATE templates SET name = ?, updated_at = ? WHERE id = ?", (name, now, tid))
    if config:
        try:
            config_obj = json.loads(config)
            conn.execute("UPDATE templates SET config = ?, updated_at = ? WHERE id = ?",
                         (json.dumps(config_obj, ensure_ascii=False), now, tid))
        except json.JSONDecodeError:
            conn.close()
            raise HTTPException(400, "配置格式错误")
    conn.commit()
    row = conn.execute("SELECT * FROM templates WHERE id = ?", (tid,)).fetchone()
    conn.close()
    return dict(row)

@app.delete("/api/templates/{tid}")
async def delete_template(tid: int):
    conn = get_db_connection()
    conn.execute("DELETE FROM templates WHERE id = ?", (tid,))
    conn.commit()
    conn.close()
    return {"ok": True}


# ─── Videos History ──────────────────────────────────────────

@app.get("/api/videos")
async def list_videos():
    conn = get_db_connection()
    rows = conn.execute("SELECT * FROM videos ORDER BY created_at DESC").fetchall()
    conn.close()
    result = []
    for r in rows:
        d = dict(r)
        d["url"] = f"/api/videos/{d['filename']}"
        result.append(d)
    return result

@app.get("/api/videos/{filename}")
async def get_video_file(filename: str):
    filepath = UPLOADS_DIR / "videos" / filename
    if not filepath.exists():
        raise HTTPException(404, "视频文件不存在")
    return FileResponse(str(filepath), media_type="video/mp4")


# ─── Uploads ─────────────────────────────────────────────────

@app.post("/api/upload/bgm")
async def upload_bgm(file: UploadFile = File(...)):
    return await handle_upload(file, UPLOADS_DIR / "bgm")

@app.post("/api/upload/bg-image")
async def upload_bg_image(file: UploadFile = File(...)):
    return await handle_upload(file, UPLOADS_DIR / "bg-images")


async def handle_upload(file: UploadFile, target_dir: Path) -> dict:
    allowed_exts = {".mp3", ".wav", ".ogg", ".flac", ".jpg", ".jpeg", ".png", ".webp"}
    ext = Path(file.filename).suffix.lower()
    if ext not in allowed_exts:
        raise HTTPException(400, f"不支持的文件格式: {ext}")
    # Check size (20MB limit)
    content = await file.read()
    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(400, "文件大小不能超过 20MB")
    filename = f"{uuid.uuid4().hex[:8]}{ext}"
    target_path = target_dir / filename
    async with aiofiles.open(str(target_path), "wb") as f:
        await f.write(content)
    return {"name": Path(file.filename).stem, "url": f"/uploads/{target_dir.name}/{filename}", "filename": filename}


# ─── Static file serving for presets & uploads ──────────────

from fastapi.staticfiles import StaticFiles as SF

# Mount presets and uploads for serving
app.mount("/presets", SF(directory=str(PRESETS_DIR)), name="presets")
app.mount("/uploads", SF(directory=str(UPLOADS_DIR)), name="uploads")


# ─── Serve SPA fallback ──────────────────────────────────────
@app.get("/{full_path:path}")
async def serve_spa(full_path: str):
    index_path = STATIC_DIR / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path))
    return {"message": "API 服务运行中", "docs": "/docs"}


# ─── FFmpeg helpers ──────────────────────────────────────────

def get_audio_duration(path: str) -> float:
    """Get audio duration in seconds using ffprobe"""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True, timeout=30
        )
        return float(result.stdout.strip())
    except (subprocess.TimeoutExpired, ValueError, FileNotFoundError):
        return 0.0


def resolve_media_path(ref: str, folder: str) -> Path:
    """Resolve a BGM or bg-image reference to an actual file path."""
    if ref.startswith("/uploads/"):
        return UPLOADS_DIR / ref.replace("/uploads/", "")
    if ref.startswith("/presets/"):
        return PRESETS_DIR / ref.replace("/presets/", "")
    # Direct filename lookup in presets
    candidate = PRESETS_DIR / folder / ref
    if candidate.exists():
        return candidate
    candidate = UPLOADS_DIR / folder / ref
    if candidate.exists():
        return candidate
    return Path(ref)


def build_video(
    bg_path: str,
    narration_path: str,
    output_path: str,
    target_duration: float,
    bgm_path: str = None,
    subtitle_text: str = None,
    subtitle_font: str = "SimHei",
    subtitle_color: str = "#FFFFFF",
    subtitle_position: str = "bottom",
    subtitle_size: str = "medium",
    width: int = 1080,
    height: int = 1920,
):
    """
    Build final video using ffmpeg.
    """
    # Map subtitle position to ffmpeg y coordinate
    pos_y_map = {"top": "h*0.1", "middle": "h*0.5", "bottom": "h*0.9"}
    pos_y = pos_y_map.get(subtitle_position, "h*0.9")

    # Map size to fontsize
    fontsize_map = {"small": 36, "medium": 48, "large": 64}
    fontsize = fontsize_map.get(subtitle_size, 48)

    # Build ffmpeg filter complex
    filters = []

    # Scale bg image to fill video dimensions (with cropping)
    filters.append(f"[0:v]scale={width}:{height}:force_original_aspect_ratio=1,crop={width}:{height}[bg]")

    # Audio streams
    # [1:a] = narration, [2:a] = bgm (optional)
    audio_inputs = "-i \"" + narration_path + "\""
    if bgm_path:
        audio_inputs += f" -i \"{bgm_path}\""

    # Build audio mix filter
    if bgm_path:
        # Mix narration + bgm, bgm at 30% volume
        filters.append("[1:a]adelay=0|0[a1]")
        filters.append("[2:a]volume=0.3[a2]")
        filters.append("[a1][a2]amix=inputs=2:duration=first:dropout_transition=2[audio]")
        audio_map = "[audio]"
    else:
        audio_map = "[1:a]"

    # Subtitle overlay
    if subtitle_text:
        # Simple subtitle - overlay text using drawtext
        # For simplicity, we show subtitle as static text centered
        text_escaped = subtitle_text.replace(":", "\\:").replace("'", "\\'")
        subtitle_filter = (
            f"drawtext=text='{text_escaped}':"
            f"fontfile=/Windows/Fonts/{subtitle_font}.ttf:"
            f"fontsize={fontsize}:"
            f"fontcolor={subtitle_color}:"
            f"x=(w-text_w)/2:"
            f"y={pos_y}:"
            f"text_align=C"
        )
        filters.append(f"[bg]{subtitle_filter}[outv]")
        video_map = "[outv]"
    else:
        video_map = "[bg]"

    filter_complex = "; ".join(filters)

    # Build final command
    cmd = [
        "ffmpeg", "-y",
        "-loop", "1",
        "-i", bg_path,
        "-i", narration_path,
    ]
    if bgm_path:
        cmd += ["-i", bgm_path]

    cmd += [
        "-filter_complex", filter_complex,
        "-map", video_map,
        "-map", audio_map,
        "-t", str(target_duration),
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "23",
        "-c:a", "aac",
        "-b:a", "192k",
        "-pix_fmt", "yuv420p",
        "-r", "30",
        output_path,
    ]

    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=300)


# ─── Direct entry point ────────────────────────────────────
if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    host = os.environ.get("HOST", "0.0.0.0")
    print(f"启动服务器: http://{host}:{port}")
    uvicorn.run("main:app", host=host, port=port, reload=False)
