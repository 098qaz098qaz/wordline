# 逐词 · 英语跟读

Windows x64 离线听力与跟读工具。把本地视频或音频拖进窗口，等待逐词字幕生成，就能点词回听、留白跟读、听写和复习。语音识别、翻译和朗读均在本机运行。

[下载 Windows 客户端](https://github.com/098qaz098qaz/wordline/releases/latest) · [反馈问题](https://github.com/098qaz098qaz/wordline/issues)

### 用一段素材完成一次练习

1. 在「学习首页」打开素材或从上次的位置继续。右侧可设置每日听力目标，近七天统计按实际播放时间计算。
2. 在「精听跟读」选「逐句」或「全文」。按 `Ctrl+F` 搜索原文或译文，按回车定位。点击 `Aa` 调节字号或导出双语 SRT、TXT。按 `F11` 收起导航进入专注模式。
3. 在「跟读聚焦」点「留白跟读」，设置每句练几遍。原声结束后会留出开口时间，可以跟随实际播音时长，也可以指定秒数。全程无需录音。
4. 按 `Ctrl+D` 进入「听写训练」，点横线单听一词。按 `Ctrl+R` 重听本句，按 `Ctrl+Enter` 核对或继续。可以重写本句或只复习错句。
5. 右键收藏难词，打开「生词本」点「复习」。在原句中回想被遮住的词，按空格查看答案，按 `1` 标记再练，按 `2` 标记已掌握。
6. 按 `Ctrl+N` 打开「随听笔记」。点击「插入时间」记录播放点，点击笔记里的时间可跳回原声，笔记可导出为 Markdown。

### 播放与朗读

- 「逐句字幕」将时间、原文和中文分行呈现，「全文字幕」按段落阅读。两种视图都逐词高亮，左键单词从该词起点继续播。点击逐句字幕的时间或播放图标可只播放这一段。双语听背音频中的原声中文会与对应英文放在一起。
- 英文对应的中文译文可通过「显示译文」开关控制，选择会自动保存。录音中实际说出的中文属于原文。
- 右键单词直接加入生词本。生词保留原句、素材和时间点，重复收藏同一拼写时合并。
- 在「快捷键」里点击当前绑定，按下想用的组合键，或在录入框里点鼠标中键、侧键或带修饰键的鼠标键。按 Esc 取消录入，点「保存」后生效。默认 Shift + 左键只播该词，Ctrl + Shift + P 复听鼠标下或当前单词。
- 倍速可以拖动，也可以直接输入，范围为 `0.250×–3.000×`。
- 在「播放列表」新建、改名、分类或删除列表，按名称搜索列表，按文件名搜索条目。清空条目搜索后，可拖动排序或点击「上移」「下移」。删除列表或移出条目时保留源媒体。
- 播放器可选择单播停止、顺序播放、列表循环或单项循环。
- 点击逐句卡片的书签图标，或者右键时间轴设置书签。「书签」页支持重命名和回跳。选择 A、B 两个书签后，点击「区间播一次」到 B 停止，或点击「区间循环」反复播放 A–B。播放器下方可退出区间。
- 「播放队列」支持临时调整顺序、打乱后续条目和另存列表。可在「播放列表」中按文件名排序或将素材添加到其他列表。
- 按 `Ctrl+T` 打开朗读工作室，输入文字或导入 TXT、Markdown、DOCX 和有文字层的 PDF。可选 Kokoro 英文男女声和 Windows 系统音色，中文朗读使用已安装的中文音色。支持首句或选区试听、仅导出选区和保存自定义方案。试听最多合成首句的 88 个字符。导出的 WAV 内含原文和逐词时间点。
- 打开带逐词时间点的新版合成 WAV，在「整段停顿」点「试听整段」，边听边拖动滑块统一调整词间静音。默认保留句间停顿和本次用「逐词停顿」单独调整的位置。点击「应用到整段」后，在主窗口用「另存 WAV」保存新音频及同步时间点。原文件保持不变。推荐使用「逐词清读」生成的音频，连读中仍有声音的间隙会跳过。
- 原文段落、词级时间戳及中文译文会自动缓存。旧识别版本的缓存会在重新打开文件时更新一次。书签会跟随文件内容。缓存、书签、播放列表和生词本存放在 `%LOCALAPPDATA%\Wordline\study.sqlite3`。

### 源码运行和打包

在 Windows x64 上使用 Python 3.12 创建虚拟环境。

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\packaging\build_wordline.ps1
.\.venv\Scripts\python.exe -m shadowing_player.studio.launch
~~~

构建脚本会准备 Whisper Small 多语言识别、Argos 英中翻译和 Kokoro 英文合成模型，输出单文件 `dist\Wordline.exe`。首次构建需要联网。已打包的程序自带模型。自动识别的字幕文字、词语边界及机器译文可能有误。可运行 `.\.venv\Scripts\python.exe -m pytest -q` 执行测试。

外部组件、模型来源与各自的许可见 [第三方组件说明](packaging/licenses/WORDLINE.txt) 和 [构建脚本](packaging/build_wordline.ps1)。

本客户端以 MIT 许可的 Shadowing Player 为基础，复用了语音识别和分段链路。Windows 客户端使用 PySide6、Qt Multimedia 和 SQLite。[上游仓库](https://github.com/Lidashi1025/shadowing-player)

---

<details>
<summary>上游 Shadowing Player 的说明与构建方法</summary>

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

</details>
