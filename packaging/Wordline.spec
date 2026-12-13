from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_all, collect_data_files, collect_dynamic_libs, copy_metadata, get_package_paths,
)


root = Path(SPECPATH).resolve().parent
assets = root / "assets" / "studio"
model = root / "models" / "faster-whisper-small"
translation = root / "models" / "argos-en-zh"
kokoro = root / "models" / "kokoro-tts"

datas = [(str(assets / "wordline.ico"), "assets/studio")]
datas += [(str(path), "models/faster-whisper-small") for path in model.iterdir() if path.is_file()]
datas += [(str(translation), "models/argos-en-zh")]
for name in ("model.onnx", "vocab.json", "af_heart.bin", "am_michael.bin"):
    datas.append((str(kokoro / name), "models/kokoro-tts"))
datas += collect_data_files("opencc")
datas += collect_data_files("espeakng_loader")
datas += copy_metadata("espeakng-loader")
datas += copy_metadata("phonemizer")
datas += copy_metadata("pypinyin")
datas += [
    (str(root / "LICENSE"), "licenses/upstream"),
    (str(root / "packaging" / "licenses" / "WORDLINE.txt"), "licenses"),
]

# Qt's FFmpeg backend loads these shared libraries from the PySide6 wheel.
_, qt_path = get_package_paths("PySide6")
binaries = [
    (str(path), "PySide6")
    for path in Path(qt_path).glob("*.dll")
    if path.name.startswith(("avcodec-", "avformat-", "avutil-", "swresample-", "swscale-"))
]
binaries += collect_dynamic_libs("ctranslate2")
binaries += collect_dynamic_libs("espeakng_loader")
hiddenimports = []
for package in ("faster_whisper", "onnxruntime"):
    package_datas, package_binaries, package_imports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_imports

analysis = Analysis(
    [str(root / "src" / "shadowing_player" / "studio" / "launch.py")],
    pathex=[str(root / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["pytest", "pytestqt", "tkinter", "PIL", "mpv", "torch", "tensorflow"],
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    [],
    name="Wordline",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(assets / "wordline.ico"),
)
