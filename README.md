# Video2Chinese

**将英文视频自动转换为中文配音 + 中文字幕版本**，支持输出多音轨文件（可切换原声/配音）和 B 站直传版（硬字幕）。

---

## 目录

- [设计理念](#设计理念)
- [功能特性](#功能特性)
- [架构概览](#架构概览)
- [快速开始](#快速开始)
- [使用说明](#使用说明)
- [配置项](#配置项)
- [项目结构](#项目结构)
- [技术栈](#技术栈)
- [设计细节](#设计细节)
- [常见问题](#常见问题)
- [开源协议](#开源协议)
- [致谢](#致谢)

---

## 设计理念

Video2Chinese 诞生于一个具体的需求：将 deeplearning.ai 课程视频转为中文版本供个人学习。在实践中我们发现，市面上的视频翻译工具要么是付费 SaaS 服务，要么质量参差不齐。因此我们决定开源一套完整的、可本地运行的流水线。

### 核心原则

1. **本地优先** — 所有处理在本地完成，视频不上传第三方服务器（除翻译 API 调用外）。用户数据由用户自己掌控。
2. **音画字同步** — 翻译后的中文配音必须与原始视频的每一帧精确对齐。这不是简单的"替换音轨"，而是逐句切割、按时间轴拉伸/压缩，确保"听到的和看到的"完全一致。
3. **句子完整性** — 字幕文件（SRT/VTT）的断句往往不遵循语法边界。如果逐段生成 TTS，会出现"一句话拆成两半说"的割裂感。我们通过智能合并相邻片段来解决这个问题。
4. **生产可用** — 输出文件可直接用于 B 站投稿、本地播放或分享，不需要额外的后期处理。

---

## 功能特性

- **输入**：任意 MP4 视频 + 英文 SRT/VTT 字幕
- **翻译**：支持智谱 GLM-4-Flash（默认）和 OpenAI GPT-4o-mini
- **配音**：Microsoft Edge TTS（免费），可选 4 种中文音色（男女声）
- **智能分句**：自动合并跨字幕段的句子，TTS 朗读更自然
- **动态对齐**：每段配音按原始时间轴拉伸/压缩，精确同步
- **双输出**：
  - **中文版**：多音轨（英文原声 + 中文配音）+ 多字幕（英文 + 中文），播放器可自由切换
  - **B站版**：中文配音 + 中文硬字幕（burn-in），可直接上传 B 站
- **Web UI**：浏览器操作，上传→配置→转换→下载，实时进度反馈
- **CLI 命令行**：`skill/scripts/run.py` 一键处理，无需启动 Web 服务
- **OpenCode Skill**：集成到 opencode，对话即可完成转换

---

## 架构概览

```
┌──────────┐    ┌──────────────┐    ┌──────────────────┐
│  Browser  │◄──►│  FastAPI     │    │   Pipiline Core  │
│  (UI)     │    │  Backend     │───►│                  │
│           │    │              │    │  parser.py       │
│  upload   │    │  /api/upload │    │  chunker.py      │
│  config   │    │  /api/start  │    │  translator.py   │
│  progress │    │  /api/status │    │  tts_gen.py      │
│  download │    │  /api/downld │    │  audio_proc.py   │
└──────────┘    └──────┬───────┘    │  muxer.py         │
                       │            └────────┬─────────┘
                       │                     │
                 ┌─────▼──────┐       ┌──────▼───────┐
                 │  uploads/  │       │  edge-tts    │
                 │  output/   │       │  ffmpeg      │
                 └────────────┘       │  Zhipu/OpenAI│
                                       └──────────────┘
```

### 处理流程

```
视频 + 英文字幕
    │
    ▼
┌─────────────┐
│ 解析字幕     │  SRT/VTT → 时间轴 + 文本段
└──────┬──────┘
       ▼
┌─────────────┐
│ 智能分句     │  合并跨段句子，每组不超过 7 段或 50 秒
└──────┬──────┘
       ▼
┌─────────────┐
│ 批量翻译     │  12 段并行调用翻译 API
└──────┬──────┘
       ▼
┌─────────────┐
│ TTS 配音     │  每个句组生成连续中文语音
└──────┬──────┘
       ▼
┌─────────────┐
│ 切割+对齐    │  按原时间轴比例切分，rubberband 拉伸/压缩
└──────┬──────┘
       ▼
┌─────────────┐
│ 最终同步     │  concat 合并 → 整体 tempo 匹配视频时长
└──────┬──────┘
       ▼
┌─────────────┐
│ 合成输出     │  ffmpeg mux: 中文版 + B站版
└─────────────┘
```

---

## 快速开始

### 前置条件

- Windows 10/11（其他系统需自行适配 ffmpeg 路径）
- Python 3.10+
- [ffmpeg](https://ffmpeg.org/)（需加入 PATH，且版本 ≥ 6.0 以支持 rubberband）

### 安装

```bash
# 克隆或下载项目
cd video2chinese

# 安装依赖
pip install -r requirements.txt

# 启动
python app.py
```

或者直接双击 `start.bat`。

### 打开浏览器

访问 [http://127.0.0.1:5000](http://127.0.0.1:5000)

---

## 使用说明

### 1. 上传文件

| 文件 | 格式要求 | 说明 |
|------|---------|------|
| 视频 | MP4 (H.264) | 建议 ≤ 500MB，过大可先压缩 |
| 字幕 | SRT 或 VTT | 英文字幕，时间轴与视频匹配 |

> 如何获取字幕？大部分在线课程平台（Coursera、deeplearning.ai、edX 等）都提供英文字幕下载。YouTube 视频也可以通过 youtube-dl 提取字幕。

### 2. 配置

| 配置项 | 说明 |
|--------|------|
| **翻译接口** | 智谱 GLM-4-Flash（免费额度充足）或 OpenAI GPT-4o-mini |
| **API Key** | 对应接口的 API 密钥 |
| **配音音色** | 云希（男声）/ 晓晓（女声）/ 云健（男声）/ 云扬（男声） |
| **输出格式** | 中文版 + B站版，或仅 B站版 |

> 智谱 API Key 申请：[智谱开放平台](https://open.bigmodel.cn/)

### 3. 开始转换

点击"开始转换"，等待进度条走完。处理时间取决于视频长度和 TTS 生成速度，通常 10 分钟的视频约需 3-5 分钟。

### 4. 下载

完成后会自动显示下载按钮：
- **中文版**（多音轨）≈ 原始视频大小 × 1.2
- **B站版**（硬字幕）≈ 原始视频大小 × 0.8

---

## 命令行使用（无需 Web UI）

不想启动 Web 服务器？直接用命令行：

```bash
cd video2chinese
python skill/scripts/run.py \
  --video "path/to/video.mp4" \
  --subtitle "path/to/subtitles.srt" \
  --api-key "your_api_key" \
  --provider zhipu \
  --voice zh-CN-YunxiNeural
```

参数说明：

| 参数 | 说明 |
|------|------|
| `--video` / `-v` | 输入视频路径（MP4） |
| `--subtitle` / `-s` | 英文字幕路径（SRT/VTT） |
| `--api-key` / `-k` | 翻译 API Key |
| `--provider` / `-p` | zhipu（默认）或 openai |
| `--voice` | TTS 音色 |
| `--output` / `-o` | 输出目录（默认 ./output） |
| `--keep-temp` | 保留临时文件（调试用） |

## OpenCode Skill 使用

本项目包含一个 opencode skill，可直接在 opencode 对话中使用：

1. 确保 skill 已加载（opencode 会自动匹配）
2. 对 opencode 说："帮我把这个视频转成中文配音"
3. 提供视频和字幕文件路径，以及 API Key
4. opencode 会自动执行完整流水线

Skill 文件位于 `skill/SKILL.md`，描述了完整的处理流程和参数说明。

---

## 配置项

### 环境变量（可选）

| 变量 | 用途 |
|------|------|
| `VIDEO2CHINESE_PORT` | 服务端口，默认 5000 |
| `VIDEO2CHINESE_HOST` | 监听地址，默认 127.0.0.1 |

### API 配置

**智谱（默认）**

- 接口：`https://open.bigmodel.cn/api/paas/v4/chat/completions`
- 模型：`glm-4-flash`
- 价格：免费（有速率限制）
- 申请：https://open.bigmodel.cn/

**OpenAI**

- 接口：`https://api.openai.com/v1/chat/completions`
- 模型：`gpt-4o-mini`
- 价格：$0.15/1M input tokens
- Key：https://platform.openai.com/api-keys

---

## 项目结构

```
video2chinese/
├── app.py                 # FastAPI 服务入口
├── pipeline.py            # 核心处理流水线（Web/CLI/Skill 共用）
├── requirements.txt       # Python 依赖
├── start.bat              # Windows 一键启动
├── README.md              # 本文件
├── static/
│   └── index.html         # Web UI 前端
├── skill/
│   ├── SKILL.md           # OpenCode Skill 描述
│   └── scripts/
│       └── run.py         # 命令行处理脚本
├── uploads/               # 上传文件临时目录
└── output/                # 输出文件目录
```

---

## 技术栈

| 层 | 技术 |
|----|------|
| 后端框架 | FastAPI + Uvicorn |
| 前端 | 原生 HTML/CSS/JS（无框架依赖） |
| 翻译 API | 智谱 GLM-4-Flash / OpenAI GPT-4o-mini |
| 语音合成 | Microsoft Edge TTS（edge-tts） |
| 音视频处理 | FFmpeg + libx264 + libmp3lame + librubberband |
| 并发 | ThreadPoolExecutor（翻译并行 12 路） |

---

## 设计细节

### 智能分句策略

SRT/VTT 字幕的断句由时间轴决定，而非语法。我们的分句算法：

1. 检查每段字幕是否以句号/问号/感叹号结尾
2. 如果是 → 可能作为分句点（但不小于 3 段就强制分割）
3. 如果否 → 与后续段落合并
4. 硬限制：每组不超过 7 段或 50 秒

这样既保证了句子完整性，又避免了单个 TTS 请求过长导致超时。

### 音频同步方案

TTS 生成的语速与原始语音几乎不可能完全相同。我们的对齐策略：

1. **组内比例切割**：每个句组的 TTS 音频按各段原始时长比例切分
2. **段级 tempo 调整**：对每段单独使用 rubberband 拉伸/压缩
   - rubberband 算法保持音高不变，只改变语速
   - 调节范围限制在 0.4x–2.5x，超出则用静音占位
3. **全局 tempo 微调**：所有段落拼接后，整体再做一次 tempo 调整，精确匹配视频总时长

### 前端设计

Web UI 采用深色赛博朋克风格：
- 暗色背景 + 点阵网格（模拟 CRT 扫描线）
- 青色（#00f0c0）为主色调，金色为辅助色
- JetBrains Mono 等宽字体 + Noto Sans SC 中文字体
- 所有交互有细微动画反馈

---

## 常见问题

**Q: 为什么需要 API Key？翻译必须联网吗？**

A: 翻译调用云端大模型 API，目前不支持纯本地翻译。后续版本计划支持 Ollama 等本地模型。

**Q: 支持其他语言吗？**

A: 核心逻辑支持任意语言，但 UI 和 TTS 目前只针对中文。修改 `pipeline.py` 中的翻译 prompt 和 edge-tts voice 参数即可适配。

**Q: 处理速度太慢怎么办？**

A: TTS 是瓶颈。可尝试：
- 减少并发（降低翻译批大小可能提高稳定性）
- 使用更短的视频（建议单次 ≤ 30 分钟）
- 升级网络（TTS 需要访问微软 Azure 服务）

**Q: ffmpeg 报错 `rubberband` 不支持？**

A: 请升级 ffmpeg 到 6.0 以上版本，或使用带 `--enable-librubberband` 编译的版本。

**Q: 能处理中英混合字幕吗？**

A: 目前设计为纯英文字幕输入。如果字幕包含中文，翻译 API 会尝试"再次翻译"，结果不可控。

---

## 开源协议

MIT License

```
Copyright (c) 2026

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## 致谢

- [edge-tts](https://github.com/rany2/edge-tts) — 微软 Edge TTS 的 Python 封装
- [FFmpeg](https://ffmpeg.org/) — 音视频处理瑞士军刀
- [智谱 GLM](https://open.bigmodel.cn/) — 免费的中文大模型 API
- [FastAPI](https://fastapi.tiangolo.com/) — 高性能 Python Web 框架
- [deeplearning.ai](https://www.deeplearning.ai/) — 启发这个项目的课程平台

---

*本项目为个人学习工具，与 deeplearning.ai 无关联。使用请遵守目标视频平台的版权条款。*
