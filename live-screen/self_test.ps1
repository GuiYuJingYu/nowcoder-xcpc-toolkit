# ==============================================================================
# 教室机零依赖自检脚本：验证本地代理 + 牛客公开赛 (#145170) 真实爬取与时钟同步
# ==============================================================================
$ErrorActionPreference = 'Continue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$BaseDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$SrvScript = Join-Path $BaseDir 'server.ps1'
$TestPort = 18099
$BaseUrl = "http://localhost:$TestPort"

Write-Host ''
Write-Host '================================================================' -ForegroundColor Cyan
Write-Host '  Nowcoder XCPC 赛场大屏 · 教室机网络与牛客实时爬取一键自检' -ForegroundColor Yellow
Write-Host '================================================================' -ForegroundColor Cyan

$proc = Start-Process -FilePath 'powershell.exe' -ArgumentList @(
    '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$SrvScript`"", '-NoBrowser', '-Port', "$TestPort"
) -PassThru -WindowStyle Hidden

$allOk = $true
try {
    $wc = New-Object System.Net.WebClient
    $wc.Encoding = [System.Text.Encoding]::UTF8

    $ready = $false
    $html = ''
    for ($try = 1; $try -le 20; $try++) {
        Start-Sleep -Milliseconds 500
        try {
            $html = $wc.DownloadString("$BaseUrl/")
            $ready = $true
            break
        } catch {}
    }

    if ($ready -and $html -like '*LIVE SCOREBOARD*') {
        Write-Host "[PASS 1/3] 本地免安装大屏网页服务正常 ($BaseUrl/)" -ForegroundColor Green
    } else {
        Write-Host '[FAIL 1/3] 本地服务 10 秒内未就绪，请检查安全软件是否拦截 PowerShell' -ForegroundColor Red
        $allOk = $false
    }

    try {
        $rkJson = $wc.DownloadString("$BaseUrl/api/nowcoder?type=rank&id=145170&page=1") | ConvertFrom-Json
        $stJson = $wc.DownloadString("$BaseUrl/api/nowcoder?type=status&id=145170&page=1&pageSize=10") | ConvertFrom-Json
        $pCnt = if ($rkJson.data -and $rkJson.data.problemData) { $rkJson.data.problemData.Count } else { 0 }
        $tCnt = if ($rkJson.data -and $rkJson.data.rankData) { $rkJson.data.rankData.Count } else { 0 }
        $sCnt = if ($stJson.data -and $stJson.data.data) { $stJson.data.data.Count } else { 0 }
        if ($rkJson.code -eq 0 -and $tCnt -gt 0 -and $sCnt -gt 0) {
            Write-Host "[PASS 2/3] 牛客真实爬取测试通过 (公开赛 #145170): $pCnt 题 / 首页 $tCnt 队 / 最新 $sCnt 条提交" -ForegroundColor Green
        } else { throw "code=$($rkJson.code), teams=$tCnt, subs=$sCnt" }
    } catch {
        Write-Host "[FAIL 2/3] 牛客公开赛 #145170 实时爬取失败: $($_.Exception.Message)" -ForegroundColor Red
        $allOk = $false
    }

    try {
        $meta = $wc.DownloadString("$BaseUrl/api/nowcoder?type=meta&id=145170") | ConvertFrom-Json
        if ($meta.code -eq 0 -and $meta.startTime -gt 0) {
            $stDt = [DateTimeOffset]::FromUnixTimeMilliseconds([int64]$meta.startTime).ToLocalTime().ToString('yyyy-MM-dd HH:mm:ss')
            $edDt = [DateTimeOffset]::FromUnixTimeMilliseconds([int64]$meta.endTime).ToLocalTime().ToString('yyyy-MM-dd HH:mm:ss')
            Write-Host '[PASS 3/3] 牛客比赛元数据与服务器时钟同步成功!' -ForegroundColor Green
            Write-Host "           赛程校验: $stDt  -->  $edDt" -ForegroundColor Gray
        } else { throw '未能获取比赛时间元数据' }
    } catch {
        Write-Host "[FAIL 3/3] 比赛元数据连接失败: $($_.Exception.Message)" -ForegroundColor Red
        $allOk = $false
    }
} finally {
    if ($proc -and -not $proc.HasExited) {
        try { Stop-Process -Id $proc.Id -Force } catch {}
    }
}

Write-Host ''
if ($allOk) {
    Write-Host '>>> 全部自检通过！可直接双击 start_live_screen.bat 启动大屏。' -ForegroundColor Green
} else {
    Write-Host '>>> 存在异常项，请检查网络能否正常访问 ac.nowcoder.com！' -ForegroundColor Red
}
Write-Host ''
