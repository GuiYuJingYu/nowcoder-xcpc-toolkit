param(
    [switch]$NoBrowser,
    [int]$Port = 0
)
# ==============================================================================
# Nowcoder XCPC Regional Broadcast Live Scoreboard Server (Zero-Install)
# Pure Windows Built-in PowerShell 5.1 — NO Python, NO Node, NO Third-Party Apps
# ==============================================================================
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls11 -bor [Net.SecurityProtocolType]::Tls
[Net.ServicePointManager]::DefaultConnectionLimit = 32

$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RootPrefix = $RootDir.TrimEnd('\') + '\'
$ConfigPath = Join-Path $RootDir 'config.json'
$RosterPath = Join-Path $RootDir 'roster.json'
$LogosDir = Join-Path $RootDir 'logos'
$StaticCache = @{}

function Clean-Cookie([string]$raw) {
    if ([string]::IsNullOrWhiteSpace($raw)) { return '' }
    $s = $raw.Trim()
    if ($s -match '(?i)(?:^|\n)\s*cookie\s*[:：\t\r\n]+\s*([^\r\n]+)') {
        $s = $Matches[1].Trim()
    }
    $s = ($s -replace '[\r\n\t]+', ' ').Trim()
    $sb = New-Object System.Text.StringBuilder
    foreach ($ch in $s.ToCharArray()) {
        $code = [int]$ch
        if ($code -ge 32 -and $code -le 126) {
            [void]$sb.Append($ch)
        }
    }
    return $sb.ToString().Trim()
}

function Read-LocalConfig {
    if (Test-Path $ConfigPath) {
        try {
            $txt = [System.IO.File]::ReadAllText($ConfigPath, [System.Text.Encoding]::UTF8)
            $obj = ($txt | ConvertFrom-Json)
            if ($obj -and $obj.PSObject.Properties['cookie']) {
                $obj.cookie = Clean-Cookie ([string]$obj.cookie)
            }
            return $obj
        } catch {}
    }
    return [PSCustomObject]@{
        contestId       = '145170'
        contestTitle    = '2026年大学生程序设计竞赛'
        contestSubtitle = 'ICPC / CCPC Style Regional Broadcast'
        venueFooter     = '现场赛实时榜单与滚动提交大屏'
        inviteCode      = ''
        contestUrl      = 'https://ac.nowcoder.com/acm/contest/145170'
        schoolExact     = ''
        schoolTag       = '本校'
        userPrefix      = ''
        cookie          = ''
        pollSeconds     = 8
    }
}

function Proxy-Nowcoder([string]$url, [string]$cookie, [string]$referer) {
    $req = [System.Net.HttpWebRequest]::Create($url)
    $req.Method = 'GET'
    $req.UserAgent = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
    $req.Accept = 'application/json, text/plain, */*'
    $req.Referer = $referer
    $req.Timeout = 10000
    $req.ReadWriteTimeout = 10000
    $req.AutomaticDecompression = [System.Net.DecompressionMethods]::GZip -bor [System.Net.DecompressionMethods]::Deflate
    $ck = Clean-Cookie $cookie
    if ($ck) {
        $req.Headers.Add('Cookie', $ck)
    }
    $resp = $null
    try {
        $resp = $req.GetResponse()
        $dateHdr = $resp.Headers['Date']
        $sr = New-Object System.IO.StreamReader($resp.GetResponseStream(), [System.Text.Encoding]::UTF8)
        $body = $sr.ReadToEnd()
        return [PSCustomObject]@{ Body = $body; DateHeader = $dateHdr }
    } catch [System.Net.WebException] {
        if ($_.Exception.Response) {
            try { $_.Exception.Response.Close() } catch {}
        }
        throw
    } finally {
        if ($resp) { try { $resp.Close() } catch {} }
    }
}

function Send-Response($ctx, [int]$status, [string]$contentType, [byte[]]$bytes, [string]$cacheControl = 'no-cache') {
    $res = $ctx.Response
    $res.StatusCode = $status
    $res.ContentType = $contentType
    # No wildcard CORS header: keeps /api/config strictly same-origin so external sites cannot read local settings/Cookie
    $res.Headers.Add('X-Content-Type-Options', 'nosniff')
    $res.Headers.Add('Cache-Control', $cacheControl)
    $res.ContentLength64 = $bytes.Length
    $res.OutputStream.Write($bytes, 0, $bytes.Length)
    $res.OutputStream.Close()
}

function Send-Text($ctx, [int]$status, [string]$contentType, [string]$text, [string]$cacheControl = 'no-cache') {
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($text)
    Send-Response $ctx $status $contentType $bytes $cacheControl
}

function Send-JsonErr($ctx, [string]$msg) {
    $json = ([PSCustomObject]@{ code = -1; msg = $msg } | ConvertTo-Json -Compress)
    Send-Text $ctx 200 'application/json; charset=utf-8' $json
}

# Bind requested port or first available port 18080..18089
$listener = $null
$boundPort = 18080
$portsToTry = if ($Port -gt 0) { @($Port) } else { 18080..18089 }
foreach ($p in $portsToTry) {
    $l = $null
    try {
        $l = New-Object System.Net.HttpListener
        $l.Prefixes.Add("http://localhost:$p/")
        $l.Start()
        $listener = $l
        $boundPort = $p
        break
    } catch {
        if ($l) { try { $l.Close() } catch {} }
    }
}
if (-not $listener) {
    Write-Host '[错误] 无法启动本地端口，请检查端口占用或防火墙。' -ForegroundColor Red
    if (-not $NoBrowser) { Read-Host '按回车退出' }
    exit 1
}

$urlOpen = "http://localhost:$boundPort/"
Write-Host '================================================================' -ForegroundColor Cyan
Write-Host '  Nowcoder XCPC 赛场实时大屏服务已启动（免安装版）' -ForegroundColor Yellow
Write-Host "  本地访问地址: $urlOpen" -ForegroundColor Green
Write-Host '  提示：按 S 打开设置配置比赛 ID / 学校 / 邀请码；请勿关闭此窗口！' -ForegroundColor Gray
Write-Host '================================================================' -ForegroundColor Cyan

# Auto-launch Edge / Chrome in TRUE BORDERLESS FULLSCREEN APP MODE (zero address bar, zero tabs!)
if (-not $NoBrowser) {
    $profileDir = Join-Path $env:TEMP ("nc_xcpc_live_board_" + $boundPort)
    $browserExe = $null
    $candidates = @(
        "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
        "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
    )
    foreach ($c in $candidates) {
        if ($c -and (Test-Path $c)) { $browserExe = $c; break }
    }
    try {
        if ($browserExe) {
            Start-Process -FilePath $browserExe -ArgumentList @(
                "--user-data-dir=`"$profileDir`"",
                "--app=$urlOpen",
                "--start-fullscreen",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-infobars"
            )
            Write-Host '  已启动无边框纯净全屏窗口（按 Alt+F4 退出大屏）' -ForegroundColor Green
        } else {
            Start-Process $urlOpen
        }
    } catch {
        try { Start-Process $urlOpen } catch {}
    }
}

try {
    while ($listener.IsListening) {
        $ctx = $listener.GetContext()
        try {
            $req = $ctx.Request
            $path = [System.Uri]::UnescapeDataString($req.Url.AbsolutePath)

            if ($path -eq '/api/config') {
                if ($req.HttpMethod -eq 'POST') {
                    $sr = New-Object System.IO.StreamReader($req.InputStream, [System.Text.Encoding]::UTF8)
                    $body = $sr.ReadToEnd()
                    try {
                        $parsed = $body | ConvertFrom-Json
                        if ($parsed -and $parsed.PSObject.Properties['cookie']) {
                            $parsed.cookie = Clean-Cookie ([string]$parsed.cookie)
                        }
                        $cleanBody = $parsed | ConvertTo-Json -Depth 6
                        [System.IO.File]::WriteAllText($ConfigPath, $cleanBody, [System.Text.Encoding]::UTF8)
                        Send-Text $ctx 200 'application/json; charset=utf-8' '{"ok":true}'
                    } catch {
                        Send-Text $ctx 400 'application/json; charset=utf-8' '{"ok":false,"msg":"invalid json"}'
                    }
                } else {
                    $cfg = Read-LocalConfig
                    $json = ($cfg | ConvertTo-Json -Depth 6)
                    Send-Text $ctx 200 'application/json; charset=utf-8' $json
                }
                continue
            }

            if ($path -eq '/api/assets') {
                $brandList = @()
                $qrFile = ''
                $crestFile = ''
                if (Test-Path $LogosDir) {
                    Get-ChildItem -Path $LogosDir -File | Sort-Object Name | ForEach-Object {
                        $extL = $_.Extension.ToLowerInvariant()
                        if ($extL -in @('.png', '.jpg', '.jpeg', '.svg', '.webp')) {
                            $nL = $_.Name.ToLowerInvariant()
                            $urlSafe = 'logos/' + [System.Uri]::EscapeDataString($_.Name)
                            if ($nL -like 'qr.*' -or $nL -like 'qr_*') {
                                $qrFile = $urlSafe
                            } elseif ($nL -eq 'wave_mask.png' -or $nL -eq 'bg_wave.png') {
                                # decorative mask, not a brand emblem
                            } else {
                                $brandList += $urlSafe
                                if (-not $crestFile -and ($nL -like '*school*' -or $nL -like '*crest*' -or $nL -like '*emblem*')) {
                                    $crestFile = $urlSafe
                                }
                            }
                        }
                    }
                }
                if (-not $crestFile -and $brandList.Count -gt 0) { $crestFile = $brandList[0] }
                $rosterTeams = @()
                if (Test-Path $RosterPath) {
                    try {
                        $rObj = ([System.IO.File]::ReadAllText($RosterPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json)
                        if ($rObj -and $rObj.teams) { $rosterTeams = @($rObj.teams) }
                    } catch {}
                }
                $assetObj = [PSCustomObject]@{
                    logos  = @($brandList)
                    qr     = $qrFile
                    crest  = $crestFile
                    roster = @($rosterTeams)
                }
                Send-Text $ctx 200 'application/json; charset=utf-8' ($assetObj | ConvertTo-Json -Depth 6 -Compress)
                continue
            }

            if ($path -eq '/api/nowcoder') {
                $qs = $req.QueryString
                $type = $qs['type']
                $cid = $qs['id']
                if (-not $cid -or $cid -notmatch '^\d+$') { Send-JsonErr $ctx 'invalid contest id'; continue }
                $page = $qs['page']; if (-not $page -or $page -notmatch '^\d+$') { $page = '1' }
                $search = $qs['search']
                $cfg = Read-LocalConfig
                $cookie = $req.Headers['X-NC-Cookie']
                if ([string]::IsNullOrWhiteSpace($cookie) -and $cfg.cookie) {
                    $cookie = [string]$cfg.cookie
                }
                $referer = "https://ac.nowcoder.com/acm/contest/$cid"

                try {
                    if ($type -eq 'rank') {
                        $u = "https://ac.nowcoder.com/acm-heavy/acm/contest/real-time-rank-data?id=$cid&page=$page&limit=0&rankScope=ALL&onlyContestRank=true"
                        if ($search) { $u += '&searchUserName=' + [System.Uri]::EscapeDataString($search) }
                        $resObj = Proxy-Nowcoder $u $cookie $referer
                        Send-Text $ctx 200 'application/json; charset=utf-8' $resObj.Body
                    } elseif ($type -eq 'status') {
                        $psize = $qs['pageSize']; if (-not $psize -or $psize -notmatch '^\d+$') { $psize = '50' }
                        $u = "https://ac.nowcoder.com/acm-heavy/acm/contest/status-list?id=$cid&page=$page&pageSize=$psize"
                        if ($search) { $u += '&searchUserName=' + [System.Uri]::EscapeDataString($search) }
                        $resObj = Proxy-Nowcoder $u $cookie $referer
                        Send-Text $ctx 200 'application/json; charset=utf-8' $resObj.Body
                    } elseif ($type -eq 'problems') {
                        $u = "https://ac.nowcoder.com/acm/contest/problem-list?id=$cid"
                        $resObj = Proxy-Nowcoder $u $cookie $referer
                        Send-Text $ctx 200 'application/json; charset=utf-8' $resObj.Body
                    } elseif ($type -eq 'participants') {
                        $srchEnc = if ($search) { [System.Uri]::EscapeDataString($search) } else { '' }
                        $u = "https://ac.nowcoder.com/acm/contest/admin/participants/list?contestId=$cid&scope=ALL&search=$srchEnc&page=$page&pageSize=50&refresh=false"
                        $resObj = Proxy-Nowcoder $u $cookie $referer
                        Send-Text $ctx 200 'application/json; charset=utf-8' $resObj.Body
                    } elseif ($type -eq 'meta') {
                        $resObj = Proxy-Nowcoder $referer $cookie 'https://ac.nowcoder.com/acm/contest/vip-index'
                        $html = $resObj.Body
                        $st = 0; $et = 0; $title = ''; $freezeMin = -1
                        if ($html -match '"startTime"\s*:\s*(\d+)') { $st = [int64]$Matches[1] }
                        if ($html -match '"endTime"\s*:\s*(\d+)') { $et = [int64]$Matches[1] }
                        if ($html -match '"rankFrozenMinute"\s*:\s*(\d+)') { $freezeMin = [int]$Matches[1] }
                        if ($html -match '<title>([^<]+)</title>') { $title = $Matches[1].Trim() }
                        $ncNow = [int64]([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds())
                        if ($resObj.DateHeader) {
                            try {
                                $dto = [DateTimeOffset]::Parse($resObj.DateHeader, [System.Globalization.CultureInfo]::InvariantCulture)
                                $ncNow = [int64]$dto.ToUnixTimeMilliseconds()
                            } catch {}
                        }
                        $metaObj = [PSCustomObject]@{ code = 0; startTime = $st; endTime = $et; freezeMinute = $freezeMin; title = $title; serverNow = $ncNow }
                        Send-Text $ctx 200 'application/json; charset=utf-8' ($metaObj | ConvertTo-Json -Compress)
                    } else {
                        Send-JsonErr $ctx 'unknown type'
                    }
                } catch {
                    Send-JsonErr $ctx $_.Exception.Message
                }
                continue
            }

            # Static file serving (strict root-prefix check + block sensitive local scripts/config files!)
            $rel = if ($path -eq '/' -or $path -eq '') { 'index.html' } else { $path.TrimStart('/') -replace '/', '\' }
            $full = [System.IO.Path]::GetFullPath((Join-Path $RootDir $rel))
            $leaf = [System.IO.Path]::GetFileName($full).ToLowerInvariant()
            $ext = [System.IO.Path]::GetExtension($full).ToLowerInvariant()
            $blocked = ($leaf -in @('config.json', 'roster.json')) -or ($ext -in @('.ps1', '.bat', '.cmd', '.md', '.json'))
            if ($blocked -or -not $full.StartsWith($RootPrefix, [System.StringComparison]::OrdinalIgnoreCase) -or -not (Test-Path $full -PathType Leaf)) {
                Send-Text $ctx 404 'text/plain; charset=utf-8' 'Not Found'
                continue
            }
            $mime = switch ($ext) {
                '.html' { 'text/html; charset=utf-8' }
                '.css'  { 'text/css; charset=utf-8' }
                '.js'   { 'application/javascript; charset=utf-8' }
                '.png'  { 'image/png' }
                '.jpg'  { 'image/jpeg' }
                '.jpeg' { 'image/jpeg' }
                '.webp' { 'image/webp' }
                '.svg'  { 'image/svg+xml' }
                '.json' { 'application/json; charset=utf-8' }
                default { 'application/octet-stream' }
            }
            $isAsset = $ext -in @('.png', '.jpg', '.jpeg', '.webp', '.svg', '.css', '.js')
            if ($isAsset) {
                if (-not $StaticCache.ContainsKey($full)) {
                    $StaticCache[$full] = [System.IO.File]::ReadAllBytes($full)
                }
                Send-Response $ctx 200 $mime $StaticCache[$full] 'public, max-age=3600'
            } else {
                $bytes = [System.IO.File]::ReadAllBytes($full)
                Send-Response $ctx 200 $mime $bytes 'no-cache'
            }
        } catch {
            try { Send-Text $ctx 500 'text/plain; charset=utf-8' $_.Exception.Message } catch {}
        }
    }
} finally {
    if ($listener) { $listener.Stop(); $listener.Close() }
}
