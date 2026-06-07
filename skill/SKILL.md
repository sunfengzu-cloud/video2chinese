---
name: video2chinese
description: >
  Convert English videos to Chinese-dubbed versions with synced audio and subtitles.
  Use this skill whenever the user wants to dub an English video into Chinese,
  translate a video's audio to Chinese, create Chinese subtitles for a video,
  or mentions "video2chinese", "视频转中文", or "中文配音". This skill handles
  the full pipeline: parsing subtitles → translating → TTS generation → audio
  alignment → muxing → outputting 中文版 (multi-track) and B站版 (hardsubbed).
  Trigger even if the user only says "dub this video" or "make this Chinese".
---

# Video2Chinese Skill

Converts an English video (MP4) with English subtitles (SRT/VTT) into two Chinese-dubbed versions:

- **中文版** — Multi-track MP4 with original English audio + Chinese TTS audio + English subtitles + Chinese subtitles (switchable in player)
- **B站版** — Chinese audio + Chinese subtitles burned into video, ready for Bilibili upload

## Prerequisites (handled by the skill)

The user needs these installed:
- Python 3.10+
- `pip install requests edge-tts`
- ffmpeg >= 6.0 in PATH (with `--enable-librubberband`)

The pipeline script is at `skill/scripts/run.py` relative to the project root.

## Workflow

When the user provides a video and subtitle file, follow these steps:

### 1. Locate files

The pipeline script is at `skill/scripts/run.py` relative to the project root.
If the user has a video and subtitle file somewhere on their system, use those.

### 2. Validate inputs

Check:
- Video is MP4 (or MOV/MKV with H.264 video)
- Subtitle is SRT or VTT format
- Subtitle contains `-->` markers (valid timecodes)
- Subtitle text is not empty
- ffmpeg is available (`ffmpeg -version`)

### 3. Get API key

The user needs an API key for translation. Two options:

| Provider | API Key | Get one |
|----------|---------|---------|
| **Zhipu** (default) | `xxx.xxx` format | https://open.bigmodel.cn/ |
| **OpenAI** | `sk-...` format | https://platform.openai.com/api-keys |

Ask the user for their API key. If they don't have one, point them to the appropriate URL.

### 4. Run the pipeline

Execute the run script with the video, subtitle, and API key:

```bash
python run.py \
  --video "path/to/video.mp4" \
  --subtitle "path/to/subtitles.srt" \
  --api-key "user_api_key" \
  --provider zhipu \
  --voice zh-CN-YunxiNeural \
  --output ./output
```

**Parameters explained:**
- `--provider`: `zhipu` (default, free) or `openai`
- `--voice`: TTS voice — `zh-CN-YunxiNeural` (male), `zh-CN-XiaoxiaoNeural` (female), `zh-CN-YunjianNeural`, `zh-CN-YunyangNeural`
- `--output`: Directory for output files (default `./output`)
- `--keep-temp`: Keep intermediate files for debugging (optional)

The script will print progress for each stage. Total processing time depends on video length (approx 3-5 min per 10 min of video).

### 5. Verify and deliver

After completion, two files will be in the output directory:
- `{video_name}_中文版.mp4` — Multi-track (English + Chinese audio, dual subtitles)
- `{video_name}_B站版.mp4` — Chinese audio + hardcoded Chinese subtitles

Confirm with the user that the files were created successfully and point them to the output location.

## Example

**User:** "I have this lecture video from Coursera, can you dub it into Chinese for me?"

**You should:**
1. Ask for the video file and subtitle file paths
2. Ask for an API key (Zhipu or OpenAI)
3. Run the pipeline from the project root:
   ```bash
   cd path/to/video2chinese
   python skill/scripts/run.py --video "path/to/lecture.mp4" --subtitle "path/to/lecture.srt" --api-key "xxx"
   ```
4. Show the user the output files

## Architecture (for troubleshooting)

```
Input: MP4 + SRT/VTT
  │
  ├── 1. Parse subtitles → segments with timestamps
  ├── 2. Smart chunking → merge sentence fragments (max 7 segs or 50s)
  ├── 3. Batch translate (12 parallel calls per batch)
  ├── 4. Edge-TTS per chunk → MP3 audio
  ├── 5. Split & tempo-adjust each segment to original timing
  ├── 6. Concatenate all segments → final audio
  ├── 7. Tempo match to video duration (rubberband)
  ├── 8. Mux: 中文版 (multi-track)
  └── 9. Hard-sub: B站版
```

## Troubleshooting

| Problem | Likely fix |
|---------|-----------|
| `NoAudioReceived` from edge-tts | Network issue, retry. The script auto-retries 3 times. |
| Audio doesn't match video length | Handled automatically by rubberband tempo adjustment |
| ffmpeg `rubberband` not found | Upgrade ffmpeg to >= 6.0 with librubberband enabled |
| Translation API timeout | Check API key validity and network connectivity |
| Subtitle file won't parse | Ensure it's valid SRT or VTT format with proper timecodes |
