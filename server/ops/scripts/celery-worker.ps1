# Виконавець фонових задач «Шляху» (Celery worker) для Windows. Інструкція: docs/celery.md.
# Потрібні: запущений Redis (на Windows — Memurai) і CELERY_BROKER_URL у кореневому .env.
# На Windows Celery працює лише в режимі --pool=solo (одна задача за раз) — для ноутбука цього досить.
# Зупинити — Ctrl+C у цьому вікні.

$server = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$python = Join-Path $server '.venv\Scripts\python.exe'
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Set-Location $server
& $python -m celery -A config worker --pool=solo --loglevel=INFO
exit $LASTEXITCODE
