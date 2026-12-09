$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $project
try {
    $python = Join-Path $project '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) {
        throw 'Create .venv with Python 3.12 x64 and install -e ".[dev]" first.'
    }

    $model = New-Item -ItemType Directory -Force 'models\faster-whisper-base.en'
    $revision = 'b9aa26eecb911386885c475d79736c5e76dd09bd'
    $registry = "https://huggingface.co/Systran/faster-whisper-base.en/resolve/$revision"
    $expected = '2A166925539A16005F14FF328359F9B9ADB9DC4FB631BB3B227526862E93E2EF'
    foreach ($filename in @('config.json', 'tokenizer.json', 'vocabulary.txt', 'model.bin')) {
        $destination = Join-Path $model.FullName $filename
        if (Test-Path -LiteralPath $destination) {
            if ($filename -ne 'model.bin' -or (Get-FileHash -LiteralPath $destination).Hash -eq $expected) {
                continue
            }
        }
        $temporary = "$destination.download"
        & curl.exe -fsSL --retry 3 --max-time 600 -o $temporary ($registry + '/' + $filename + '?download=true')
        if ($LASTEXITCODE -ne 0) { throw "Model download failed: $filename" }
        if ($filename -eq 'model.bin' -and (Get-FileHash -LiteralPath $temporary).Hash -ne $expected) {
            throw 'Model weights failed SHA-256 verification.'
        }
        Move-Item -LiteralPath $temporary -Destination $destination -Force
    }

    $translation = New-Item -ItemType Directory -Force 'models\argos-en-zh'
    $required = @('sentencepiece.model', 'model\model.bin', 'model\config.json', 'model\shared_vocabulary.json')
    $missing = @($required | Where-Object { -not (Test-Path -LiteralPath (Join-Path $translation.FullName $_)) })
    if ($missing.Count -gt 0) {
        $build = New-Item -ItemType Directory -Force 'build'
        $archive = Join-Path $build.FullName 'wordline-en-zh.argosmodel'
        $translationHash = '433E7C4F034D87FBE2353161E05F18646D7999452F801A4E1F0378522B9850AB'
        if (-not (Test-Path -LiteralPath $archive) -or (Get-FileHash -LiteralPath $archive).Hash -ne $translationHash) {
            $url = 'https://argos-net.com/v1/translate-en_zh-1_9.argosmodel'
            & curl.exe -fsSL --retry 2 --max-time 240 -o $archive $url
            if ($LASTEXITCODE -ne 0) { throw 'English to Chinese model download failed.' }
        }
        if ((Get-FileHash -LiteralPath $archive).Hash -ne $translationHash) {
            throw 'English to Chinese model failed SHA-256 verification.'
        }
        $prefix = 'translate-en_zh-1_9'
        tar.exe -xf $archive -C $translation.FullName --strip-components 1 "$prefix/model" "$prefix/sentencepiece.model" "$prefix/README.md" "$prefix/metadata.json"
        if ($LASTEXITCODE -ne 0) { throw 'Could not unpack the English to Chinese model.' }
    }

    & $python -m PyInstaller --noconfirm packaging/Wordline.spec
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
    Get-Item -LiteralPath 'dist\Wordline.exe'
}
finally {
    Pop-Location
}
