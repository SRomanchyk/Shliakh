# Щоденна резервна копія «Шляху» для Планувальника завдань Windows (docs/backup.md, розділ 4).
# Запускає manage.py backup з venv сервера; вивід дописує в server\logs\backup-daily.log.
# Код виходу — як у команди: 0 — усе гаразд, інше — помилка (Планувальник покаже її в «Результаті останнього запуску»).
# Налаштування (BACKUP_DIR, BACKUP_CLOUD_DIR, BACKUP_ENCRYPTION_KEY …) команда бере з .env — тут їх немає.

$server = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$python = Join-Path $server '.venv\Scripts\python.exe'
$logDir = Join-Path $server 'logs'
$log = Join-Path $logDir 'backup-daily.log'

New-Item -ItemType Directory -Force $logDir | Out-Null
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Set-Location $server
"===== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') початок =====" | Out-File -Append -Encoding utf8 $log
& $python manage.py backup 2>&1 | ForEach-Object { "$_" } | Out-File -Append -Encoding utf8 $log
$code = $LASTEXITCODE
"===== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') кінець, код $code =====" | Out-File -Append -Encoding utf8 $log
exit $code
