"""
Core pipeline: English video + English subtitles → Chinese-dubbed video
"""
import os, re, json, shutil, subprocess, time, sys
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests

def ts_to_sec(ts):
    hh, mm, ss = ts.split(":")
    return int(hh)*3600 + int(mm)*60 + float(ss)

def sec_to_ts(s):
    h = int(s // 3600)
    m = int((s % 3600) // 60)
    return f"{h:02d}:{m:02d}:{s%60:06.3f}"

def get_duration(path):
    ff = subprocess.run(["ffmpeg", "-i", path, "-f", "null", "-"],
                       capture_output=True, text=True, errors="replace")
    dur_m = re.search(r"(?:time=|Duration: )(\d+):(\d+):(\d+\.\d+)", ff.stderr)
    if dur_m:
        return float(dur_m.group(3)) + int(dur_m.group(2))*60 + int(dur_m.group(1))*3600
    return 0

# ── Subtitle parsing ──
def parse_srt(text):
    """Parse SRT text into [(timing, text), ...] with VTT-style timing"""
    blocks = text.strip().replace("\r\n", "\n").split("\n\n")
    segments = []
    for block in blocks:
        lines = block.strip().split("\n")
        if len(lines) < 3:
            continue
        time_line = lines[1]
        time_line = time_line.replace(",", ".")
        texts = [l.strip() for l in lines[2:] if l.strip()]
        if texts:
            segments.append((time_line, " ".join(texts)))
    return segments

def parse_vtt(text):
    """Parse VTT text into [(timing, text), ...]"""
    lines = text.strip().replace("\r\n", "\n").split("\n")
    segments = []
    i = 0
    while i < len(lines):
        l = lines[i].strip()
        if "-->" in l and not l.startswith("X-"):
            timing = l
            texts = []
            i += 1
            while i < len(lines) and lines[i].strip() and not lines[i].strip().isdigit() and "-->" not in lines[i]:
                if not lines[i].strip().startswith("X-"):
                    texts.append(lines[i].strip())
                i += 1
            if texts:
                segments.append((timing, " ".join(texts)))
        else:
            i += 1
    return segments

def detect_format(text):
    if text.strip().startswith("WEBVTT"):
        return "vtt"
    if "-->" in text[:200]:
        first_line = text.strip().split("\n")[0].strip()
        if first_line.isdigit():
            return "srt"
    return "vtt"

def parse_subtitles(text, fmt=None):
    if fmt is None:
        fmt = detect_format(text)
    if fmt == "srt":
        return parse_srt(text)
    return parse_vtt(text)

# ── Smart chunking ──
def chunk_segments(segments, max_segs=7, max_secs=50):
    chunks = []
    chunk_start = 0
    for idx, (timing, txt) in enumerate(segments):
        ends_punct = txt.rstrip().endswith((".", "!", "?"))
        chunk_segs = idx - chunk_start + 1
        chunk_secs = sum(
            ts_to_sec(segments[i][0].split(" --> ")[1]) - ts_to_sec(segments[i][0].split(" --> ")[0])
            for i in range(chunk_start, idx+1))
        force = (ends_punct and chunk_segs >= 3) or chunk_segs >= max_segs or chunk_secs >= max_secs
        if force or idx == len(segments)-1:
            chunks.append((chunk_start, idx))
            chunk_start = idx + 1
    return chunks

# ── Translation ──
def translate_segments(segments, api_provider="zhipu", api_key="", progress_callback=None):
    """Translate segments using specified API provider"""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    
    results = [None] * len(segments)
    session = requests.Session()
    
    def translate_one(idx, text):
        if not text.strip():
            return idx, ""
        
        if api_provider == "zhipu":
            session.headers.update({"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"})
            prompt = f"Translate this to Chinese (natural, conversational). Only reply with the translation.\n\n{text}"
            for attempt in range(3):
                try:
                    resp = session.post("https://open.bigmodel.cn/api/paas/v4/chat/completions",
                        json={"model": "glm-4-flash", "messages": [{"role": "user", "content": prompt}], "temperature": 0.3},
                        timeout=30)
                    zh = resp.json()["choices"][0]["message"]["content"].strip().strip("\"'")
                    return idx, zh
                except:
                    time.sleep(1)
        
        elif api_provider == "openai":
            prompt = f"Translate this to Chinese (natural, conversational). Only reply with the translation.\n\n{text}"
            for attempt in range(3):
                try:
                    resp = session.post(
                        "https://api.openai.com/v1/chat/completions",
                        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                        json={"model": "gpt-4o-mini", "messages": [{"role": "user", "content": prompt}], "temperature": 0.3},
                        timeout=30)
                    zh = resp.json()["choices"][0]["message"]["content"].strip().strip("\"'")
                    return idx, zh
                except:
                    time.sleep(1)
        
        return idx, ""
    
    batch_size = 12
    for batch_start in range(0, len(segments), batch_size):
        batch = segments[batch_start:batch_start+batch_size]
        with ThreadPoolExecutor(max_workers=batch_size) as ex:
            futures = {ex.submit(translate_one, batch_start+i, txt): i for i, (_, txt) in enumerate(batch)}
            for f in as_completed(futures):
                idx, zh = f.result()
                results[idx] = zh
        if progress_callback:
            n = min(batch_start + batch_size, len(segments))
            progress_callback("translating", n, len(segments))
    
    while len(results) < len(segments):
        results.append("")
    return results[:len(segments)]

# ── TTS ──
def do_tts(text, outpath, voice="zh-CN-YunxiNeural"):
    """Generate TTS via edge-tts CLI"""
    for attempt in range(3):
        try:
            subprocess.run(
                ["edge-tts", "--voice", voice, "--text", text, "--write-media", outpath],
                capture_output=True, timeout=120)
            if os.path.exists(outpath) and os.path.getsize(outpath) > 100:
                return True
        except subprocess.TimeoutExpired:
            pass
        except:
            pass
        time.sleep(1)
    # fallback silence
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                   "-t", "5", "-c:a", "libmp3lame", "-q:a", "2", outpath],
                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return False

# ── Main process function ──
def process_video(video_path, subtitle_text, output_dir, job_dir, config, progress_callback=None):
    """
    Main processing pipeline.
    
    Args:
        video_path: path to uploaded MP4
        subtitle_text: English subtitle text (SRT or VTT)
        output_dir: directory for final outputs
        job_dir: temp working directory for this job
        config: dict with keys:
            - api_provider: "zhipu" or "openai"
            - api_key: API key
            - tts_voice: edge-tts voice name
        progress_callback: fn(step, current, total)
    """
    os.makedirs(job_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)
    
    def progress(step, cur=0, tot=1):
        if progress_callback:
            progress_callback(step, cur, tot)
    
    # ── 1. Parse subtitles ──
    progress("parsing")
    segments = parse_subtitles(subtitle_text)
    if not segments:
        raise ValueError("No subtitles found in uploaded file")
    
    total_segs = len(segments)
    progress("parsed", total_segs, total_segs)
    
    # ── 2. Translate ──
    cache_trans = os.path.join(job_dir, "translations.json")
    if os.path.exists(cache_trans):
        with open(cache_trans, "r", encoding="utf-8") as f:
            zh_segments = json.load(f)
        progress("translated", len(zh_segments), total_segs)
    else:
        zh_segments = translate_segments(
            segments, config.get("api_provider", "zhipu"),
            config.get("api_key", ""),
            progress_callback=lambda step, cur, tot: progress("translating", cur, tot))
        while len(zh_segments) < total_segs:
            zh_segments.append("")
        zh_segments = zh_segments[:total_segs]
        with open(cache_trans, "w", encoding="utf-8") as f:
            json.dump(zh_segments, f, ensure_ascii=False)
        progress("translated", total_segs, total_segs)
    
    # ── 3. Chunk ──
    chunks = chunk_segments(segments)
    progress("chunked", len(chunks), len(chunks))
    
    # ── 4. TTS ──
    for ci, (seg_start, seg_end) in enumerate(chunks):
        out = os.path.join(job_dir, f"chunk_{ci:04d}_raw.mp3")
        if os.path.exists(out) and os.path.getsize(out) > 100:
            pass  # already done
        else:
            zh_text = "".join(zh_segments[i] for i in range(seg_start, seg_end+1))
            zh_text = zh_text.replace("  ", " ").strip()
            if not zh_text:
                zh_text = "。"
            do_tts(zh_text, out, config.get("tts_voice", "zh-CN-YunxiNeural"))
        progress("tts", ci+1, len(chunks))
    
    # ── 5. Split & tempo ──
    all_seg_audio = []
    for ci, (seg_start, seg_end) in enumerate(chunks):
        raw_chunk = os.path.join(job_dir, f"chunk_{ci:04d}_raw.mp3")
        chunk_dur = get_duration(raw_chunk)
        
        if chunk_dur < 0.01:
            for si in range(seg_start, seg_end+1):
                t1, t2 = segments[si][0].split(" --> ")
                dur = ts_to_sec(t2) - ts_to_sec(t1)
                sf = os.path.join(job_dir, f"seg_{si:04d}_final.mp3")
                subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"anullsrc=r=24000:cl=mono",
                               "-t", str(max(dur, 0.1)), "-c:a", "libmp3lame", "-q:a", "2", sf],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                all_seg_audio.append(sf)
            continue
        
        seg_times = [ts_to_sec(segments[i][0].split(" --> ")[1]) - ts_to_sec(segments[i][0].split(" --> ")[0])
                     for i in range(seg_start, seg_end+1)]
        total_target = sum(seg_times)
        ratio = chunk_dur / total_target if total_target > 0 else 1
        cumulative = 0.0
        num_segs = len(seg_times)
        
        for si_idx, (si, seg_dur) in enumerate(zip(range(seg_start, seg_end+1), seg_times)):
            raw_seg = os.path.join(job_dir, f"seg_{si:04d}_raw.mp3")
            extract_dur = seg_dur * ratio
            actual_extract = min(extract_dur, chunk_dur - cumulative - 0.001)
            if actual_extract < 0.01:
                actual_extract = 0.5
            
            subprocess.run(["ffmpeg", "-y", "-ss", str(cumulative), "-i", raw_chunk,
                           "-t", str(actual_extract), "-c:a", "libmp3lame", "-q:a", "2", raw_seg],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            cumulative += actual_extract
            
            if not os.path.exists(raw_seg) or os.path.getsize(raw_seg) < 100:
                subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"anullsrc=r=24000:cl=mono",
                               "-t", str(max(seg_dur*0.5, 0.3)), "-c:a", "libmp3lame", "-q:a", "2", raw_seg],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                actual_extract = seg_dur * 0.5
            
            adj = os.path.join(job_dir, f"seg_{si:04d}_final.mp3")
            needed_tempo = actual_extract / max(seg_dur, 0.1) if seg_dur > 0.1 else 1.0
            if abs(needed_tempo - 1.0) > 0.03:
                t = max(0.4, min(2.5, needed_tempo))
                subprocess.run(["ffmpeg", "-y", "-i", raw_seg, "-af", f"rubberband=tempo={t:.4f}",
                               "-c:a", "libmp3lame", "-q:a", "2", adj],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                subprocess.run(["ffmpeg", "-y", "-i", raw_seg, "-c:a", "libmp3lame", "-q:a", "2", adj],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            
            if not os.path.exists(adj) or os.path.getsize(adj) < 100:
                subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"anullsrc=r=24000:cl=mono",
                               "-t", str(max(seg_dur*0.8, 0.3)), "-c:a", "libmp3lame", "-q:a", "2", adj],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            all_seg_audio.append(adj)
        
        progress("splitting", ci+1, len(chunks))
    
    # ── 6. Concat ──
    concat_dir = os.path.join(job_dir, "concat_segs")
    os.makedirs(concat_dir, exist_ok=True)
    concat_list = os.path.join(job_dir, "concat.txt")
    with open(concat_list, "w") as f:
        for idx, sa in enumerate(all_seg_audio):
            dst = os.path.join(concat_dir, f"s{idx:04d}.mp3")
            shutil.copy2(sa, dst)
            f.write(f"file '{dst}'\n")
    
    final_mp3 = os.path.join(job_dir, "final.mp3")
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_list,
                   "-c", "copy", final_mp3], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if not os.path.exists(final_mp3):
        raise RuntimeError("Audio concatenation failed")
    
    progress("concat")
    
    # ── 7. Final tempo ──
    adur = get_duration(final_mp3)
    vdur = get_duration(video_path)
    if adur and vdur and abs(adur - vdur) > 0.5:
        t = adur / vdur
        adj_final = os.path.join(job_dir, "final_adjusted.mp3")
        subprocess.run(["ffmpeg", "-y", "-i", final_mp3, "-af", f"rubberband=tempo={t:.4f}",
                       "-c:a", "libmp3lame", "-q:a", "2", adj_final],
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.replace(adj_final, final_mp3)
        progress("tempo")
    
    # ── 8. Create Chinese VTT ──
    zh_vtt = os.path.join(job_dir, "zh_subs.vtt")
    with open(zh_vtt, "w", encoding="utf-8") as f:
        f.write("WEBVTT\nX-TIMESTAMP-MAP=LOCAL:00:00:00.000\n\n")
        for idx, (timing, _) in enumerate(segments):
            f.write(f"\n{idx+1}\n{timing}\n{zh_segments[idx]}\n")
    progress("vtt")
    
    # ── 9. Create original English VTT ──
    en_vtt = os.path.join(job_dir, "en_subs.vtt")
    with open(en_vtt, "w", encoding="utf-8") as f:
        f.write("WEBVTT\nX-TIMESTAMP-MAP=LOCAL:00:00:00.000\n\n")
        for idx, (timing, txt) in enumerate(segments):
            f.write(f"\n{idx+1}\n{timing}\n{txt}\n")
    
    # ── 10. Mux multi-track ──
    base = os.path.splitext(os.path.basename(video_path))[0]
    zh_mp4 = os.path.join(output_dir, f"{base}_中文版.mp4")
    tmp_zh = zh_mp4 + ".tmp.mp4"
    
    r = subprocess.run(["ffmpeg", "-y",
        "-i", video_path, "-i", final_mp3, "-i", zh_vtt, "-i", en_vtt,
        "-map", "0:v:0", "-map", "0:a:0", "-map", "1:a:0", "-map", "3", "-map", "2",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-c:s", "mov_text",
        "-metadata:s:a:0", "language=eng", "-metadata:s:a:0", "title=English",
        "-metadata:s:a:1", "language=zho", "-metadata:s:a:1", "title=中文配音",
        "-metadata:s:s:0", "language=eng", "-metadata:s:s:0", "title=English",
        "-metadata:s:s:1", "language=zho", "-metadata:s:s:1", "title=中文",
        "-disposition:a:0", "default", "-disposition:a:1", "none",
        "-disposition:s:0", "default", "-disposition:s:1", "none",
        tmp_zh], capture_output=True, text=True, errors="replace")
    if r.returncode != 0:
        err = r.stderr[-200:] if r.stderr else "unknown"
        raise RuntimeError(f"Mux failed")
    if not os.path.exists(tmp_zh) or os.path.getsize(tmp_zh) < 1000:
        raise RuntimeError("Mux produced empty file")
    os.replace(tmp_zh, zh_mp4)
    progress("muxed", os.path.getsize(zh_mp4))
    
    # ── 11. B站版 ──
    bili_mp4 = os.path.join(output_dir, f"{base}_B站版.mp4")
    tmp_bili = bili_mp4 + ".tmp.mp4"
    vtt_esc = zh_vtt.replace("\\", "/").replace(":", "\\:")
    
    r = subprocess.run(["ffmpeg", "-y",
        "-i", zh_mp4, "-map", "0:v:0", "-map", "0:a:1",
        "-vf", f"subtitles='{vtt_esc}':fontsdir='C\\:/Windows/Fonts'",
        "-c:v", "libx264", "-crf", "22", "-preset", "slow",
        "-c:a", "aac", "-b:a", "128k", tmp_bili],
        capture_output=True, text=True, errors="replace")
    if r.returncode != 0:
        raise RuntimeError("B站版 failed")
    if not os.path.exists(tmp_bili) or os.path.getsize(tmp_bili) < 1000:
        raise RuntimeError("B站版 produced empty file")
    os.replace(tmp_bili, bili_mp4)
    progress("bili", os.path.getsize(bili_mp4))
    
    # Cleanup temp
    shutil.rmtree(job_dir, ignore_errors=True)
    
    progress("done")
    return {
        "zh_mp4": zh_mp4,
        "bili_mp4": bili_mp4,
        "zh_size": os.path.getsize(zh_mp4),
        "bili_size": os.path.getsize(bili_mp4),
    }
