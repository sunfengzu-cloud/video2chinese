#!/usr/bin/env python3
"""
Standalone CLI: Convert English video + subtitles → Chinese-dubbed MP4.

Usage:
    python run.py --video input.mp4 --subtitle subs.srt --api-key your_key
                  [--provider zhipu|openai] [--voice zh-CN-YunxiNeural]
                  [--output ./output] [--keep-temp]

Dependencies: pip install requests edge-tts
External: ffmpeg >= 6.0 (with librubberband)
"""
import argparse, os, sys, json, time

# Add parent dir to path so we can import pipeline
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from pipeline import process_video

def main():
    parser = argparse.ArgumentParser(
        description="Convert English video to Chinese-dubbed version",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python run.py --video lesson.mp4 --subtitle subs.srt --api-key sk-xxx
  python run.py -v input.mp4 -s subs.vtt -k sk-xxx --provider openai
  python run.py -v input.mp4 -s subs.srt -k sk-xxx --voice zh-CN-XiaoxiaoNeural
        """)

    parser.add_argument("-v", "--video", required=True, help="Path to input MP4 video")
    parser.add_argument("-s", "--subtitle", required=True, help="Path to English subtitle file (.srt or .vtt)")
    parser.add_argument("-k", "--api-key", required=True, help="API key for translation service")
    parser.add_argument("-p", "--provider", default="zhipu", choices=["zhipu", "openai"],
                        help="Translation provider (default: zhipu)")
    parser.add_argument("--voice", default="zh-CN-YunxiNeural",
                        choices=["zh-CN-YunxiNeural", "zh-CN-XiaoxiaoNeural",
                                 "zh-CN-YunjianNeural", "zh-CN-YunyangNeural"],
                        help="TTS voice (default: zh-CN-YunxiNeural)")
    parser.add_argument("-o", "--output", default="./output", help="Output directory (default: ./output)")
    parser.add_argument("--keep-temp", action="store_true", help="Keep temporary files after processing")

    args = parser.parse_args()

    # Validate inputs
    if not os.path.isfile(args.video):
        print(f"Error: Video file not found: {args.video}", file=sys.stderr)
        sys.exit(1)
    if not os.path.isfile(args.subtitle):
        print(f"Error: Subtitle file not found: {args.subtitle}", file=sys.stderr)
        sys.exit(1)

    video_ext = os.path.splitext(args.video)[1].lower()
    if video_ext not in (".mp4", ".m4v", ".mov", ".mkv"):
        print(f"Warning: Unusual video extension '{video_ext}', proceeding anyway", file=sys.stderr)

    sub_ext = os.path.splitext(args.subtitle)[1].lower()
    if sub_ext not in (".srt", ".vtt", ".txt"):
        print(f"Warning: Unusual subtitle extension '{sub_ext}', proceeding anyway", file=sys.stderr)

    # Read subtitle
    with open(args.subtitle, "r", encoding="utf-8", errors="replace") as f:
        subtitle_text = f.read()

    if not subtitle_text.strip():
        print("Error: Subtitle file is empty", file=sys.stderr)
        sys.exit(1)

    # Check ffmpeg
    try:
        r = os.system("ffmpeg -version >nul 2>&1")
        if r != 0:
            print("Error: ffmpeg not found in PATH. Please install ffmpeg >= 6.0", file=sys.stderr)
            sys.exit(1)
    except:
        print("Error: ffmpeg check failed", file=sys.stderr)
        sys.exit(1)

    output_dir = os.path.abspath(args.output)
    os.makedirs(output_dir, exist_ok=True)

    job_dir = os.path.join(output_dir, f".job_{int(time.time())}")

    config = {
        "api_provider": args.provider,
        "api_key": args.api_key,
        "tts_voice": args.voice,
    }

    video_name = os.path.splitext(os.path.basename(args.video))[0]

    print(f"\n{'='*55}")
    print(f"  Video:    {os.path.basename(args.video)}")
    print(f"  Subtitles: {os.path.basename(args.subtitle)}")
    print(f"  Provider: {args.provider}")
    print(f"  Voice:    {args.voice}")
    print(f"  Output:   {output_dir}/")
    print(f"{'='*55}\n")

    def progress(step, cur=0, tot=1):
        labels = {
            "parsing": "Parsing subtitles",
            "translating": f"Translating ({cur}/{tot})",
            "translated": f"Translation done ({tot} segments)",
            "chunked": f"Chunked into {tot} groups",
            "tts": f"Generating TTS ({cur}/{tot})",
            "splitting": f"Splitting & aligning ({cur}/{tot})",
            "concat": "Concatenating audio",
            "tempo": "Adjusting speed to match video",
            "vtt": "Generating subtitle files",
            "muxed": f"Muxed 中文版 ({cur//1048576} MB)",
            "bili": f"Muxed B站版 ({cur//1048576} MB)",
            "done": "Done!",
        }
        msg = labels.get(step, step)
        print(f"  [{step}] {msg}")

    try:
        result = process_video(
            args.video, subtitle_text, output_dir, job_dir, config,
            progress_callback=progress
        )
        print(f"\n{'='*55}")
        print(f"  Success!")
        print(f"  中文版:  {os.path.basename(result['zh_mp4'])}  ({result['zh_size']//1048576} MB)")
        print(f"  B站版:   {os.path.basename(result['bili_mp4'])}  ({result['bili_size']//1048576} MB)")
        print(f"{'='*55}")
    except Exception as e:
        print(f"\n  Error: {e}", file=sys.stderr)
        if args.keep_temp:
            print(f"  Temp dir: {job_dir}", file=sys.stderr)
        sys.exit(1)
    finally:
        if not args.keep_temp and os.path.isdir(job_dir):
            import shutil
            shutil.rmtree(job_dir, ignore_errors=True)

if __name__ == "__main__":
    main()
