"""
Video2Chinese - FastAPI backend
Security-hardened version.
"""
import os, uuid, json, threading, time, shutil, re
from pathlib import Path
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
import uvicorn

from pipeline import process_video

app = FastAPI(title="视频转中文配音")

BASE = Path(__file__).parent
UPLOADS = BASE / "uploads"
OUTPUT = BASE / "output"
JOBS = BASE / "jobs"

for d in [UPLOADS, OUTPUT, JOBS]:
    d.mkdir(exist_ok=True)

app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")

# ═══════════════════════════════════════════════════════
# Constants & limits
# ═══════════════════════════════════════════════════════
MAX_VIDEO_SIZE = 500 * 1024 * 1024        # 500 MB
MAX_SUBTITLE_SIZE = 5 * 1024 * 1024       # 5 MB
MAX_ACTIVE_JOBS = 2                        # max concurrent processing jobs
MAX_JOBS_IN_MEMORY = 20                    # keep last N jobs in dict
ALLOWED_VIDEO_EXTS = {".mp4", ".m4v", ".mov", ".mkv"}
ALLOWED_SUB_EXTS = {".srt", ".vtt", ".txt"}
JOB_TTL = 3600                             # auto-clean jobs after 1 hour

# ═══════════════════════════════════════════════════════
# Job store
# ═══════════════════════════════════════════════════════
jobs = {}        # job_id -> job dict
jobs_lock = threading.Lock()

def _sanitize_filename(name: str) -> str:
    """Strip path separators and dangerous chars from filename."""
    name = name.replace("\\", "").replace("/", "")
    # Keep only safe chars
    name = re.sub(r'[^\w\.\- ]', '', name)
    if not name:
        name = "file"
    return name[:200]

def _mask_api_key(key: str) -> str:
    """Return masked key for logging."""
    if len(key) <= 8:
        return "***"
    return key[:4] + "..." + key[-4:]

def _cleanup_job_files(job: dict):
    """Remove uploaded file for a job."""
    vp = job.get("video_path")
    if vp and os.path.exists(vp):
        try:
            os.remove(vp)
        except:
            pass

def _prune_old_jobs():
    """Remove oldest completed/failed jobs when over limit."""
    now = time.time()
    # Remove expired
    expired = [jid for jid, j in list(jobs.items())
               if j.get("_completed_at") and (now - j["_completed_at"]) > JOB_TTL]
    for jid in expired:
        j = jobs.pop(jid, None)
        if j:
            _cleanup_job_files(j)

    # Trim if over max
    while len(jobs) > MAX_JOBS_IN_MEMORY:
        # Find oldest non-processing job
        candidates = [(jid, j.get("_completed_at", 0)) for jid, j in jobs.items()
                      if j.get("status") in ("completed", "failed")]
        if not candidates:
            break
        candidates.sort(key=lambda x: x[1])
        oldest_id = candidates[0][0]
        j = jobs.pop(oldest_id, None)
        if j:
            _cleanup_job_files(j)

# ═══════════════════════════════════════════════════════
# Routes
# ═══════════════════════════════════════════════════════
@app.get("/")
async def root():
    return FileResponse(str(BASE / "static" / "index.html"))

@app.post("/api/upload")
async def upload_files(
    video: UploadFile = File(...),
    subtitle: UploadFile = File(None),
    api_provider: str = Form("zhipu"),
    api_key: str = Form(""),
    tts_voice: str = Form("zh-CN-YunxiNeural"),
):
    _prune_old_jobs()

    # Validate video
    if not video.filename:
        raise HTTPException(400, "Video file is required")
    video_ext = os.path.splitext(video.filename)[1].lower()
    if video_ext not in ALLOWED_VIDEO_EXTS:
        raise HTTPException(400, f"Unsupported video format: {video_ext}")

    # Check video size before reading
    video_size = 0
    chunk_count = 0
    video_bytes = b""
    while True:
        chunk = await video.read(1024 * 1024)  # 1MB chunks
        if not chunk:
            break
        video_bytes += chunk
        video_size += len(chunk)
        chunk_count += 1
        if video_size > MAX_VIDEO_SIZE:
            raise HTTPException(413, f"Video too large (max {MAX_VIDEO_SIZE//1048576}MB)")

    if video_size < 1024:
        raise HTTPException(400, "Video file appears empty")

    job_id = uuid.uuid4().hex[:12]

    # Save video with sanitized extension
    video_path = str(UPLOADS / f"{job_id}_video{video_ext}")
    with open(video_path, "wb") as f:
        f.write(video_bytes)

    # Validate and save subtitle
    sub_text = None
    if subtitle and subtitle.filename:
        sub_ext = os.path.splitext(subtitle.filename)[1].lower()
        if sub_ext not in ALLOWED_SUB_EXTS:
            raise HTTPException(400, f"Unsupported subtitle format: {sub_ext}")

        sub_bytes = await subtitle.read()
        if len(sub_bytes) > MAX_SUBTITLE_SIZE:
            raise HTTPException(413, "Subtitle file too large (max 5MB)")
        if len(sub_bytes) < 10:
            raise HTTPException(400, "Subtitle file appears empty")

        sub_text = sub_bytes.decode("utf-8", errors="replace")

        # Basic format validation
        if not ("-->" in sub_text[:500] or sub_text.strip().startswith("WEBVTT")):
            raise HTTPException(400, "Subtitle file does not contain valid SRT/VTT format")

    if not sub_text:
        raise HTTPException(400, "Subtitle text is required")

    # Validate API key
    api_key = api_key.strip()
    if not api_key:
        raise HTTPException(400, "API Key is required")

    # Validate voice
    valid_voices = {"zh-CN-YunxiNeural", "zh-CN-XiaoxiaoNeural",
                    "zh-CN-YunjianNeural", "zh-CN-YunyangNeural"}
    if tts_voice not in valid_voices:
        raise HTTPException(400, f"Invalid voice: {tts_voice}")

    # Check concurrent job limit
    active = sum(1 for j in jobs.values() if j.get("status") == "processing")
    if active >= MAX_ACTIVE_JOBS:
        raise HTTPException(429, "Too many active jobs. Wait for current job to finish.")

    with jobs_lock:
        jobs[job_id] = {
            "status": "uploaded",
            "progress": 0,
            "total": 1,
            "step": "waiting",
            "video_path": video_path,
            "_api_key": api_key,  # stored but never exposed in status
            "config": {
                "api_provider": api_provider,
                "tts_voice": tts_voice,
            },
            "result": None,
            "_created_at": time.time(),
        }

    return {"job_id": job_id, "status": "uploaded"}

@app.post("/api/start/{job_id}")
async def start_processing(job_id: str):
    with jobs_lock:
        if job_id not in jobs:
            raise HTTPException(404, "Job not found")
        job = jobs[job_id]
        if job["status"] != "uploaded":
            raise HTTPException(400, f"Invalid status: {job['status']}")
        job["status"] = "processing"

    def run():
        job_dir = str(JOBS / job_id)
        output_dir = str(OUTPUT)
        try:
            def progress_callback(step, cur=0, tot=1):
                nonlocal_in_job(job_id, step, cur, tot)

            with jobs_lock:
                api_key = jobs[job_id].get("_api_key", "")
                config = {**jobs[job_id]["config"], "api_key": api_key}

            result = process_video(
                job["video_path"],
                job["subtitle_text"],
                output_dir,
                job_dir,
                config,
                progress_callback=progress_callback,
            )
            with jobs_lock:
                j = jobs.get(job_id)
                if j:
                    j["status"] = "completed"
                    j["result"] = result
                    j["step"] = "done"
                    j["_completed_at"] = time.time()
                    # Clear sensitive data
                    j.pop("_api_key", None)
                    j.pop("subtitle_text", None)
        except Exception as e:
            with jobs_lock:
                j = jobs.get(job_id)
                if j:
                    j["status"] = "failed"
                    # Don't leak internal paths in error
                    j["error"] = str(e).split("\n")[0][:200]
                    j["step"] = "error"
                    j["_completed_at"] = time.time()
                    j.pop("_api_key", None)
                    j.pop("subtitle_text", None)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return {"status": "started"}

def nonlocal_in_job(job_id, step, cur, tot):
    with jobs_lock:
        if job_id in jobs:
            jobs[job_id]["step"] = step
            jobs[job_id]["progress"] = cur
            jobs[job_id]["total"] = tot

@app.get("/api/status/{job_id}")
async def get_status(job_id: str):
    with jobs_lock:
        if job_id not in jobs:
            raise HTTPException(404, "Job not found")
        job = jobs[job_id].copy()

    # Strip sensitive/internal fields
    for sensitive in ("video_path", "subtitle_text", "_api_key", "_created_at", "_completed_at", "config"):
        job.pop(sensitive, None)

    return job

@app.get("/api/download/{job_id}/{file_type}")
async def download(job_id: str, file_type: str):
    if file_type not in ("zh", "bili"):
        raise HTTPException(400, "Invalid file type")

    with jobs_lock:
        if job_id not in jobs:
            raise HTTPException(404, "Job not found")
        job = jobs[job_id]
        if job["status"] != "completed" or not job["result"]:
            raise HTTPException(400, "Not ready")

    key = "zh_mp4" if file_type == "zh" else "bili_mp4"
    path = job["result"].get(key)
    if not path or not os.path.isfile(path):
        raise HTTPException(404, "File not found")

    filename = os.path.basename(path)
    return FileResponse(path, filename=filename, media_type="video/mp4")

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=5000, log_level="info")
