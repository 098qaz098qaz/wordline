$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $project
try {
    $python = Join-Path $project '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) {
        throw 'Create .venv with Python 3.12 x64 and install -e ".[dev]" first.'
    }

    $model = New-Item -ItemType Directory -Force 'models\faster-whisper-small'
    $revision = '536b0662742c02347bc0e980a01041f333bce120'
    $registry = "https://huggingface.co/Systran/faster-whisper-small/resolve/$revision"
    $expected = '3E305921506D8872816023E4C273E75D2419FB89B24DA97B4FE7BCE14170D671'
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

    $kokoro = New-Item -ItemType Directory -Force 'models\kokoro-tts'
    $kokoroOnnx = 'https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX-timestamped/resolve/dd4401a'
    $kokoroConfig = 'https://huggingface.co/hexgrad/Kokoro-82M/resolve/f3ff3571791e39611d31c381e3a41a3af07b4987/config.json'
    $kokoroAssets = @(
        @('model.onnx', "$kokoroOnnx/onnx/model.onnx", '651EA8291843A92276A4A003581A215CB07D15E47DDE6FCFB1B768F9A1682054'),
        @('vocab.json', $kokoroConfig, '5ABB01E2403B072BF03D04FDE160443E209D7A0DAD49A423BE15196B9B43C17F'),
        @('af_heart.bin', "$kokoroOnnx/voices/af_heart.bin", 'D583CCFF3CDCA2F7FAE535CB998AC07E9FCB90F09737B9A41FA2734EC44A8F0B'),
        @('am_michael.bin', "$kokoroOnnx/voices/am_michael.bin", '1D1F21DD8DA39C30705CD4C75D039D265E9BC4A2A93ED09BC9E1B1225EB95BA1')
    )
    foreach ($asset in $kokoroAssets) {
        $path = Join-Path $kokoro.FullName $asset[0]
        $hash = $asset[2]
        if ((Test-Path -LiteralPath $path) -and (Get-FileHash -LiteralPath $path).Hash -eq $hash) { continue }
        $staged = "$path.download"
        & curl.exe -fsSL --retry 2 --max-time 300 -o $staged ($asset[1] + '?download=true')
        if ($LASTEXITCODE -ne 0 -or (Get-FileHash -LiteralPath $staged).Hash -ne $hash) {
            throw "Kokoro asset failed verification: $($asset[0])"
        }
        Move-Item -LiteralPath $staged -Destination $path -Force
    }

    & $python -m PyInstaller --noconfirm packaging/Wordline.spec
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
    Get-Item -LiteralPath 'dist\Wordline.exe'
}
finally {
    Pop-Location
}
