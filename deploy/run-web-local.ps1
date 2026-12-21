[CmdletBinding()]
param([switch]$RebuildFrontend)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$engine = Join-Path $root 'engine'
$desktop = Join-Path $root 'desktop'
$python = Join-Path $engine '.venv\Scripts\python.exe'
$envFile = Join-Path $root '.env'
$defaults = @{
    SCHEDULER_UNLOCK_PRICE_TWD = '29'
    SCHEDULER_PREVIEW_DAYS = '7'
    SCHEDULER_ADMIN_SECRET = 'local-dev-only'
    SCHEDULER_WEBHOOK_SECRET = ([Guid]::NewGuid().ToString('N') + [Guid]::NewGuid().ToString('N'))
    SCHEDULER_TELEGRAM_BOT_TOKEN = ''
    SCHEDULER_TELEGRAM_CHAT_ID = ''
}
$config = $defaults.Clone()

if (Test-Path -LiteralPath $envFile -PathType Leaf) {
    foreach ($line in (Get-Content -LiteralPath $envFile -Encoding UTF8)) {
        if ($line -match '^\s*(?:#|$)') { continue }
        if ($line -notmatch '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
            throw '.env 格式錯誤。請使用 KEY=VALUE，每行一筆。'
        }
        $key = $Matches[1]
        $value = $Matches[2]
        if ($value -match '^"(.*)"$' -or $value -match "^'(.*)'$") {
            $value = $Matches[1]
        }
        if ($defaults.ContainsKey($key)) { $config[$key] = $value }
    }
}

$adminDefault = [string]::IsNullOrWhiteSpace($config.SCHEDULER_ADMIN_SECRET) -or
    $config.SCHEDULER_ADMIN_SECRET -in @('local-dev-only', 'replace-with-random-admin-secret')
if ($adminDefault) {
    $config.SCHEDULER_ADMIN_SECRET = 'local-dev-only'
    Write-Warning '管理密鑰使用本機預設值。對外公開前請先在 .env 設定新的密鑰並重新啟動。'
}

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw '找不到 engine/.venv/Scripts/python.exe。請先依 docs/WEB_DEPLOYMENT.md 安裝後端。'
}
Push-Location -LiteralPath $engine
try {
    $helpText = & $python -m scheduler_engine.sidecar_main --help
    if ($LASTEXITCODE -ne 0) { throw '無法讀取後端啟動參數，請檢查虛擬環境與相依套件。' }
    $helpText = $helpText -join "`n"
    if ($helpText -notmatch '--web-mode\b' -or $helpText -notmatch '--static-dir\b') {
        throw '目前的後端缺少 --web-mode 或 --static-dir。請先切換到支援公開 Web 模式的版本。'
    }
} finally {
    Pop-Location
}

if ($RebuildFrontend -or -not (Test-Path -LiteralPath (Join-Path $desktop 'dist/index.html') -PathType Leaf)) {
    Push-Location -LiteralPath $desktop
    try {
        & npm.cmd ci
        if ($LASTEXITCODE -ne 0) { throw 'npm ci 失敗。' }
        & npm.cmd run build:renderer
        if ($LASTEXITCODE -ne 0) { throw '前端建置失敗。' }
    } finally {
        Pop-Location
    }
}

$config.SCHEDULER_WEB_MODE = '1'
$config.SCHEDULER_DB_PATH = './web_scheduler.db'
$config.SCHEDULER_STATIC_DIR = '../desktop/dist'
$original = @{}
Push-Location -LiteralPath $engine
try {
    foreach ($key in $config.Keys) {
        $original[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
        [Environment]::SetEnvironmentVariable($key, $config[$key], 'Process')
    }

    Write-Host '本機網址 http://127.0.0.1:8000'
    Write-Host '管理後台 http://127.0.0.1:8000/#admin'
    Write-Host '設定兩組密鑰並確認本機運作後，在另一個視窗執行以下 $0 臨時通道指令。'
    Write-Host 'cloudflared tunnel --url http://127.0.0.1:8000'

    & $python -m scheduler_engine.sidecar_main --host 127.0.0.1 --port 8000 --db ./web_scheduler.db --web-mode --static-dir ../desktop/dist
    if ($LASTEXITCODE -ne 0) { throw "後端已結束，結束代碼 $LASTEXITCODE。" }
} finally {
    foreach ($key in $original.Keys) {
        [Environment]::SetEnvironmentVariable($key, $original[$key], 'Process')
    }
    Pop-Location
}
