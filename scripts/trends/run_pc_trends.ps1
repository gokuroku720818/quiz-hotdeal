# Windows PC 매시 정각 실시간 인기검색어 TOP 10 수집·발행 스크립트
$ErrorActionPreference = "Stop"

$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..")
Set-Location $RepoRoot

# 이전 실행에서 REBASE가 남아 있다면 즉시 복구
$RebaseMerge = Join-Path $RepoRoot ".git\rebase-merge"
$RebaseApply = Join-Path $RepoRoot ".git\rebase-apply"
if ((Test-Path $RebaseMerge) -or (Test-Path $RebaseApply)) {
    git rebase --abort 2>$null
}

# main 브랜치에서만 자동 푸시
$CurrentBranch = (git rev-parse --abbrev-ref HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or $CurrentBranch -ne "main") {
    Write-Error "Expected branch 'main', got '$CurrentBranch'"
    exit 1
}

# 최신 원격 상태 동기화 (충돌 시 즉시 abort하여 저장소 고착 방지)
git -c http.sslBackend=openssl pull --rebase origin main
if ($LASTEXITCODE -ne 0) {
    git rebase --abort 2>$null
    Write-Error "git pull --rebase failed"
    exit 1
}

# 4축 풀 수집 + Gemini Flash 클러스터링 + TOP 10 생성
python -m scripts.trends.pipeline --mode pc --output trends.json --history trends_history.json
if ($LASTEXITCODE -ne 0) {
    Write-Error "trends pipeline failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}

# 변경 있을 때만 커밋·푸시
git diff --quiet -- trends.json trends_history.json
if ($LASTEXITCODE -eq 0) {
    Write-Output "No trends changes to commit."
    exit 0
}

git add trends.json trends_history.json
if ($LASTEXITCODE -ne 0) { exit 1 }

$Stamp = Get-Date -Format "yyyy-MM-dd HH:mm"
git commit -m "chore(trends): update realtime top10 ($Stamp KST, pc)"
if ($LASTEXITCODE -ne 0) { exit 1 }

git -c http.sslBackend=openssl push origin main
if ($LASTEXITCODE -ne 0) {
    # Actions와 동시 경합 시: 로컬 커밋을 되돌리고 원격 최신 위에 방금 만든 파일을 안전하게 재적용
    $TmpTrends = Join-Path $env:TEMP "quiz_hotdeal_trends_backup.json"
    $TmpHist = Join-Path $env:TEMP "quiz_hotdeal_history_backup.json"
    Copy-Item -Path "trends.json" -Destination $TmpTrends -Force
    Copy-Item -Path "trends_history.json" -Destination $TmpHist -Force

    git reset --hard origin/main
    git -c http.sslBackend=openssl pull --ff-only origin main
    if ($LASTEXITCODE -ne 0) { exit 1 }

    Copy-Item -Path $TmpTrends -Destination "trends.json" -Force
    Copy-Item -Path $TmpHist -Destination "trends_history.json" -Force
    Remove-Item -Force -ErrorAction SilentlyContinue $TmpTrends, $TmpHist

    git add trends.json trends_history.json
    git commit -m "chore(trends): update realtime top10 ($Stamp KST, pc)"
    if ($LASTEXITCODE -ne 0) { exit 1 }

    git -c http.sslBackend=openssl push origin main
    if ($LASTEXITCODE -ne 0) { exit 1 }
}
