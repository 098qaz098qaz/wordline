# 逐词 · 英语跟读

Windows x64 客户端。按下方说明构建 `dist/Wordline.exe`，打开后点击「导入视频」或拖入本地视频即可开始。英文识别和简体中文翻译均在本机运行。

- 当前段用底色和边线标记，英文读到的词单独高亮。左键单词从该词起点继续播放，点击卡片时间或播放图标可只播放这一段。
- 中文翻译显示在英文下方。取消「显示中文」可进入纯英文阅读，选择会自动保存。
- 右键单词直接加入生词本。生词保留原句、素材和时间点，重复收藏同一拼写时合并。
- 倍速可以拖动，也可以直接输入，范围为 `0.250×–3.000×`。
- 导入的多个视频会加入本地播放列表，可调整顺序、移除条目和切换自动播放下一项。
- 点击字幕卡片右上角的书签图标，标记该段起点。右键时间轴可以标记任意位置，时间轴旁的按钮可标记当前播放位置。「书签」页里可以回跳和移除本视频的书签。
- 英文段落、词级时间戳及中文译文会自动缓存。重新导入同一内容时可复用缓存，书签也会跟随文件内容。缓存、书签、播放列表和生词本存放在 `%LOCALAPPDATA%\Wordline\study.sqlite3`。

### 源码运行和打包

在 Windows x64 上使用 Python 3.12 创建虚拟环境。

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\packaging\build_wordline.ps1
.\.venv\Scripts\python.exe -m shadowing_player.studio.launch
~~~

构建脚本会下载并校验 Whisper 和 Argos 模型，输出单文件 `dist\Wordline.exe`。已打包的程序自带模型。字幕文字、词语边界及译文均由模型生成。

本客户端以 MIT 许可的 Shadowing Player 为基础，复用了语音识别和分段链路。Windows 客户端使用 PySide6、Qt Multimedia 和 SQLite。[上游仓库](https://github.com/Lidashi1025/shadowing-player)

---

# Shadowing Player · 儿童影子跟读播放器

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows%2011-0078D6)](#environment)
[![Python](https://img.shields.io/badge/python-3.12%E2%80%933.14-3776AB)](#environment)

Local Windows player for **sentence-level shadowing practice**. It treats subtitle cues as practice units, supports common video containers, single-sentence loop, gap pauses, pitch-preserving speed control, bilingual subtitles, offline ASR (auto/en/zh), and export of starred sentences.

Windows 本机播放器：以字幕为句子单位，支持常见视频格式、逐句跟读、单句精听、变速不变调、双语字幕、离线转写（自动/英/中），以及收藏句导出。

> Current focus: product v2 playback / practice loop. Recording, child lock, and learning analytics are intentionally out of scope for now.

## Why this exists

Most video players are built for watching. Language practice needs:

- jump by **sentence**, not only by second
- repeat with **controlled gaps**
- keep pitch when slowing down
- work **offline** after model download
- keep progress and favorites across sessions

Shadowing Player is a small, local tool for that workflow—useful for parents, self-learners, and anyone drilling with subtitled video.

## Features

- **Watch mode**: continuous playback with sentence list + large subtitle panel
- **Sentence shadowing**: play each sentence 1–3 times, pause by duration × gap multiplier
- **Single-sentence loop**: infinite loop of the current cue; Space pauses/resumes
- **Speed control**: `0.50×–1.00×` with mpv `scaletempo2` (pitch preserved)
- **Subtitles**: external `.srt`/`.ass`, embedded text tracks, or offline English ASR
- **Bilingual display**: English / bilingual / hidden; Chinese from existing subs aligned by time overlap
- **Favorites & resume**: per-video progress, video favorites, sentence favorites, cross-video review list
- **Local-first**: settings and SQLite progress under `%LOCALAPPDATA%\ShadowingPlayer\`

## Environment

- Windows 11 x64
- Python 3.12–3.14 x64 (validated on 3.14.3)
- `vendor/libmpv/libmpv-2.dll` — see [vendor/libmpv/README.md](vendor/libmpv/README.md) (**check LGPL/GPL before redistributing**)
- `ffmpeg.exe` and `ffprobe.exe` on `PATH` (embedded subtitle extraction)
- First-time ASR downloads faster-whisper `small` over the network; transcription runs on local CPU
- ASR language and starred export live under **Tools**
- **Recording compare**: 录音 → 听录音 / 听原句 (mic required; files in `%LOCALAPPDATA%\ShadowingPlayer\recordings\`)

## Install & run

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m shadowing_player
```

Open a `.mkv` / `.mp4`, or drag a file onto the window.

Subtitle resolution order:

1. External `.srt` / `.ass` next to the video (same name or language suffix)
2. Embedded text tracks (English preferred)
3. Optional offline English transcription with faster-whisper when no text subs exist

Image-based subtitles cannot build a sentence list; the app shows a clear message.

Recent files list the last 8 still-existing videos. Folder-package users can create a desktop shortcut via **Tools**.

## Keyboard shortcuts

| Key | Action |
|---|---|
| Ctrl+O | Open video |
| Ctrl+H | Recent files |
| Space | Play/pause; also pause/resume gap countdown |
| ← | Replay current sentence (double-tap within 400ms = previous) |
| Ctrl+← | Previous sentence |
| → | Next sentence |
| ↑ / ↓ | Speed ±0.05 |
| L | Toggle single-sentence loop |
| M | Cycle English / bilingual / hide subs |
| Tab | Cycle playback mode |
| S | Favorite current sentence |
| R | Open cross-video review list |
| F | Fullscreen |
| F1 | Shortcut settings |

All of the above also have dock buttons. Shortcuts are editable under **Tools → Shortcut settings**.

## Data locations

| Kind | Path |
|---|---|
| Settings | `%LOCALAPPDATA%\ShadowingPlayer\settings.json` |
| Progress / favorites | `%LOCALAPPDATA%\ShadowingPlayer\data.sqlite` |
| Source-install models | `%LOCALAPPDATA%\ShadowingPlayer\models\faster-whisper-small` |
| Folder-package models | `models\faster-whisper-small` next to the app |
| Transcription cache | `cache\transcriptions\<hash>.srt` (app directory) |

## Version & logs

```powershell
.\.venv\Scripts\python.exe -m shadowing_player --version
```

Inside the app: **Tools → About** shows version, repo link, and log path.

Runtime log:

```text
%LOCALAPPDATA%\ShadowingPlayer\shadowing-player.log
```

If embedded subtitles fail, confirm `ffprobe` is on `PATH`. External `.srt`/`.ass` still work without it; the status bar warns at startup when ffprobe is missing.

**Tools → 环境检查** shows libmpv / ffmpeg / model status. On first runs with optional gaps, a checklist may open automatically (you can dismiss future prompts).

## Tests

```powershell
# Preferred for CI / day-to-day: unit tests only
.\.venv\Scripts\python.exe -m pytest tests/unit -q

# Full suite (includes Qt integration tests)
.\.venv\Scripts\python.exe -m pytest -q
```

## Packaging notes

Windows folder packaging scripts live under `packaging/`. See [packaging/README.md](packaging/README.md).

```powershell
# Slim portable zip for GitHub Releases (model downloads on first ASR)
.\packaging\build_windows.ps1 -SkipModel -Zip
```

Built artifacts in `build/` and `dist/` are not committed.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md), [ROADMAP.md](ROADMAP.md), and [CHANGELOG.md](CHANGELOG.md).  
Issues and PRs are welcome—especially install friction on clean Windows machines, subtitle edge cases, and accessibility.

## License

[MIT](LICENSE)

Third-party runtimes (libmpv, ffmpeg, faster-whisper models, PySide6/Qt) remain under their own licenses. Place redistributable binaries according to their terms when you ship a packaged build.
