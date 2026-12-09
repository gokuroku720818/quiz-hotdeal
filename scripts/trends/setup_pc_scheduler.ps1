# Windows 작업 스케줄러에 매시 정각(XX:00) 실시간 검색어 TOP 10 수집 작업 등록
$ErrorActionPreference = "Stop"

$TaskName = "QuizHotdealRealtimeTrends"
$ScriptPath = Resolve-Path (Join-Path $PSScriptRoot "run_pc_trends.ps1")

$Action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$ScriptPath`""

# 다음 정각부터 매 1시간마다 무기한 반복
$Now = Get-Date
$NextHour = (Get-Date -Year $Now.Year -Month $Now.Month -Day $Now.Day -Hour $Now.Hour -Minute 0 -Second 0).AddHours(1)
$Trigger = New-ScheduledTaskTrigger -Once -At $NextHour -RepetitionInterval (New-TimeSpan -Hours 1)

$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 5)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "매시 정각 한국 4축 실시간 인기검색어 TOP 10 수집 후 quiz-hotdeal 발행 (PC 기본)" `
    -Force | Out-Null

Write-Output "Registered scheduled task '$TaskName' starting at $($NextHour.ToString('yyyy-MM-dd HH:mm')) (every 1 hour)."
