# Створює (або оновлює) щоденні завдання «Шляху» в Планувальнику завдань Windows, папка \Shliakh\.
# Запуск: powershell -ExecutionPolicy Bypass -File server\ops\scripts\register-tasks.ps1
# Права адміністратора не потрібні: завдання працюють від поточного користувача, коли він увійшов у Windows.
# Пропущений запуск (ноутбук був вимкнений) виконується, щойно комп'ютер увімкнуть (StartWhenAvailable).
# Вимкнути: Планувальник завдань → Бібліотека → Shliakh → завдання → «Вимкнути».

$scripts = $PSScriptRoot
$ps = (Get-Command powershell.exe).Source
$folder = '\Shliakh\'
$user = "$env:USERDOMAIN\$env:USERNAME"

function Register-ShliakhTask([string]$Name, [string]$Description, [string]$ScriptArgs, $Trigger, [int]$LimitMinutes) {
    $action = New-ScheduledTaskAction -Execute $ps `
        -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass $ScriptArgs" `
        -WorkingDirectory (Resolve-Path (Join-Path $scripts '..\..'))
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes $LimitMinutes)
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskPath $folder -TaskName $Name -Description $Description -Action $action `
        -Trigger $Trigger -Settings $settings -Principal $principal -Force | Out-Null
    "створено: $folder$Name"
}

$run = "-File `"$(Join-Path $scripts 'run-command.ps1')`""

Register-ShliakhTask 'backup' 'Шлях: щоденна резервна копія бази й файлів (docs/backup.md)' `
    "-File `"$(Join-Path $scripts 'backup-daily.ps1')`"" (New-ScheduledTaskTrigger -Daily -At 13:00) 60

Register-ShliakhTask 'close_platform_month' 'Шлях: акти послуг платформи за минулий місяць і прийняття мовчанням' `
    "$run close_platform_month" (New-ScheduledTaskTrigger -Daily -At 09:00) 30

Register-ShliakhTask 'check_fleet_docs' 'Шлях: строки документів автопарку' `
    "$run check_fleet_docs" (New-ScheduledTaskTrigger -Daily -At 08:00) 30

Register-ShliakhTask 'market_digest' 'Шлях: зведення збережених пошуків перевізникам' `
    "$run market_digest" (New-ScheduledTaskTrigger -Daily -At 07:30) 30

$every5 = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 5)
Register-ShliakhTask 'queue_timers' 'Шлях: таймери черги на точках (кожні 5 хв)' `
    "$run queue_timers" $every5 4
