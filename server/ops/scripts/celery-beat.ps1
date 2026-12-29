# Розклад фонових задач «Шляху» (Celery beat) для Windows. Інструкція: docs/celery.md.
# Beat лише нагадує за розкладом («пора перевірити GPS»), а виконує задачі worker (celery-worker.ps1) —
# тож потрібні обидва вікна. Запускайте beat в ОДНОМУ екземплярі, інакше задачі дублюватимуться.
# Файл стану розкладу — server\logs\celerybeat-schedule. Зупинити — Ctrl+C у цьому вікні.

$server = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$python = Join-Path $server '.venv\Scripts\python.exe'
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Set-Location $server
& $python -m celery -A config beat --loglevel=INFO
exit $LASTEXITCODE
