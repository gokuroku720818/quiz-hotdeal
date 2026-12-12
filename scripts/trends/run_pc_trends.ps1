# [보조·비활성화 권장 2026-12-12] 실검 30분 주기는 GitHub Actions 본 슬롯(정각·30분)이
# PC와 무관하게 보장한다. 이 PC 수집은 없어도 되며, Windows 작업 스케줄러에서 해제해도 된다.
# 남아 있어도 Actions 본 슬롯이 항상 덮어쓰므로 슬롯 무효화는 없다.
# Windows PC 매시 정각 실시간 인기검색어 TOP 10 수집·발행 스크립트 (Self-Healing)
# 주의: PowerShell 5.1에서 $ErrorActionPreference="Stop"은 git의 stderr warning에도
# NativeCommandError로 즉사하므로 Continue로 두고 모든 외부 명령은 $LASTEXITCODE로 판정한다.
$ErrorActionPreference = "Continue"
$env:SUPPRESS_HANDLE_INHERITANCE_WARNING = "1"

$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..")
Set-Location $RepoRoot
$LogFile = Join-Path $PSScriptRoot "pc_run.log"

function Write-RunLog([string]$Message) {
    $Ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $Line = "[$Ts] $Message"
    Add-Content -Path $LogFile -Value $Line -Encoding UTF8
    # 로그 파일 비대화 방지 (최근 200줄만 유지)
    try {
        $All = Get-Content -Path $LogFile -ErrorAction SilentlyContinue
        if ($All.Count -gt 250) {
            $All | Select-Object -Last 200 | Set-Content -Path $LogFile -Encoding UTF8
        }
    } catch {}
    Write-Output $Line
}

# 1. 이전 실행에서 REBASE가 남아 있다면 즉시 복구
$RebaseMerge = Join-Path $RepoRoot ".git\rebase-merge"
$RebaseApply = Join-Path $RepoRoot ".git\rebase-apply"
if ((Test-Path $RebaseMerge) -or (Test-Path $RebaseApply)) {
    Write-RunLog "Detected leftover rebase; aborting."
    git rebase --abort 2>&1 | Out-Null
}

# 2. main 브랜치 확인
$CurrentBranch = (git rev-parse --abbrev-ref HEAD 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $CurrentBranch -ne "main") {
    Write-RunLog "ERROR: Expected branch 'main', got '$CurrentBranch'"
    exit 1
}

# 3. 이전 실행 실패로 trends 산출물·생성 HTML만 dirty·staged 상태라면 자동 정리
# (HTML 3종은 tools/build.py 생성물이라 버리고 재생성해도 안전하다)
$GenPaths = @("trends.json", "trends_history.json", "index.html",
              "mini-apps/toss-quiz-hotdeal/index.html",
              "mini-apps/toss-quiz-hotdeal-3/index.html")
git reset HEAD -- $GenPaths 2>&1 | Out-Null
git checkout -- $GenPaths 2>&1 | Out-Null

# 4. 원격 최신 상태 동기화 (trends 산출물 외 작업 중 파일이 없을 때)
$FetchOut = git -c http.sslBackend=openssl fetch origin main 2>&1 | Out-String
if ($LASTEXITCODE -ne 0) {
    Write-RunLog "ERROR: git fetch failed: $($FetchOut.Trim())"
    exit 1
}

$DirtyOther = (git status --porcelain --untracked-files=no 2>&1 | Out-String).Trim()
if ($DirtyOther) {
    Write-RunLog "ERROR: Unexpected dirty tracked files: $DirtyOther"
    exit 1
}

$PullOut = git -c http.sslBackend=openssl pull --rebase origin main 2>&1 | Out-String
if ($LASTEXITCODE -ne 0) {
    git rebase --abort 2>&1 | Out-Null
    Write-RunLog "ERROR: git pull --rebase failed: $($PullOut.Trim())"
    exit 1
}

# 5. 4축 풀 수집 + Gemini Flash 클러스터링 + TOP 10 생성
$PipeOut = python -m scripts.trends.pipeline --mode pc --output trends.json --history trends_history.json 2>&1 | Out-String
if ($LASTEXITCODE -ne 0) {
    Write-RunLog "ERROR: pipeline failed (code $LASTEXITCODE): $($PipeOut.Trim())"
    exit $LASTEXITCODE
}
Write-RunLog "Pipeline OK: $($PipeOut.Trim())"

# 5b. trends.json 단일 원본으로 웹+미니앱 2종 정적 HTML 재생성·검증 (SSOT)
# 실패하면 반쪽 상태로 푸시하지 않고 중단한다 (다음 정각·30분 Actions가 복구).
$BuildOut = python tools/build.py --sections trends 2>&1 | Out-String
if ($LASTEXITCODE -ne 0) {
    Write-RunLog "ERROR: build.py failed (code $LASTEXITCODE): $($BuildOut.Trim())"
    exit $LASTEXITCODE
}
$ValOut = python tools/validate.py --scope trends --check-idempotent 2>&1 | Out-String
if ($LASTEXITCODE -ne 0) {
    Write-RunLog "ERROR: validate.py failed (code $LASTEXITCODE): $($ValOut.Trim())"
    exit $LASTEXITCODE
}
Write-RunLog "Build+validate OK"

# 6. 변경 있을 때만 커밋·푸시 (trends + 생성 HTML 한 묶음)
git diff --quiet -- $GenPaths 2>&1 | Out-Null
if ($LASTEXITCODE -eq 0) {
    Write-RunLog "No trends changes to commit."
    exit 0
}

git -c core.safecrlf=false add $GenPaths 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-RunLog "ERROR: git add failed"
    exit 1
}

$Stamp = Get-Date -Format "yyyy-MM-dd HH:mm"
$CommitOut = git commit -m "chore(trends): update realtime top10 & sync HTML ($Stamp KST, pc)" 2>&1 | Out-String
if ($LASTEXITCODE -ne 0) {
    Write-RunLog "ERROR: git commit failed: $($CommitOut.Trim())"
    exit 1
}

$PushOut = git -c http.sslBackend=openssl push origin main 2>&1 | Out-String
if ($LASTEXITCODE -ne 0) {
    Write-RunLog "WARN: initial push conflicted; retrying on latest origin/main"
    $TmpTrends = Join-Path $env:TEMP "quiz_hotdeal_trends_backup.json"
    $TmpHist = Join-Path $env:TEMP "quiz_hotdeal_history_backup.json"
    Copy-Item -Path "trends.json" -Destination $TmpTrends -Force
    Copy-Item -Path "trends_history.json" -Destination $TmpHist -Force

    git -c http.sslBackend=openssl fetch origin main 2>&1 | Out-Null
    git reset --hard origin/main 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Write-RunLog "ERROR: git reset --hard origin/main failed"
        exit 1
    }

    Copy-Item -Path $TmpTrends -Destination "trends.json" -Force
    Copy-Item -Path $TmpHist -Destination "trends_history.json" -Force
    Remove-Item -Force -ErrorAction SilentlyContinue $TmpTrends, $TmpHist

    # 최신 origin/main 기준으로 HTML 재생성·검증 후 재커밋
    $BuildOut2 = python tools/build.py --sections trends 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {
        Write-RunLog "ERROR: retry build.py failed: $($BuildOut2.Trim())"
        exit 1
    }
    $ValOut2 = python tools/validate.py --scope trends --check-idempotent 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {
        Write-RunLog "ERROR: retry validate.py failed: $($ValOut2.Trim())"
        exit 1
    }

    git -c core.safecrlf=false add $GenPaths 2>&1 | Out-Null
    git commit -m "chore(trends): update realtime top10 & sync HTML ($Stamp KST, pc)" 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Write-RunLog "ERROR: retry commit failed"
        exit 1
    }

    $RetryPush = git -c http.sslBackend=openssl push origin main 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {
        Write-RunLog "ERROR: retry push failed: $($RetryPush.Trim())"
        exit 1
    }
}

Write-RunLog "SUCCESS: pushed realtime top10 ($Stamp KST)"
exit 0
