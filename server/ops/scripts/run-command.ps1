# Запуск команди сервера «Шляху» для Планувальника завдань Windows: run-command.ps1 <команда> [параметри…]
# Приклад: run-command.ps1 queue_timers. Вивід дописує в server\logs\<команда>.log.
# Код виходу — як у команди (Планувальник покаже його в «Результаті останнього запуску»).
# Налаштування команда бере з .env — тут їх немає. Завдання створює register-tasks.ps1.

param([Parameter(Mandatory = $true, Position = 0)][string]$Command,
      [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest)

$server = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$python = Join-Path $server '.venv\Scripts\python.exe'
$logDir = Join-Path $server 'logs'
$log = Join-Path $logDir "$Command.log"

New-Item -ItemType Directory -Force $logDir | Out-Null
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Set-Location $server
"===== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') початок =====" | Out-File -Append -Encoding utf8 $log
& $python manage.py $Command @Rest 2>&1 | ForEach-Object { "$_" } | Out-File -Append -Encoding utf8 $log
$code = $LASTEXITCODE
"===== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') кінець, код $code =====" | Out-File -Append -Encoding utf8 $log
exit $code
