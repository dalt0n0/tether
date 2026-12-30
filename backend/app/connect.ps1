# Tether remote session. Served by Tether with a single-use token filled in.
# Lets the Tether instance below run PowerShell in THIS window's session only:
#   - commands and results are shown here and logged to %ProgramData%\Tether\sessions
#   - ends when this window closes, on Ctrl+C, or after the timeout picked in Tether (shown once connected)
& {
    $Server = '__SERVER__'
    $Token = '__TOKEN__'
    $ResumeDays = __RESUME_DAYS__
    $RequireElevation = $__REQUIRE_ELEVATION__
    $MaxOutput = 200000

    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'
    try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }

    function Write-Line($text, $color = 'Gray') { Write-Host $text -ForegroundColor $color }
    $onWindows = $PSVersionTable.PSEdition -ne 'Core' -or $IsWindows

    # ---- elevation -------------------------------------------------------------------
    $elevated = $false
    if ($onWindows) {
        $p = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
        $elevated = $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } else {
        $elevated = ((id -u) -eq 0)
    }
    if ($RequireElevation -and -not $elevated) {
        Write-Line 'Tether: run this from an elevated PowerShell window (Run as administrator).' Red
        return
    }

    # ---- local log -------------------------------------------------------------------
    # Any local user may create folders in ProgramData, so one could pre-create this one (to read the logs)
    # or turn it into a junction (to make this elevated window write somewhere else). Use it only when it and
    # its parent are real folders owned by Administrators, SYSTEM or you, then lock it to Administrators and
    # SYSTEM. Otherwise, or when not elevated, the log goes to your own temp folder.
    function Protect-LogDir($dir) {
        $me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        foreach ($d in @((Split-Path $dir -Parent), $dir)) {
            $item = Get-Item -LiteralPath $d -Force -ErrorAction Stop
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
            $owner = (Get-Acl -LiteralPath $d).GetOwner([Security.Principal.SecurityIdentifier]).Value
            if ($owner -notin @('S-1-5-32-544', 'S-1-5-18', $me)) { return $false }
        }
        $acl = New-Object Security.AccessControl.DirectorySecurity
        $acl.SetAccessRuleProtection($true, $false)
        foreach ($sid in 'S-1-5-32-544', 'S-1-5-18') {
            $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule(
                (New-Object Security.Principal.SecurityIdentifier $sid), 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
        }
        Set-Acl -LiteralPath $dir -AclObject $acl
        return $true
    }
    $logDir = if ($onWindows) { Join-Path $env:ProgramData 'Tether\sessions' } else { '/var/log/tether' }
    try {
        if ($onWindows -and -not $elevated) { throw 'not elevated' }
        New-Item -ItemType Directory -Force -Path $logDir | Out-Null
        if ($onWindows -and -not (Protect-LogDir $logDir)) { throw 'log folder is not safe to use' }
    } catch { $logDir = [IO.Path]::GetTempPath() }
    $logFile = Join-Path $logDir ("session-{0:yyyyMMdd-HHmmss}.log" -f (Get-Date))
    function Write-Log($text) { try { Add-Content -Path $logFile -Value ("[{0:s}] {1}" -f (Get-Date), $text) -Encoding UTF8 } catch { } }

    # ---- system info -----------------------------------------------------------------
    $info = [ordered]@{
        ComputerName = [Environment]::MachineName; User = (whoami); Elevated = $elevated
        PSVersion = $PSVersionTable.PSVersion.ToString(); PSEdition = $PSVersionTable.PSEdition
    }
    try {
        $os = Get-CimInstance Win32_OperatingSystem; $cs = Get-CimInstance Win32_ComputerSystem
        $info.OS = $os.Caption; $info.Version = $os.Version; $info.LastBoot = $os.LastBootUpTime.ToString('s')
        $info.Domain = $cs.Domain; $info.Model = $cs.Model
        $info.IPs = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
            Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } | ForEach-Object IPAddress) -join ', '
    } catch { $info.OS = [Environment]::OSVersion.VersionString }

    # ---- persistent runspace: state survives between commands --------------------------
    $rs = [runspacefactory]::CreateRunspace()
    $rs.Open()
    $wrap = @'
param($__hzCmd)
$global:__hzN = 0
$global:LASTEXITCODE = $null
try {
    . ([scriptblock]::Create($__hzCmd)) *>&1 | ForEach-Object {
        if ($_ -is [System.Management.Automation.ErrorRecord]) { $global:__hzN++ }; $_ } | Out-String -Width 220
} catch { $global:__hzN++; $_ | Out-String -Width 220 }
'@

    # ---- websocket ---------------------------------------------------------------------
    $ws = $null
    $limits = @{ idle = 30; resume = $null; since = Get-Date; warned = $false }
    $none = [Threading.CancellationToken]::None
    $wsUri = [Uri](($Server -replace '^http', 'ws') + '/ws/agent')
    $buf = $null
    $ms = New-Object IO.MemoryStream
    $script:recv = $null
    $queue = New-Object System.Collections.Queue

    function Send-Json($obj) {
        $bytes = [Text.Encoding]::UTF8.GetBytes(($obj | ConvertTo-Json -Compress -Depth 5))
        $seg = New-Object 'ArraySegment[byte]' -ArgumentList @(, $bytes)
        $ws.SendAsync($seg, [Net.WebSockets.WebSocketMessageType]::Text, $true, $none).Wait()
    }
    function Start-Receive {
        $seg = New-Object 'ArraySegment[byte]' -ArgumentList @(, $buf)
        $script:recv = $ws.ReceiveAsync($seg, $none)
    }
    function Read-Message {
        # Returns a parsed message if a complete one has arrived, else $null. Never blocks.
        if (-not $script:recv.IsCompleted) { return $null }
        # Reading .Result of a failed task gives $null here, not an error, so look first.
        if ($script:recv.IsFaulted -or $script:recv.IsCanceled) { throw 'the connection was lost' }
        $r = $script:recv.Result
        if ($r.MessageType -eq [Net.WebSockets.WebSocketMessageType]::Close) { throw 'The Tether server closed the session.' }
        $ms.Write($buf, 0, $r.Count)
        Start-Receive
        if (-not $r.EndOfMessage) { return $null }
        $text = [Text.Encoding]::UTF8.GetString($ms.ToArray()); $ms.SetLength(0)
        return ($text | ConvertFrom-Json)
    }

    function Invoke-Remote($msg) {
        $by = if ($msg.by) { $msg.by } else { 'Tether' }
        Write-Host ("[{0:HH:mm:ss}] {1} > " -f (Get-Date), $by) -ForegroundColor Cyan -NoNewline
        Write-Host $msg.command -ForegroundColor White
        Write-Log "$by > $($msg.command)"
        $ps = [powershell]::Create(); $ps.Runspace = $rs
        [void]$ps.AddScript($wrap, $false).AddArgument([string]$msg.command)
        $sw = [Diagnostics.Stopwatch]::StartNew()
        $h = $ps.BeginInvoke()
        $cancelled = $false; $timedOut = $false
        $timeout = if ($msg.timeout) { [int]$msg.timeout } else { 300 }
        while (-not $h.IsCompleted) {
            try { $m = Read-Message } catch {
                try { $ps.Stop() } catch { }
                $ps.Dispose(); Write-Log 'stopped: the connection was lost while it ran'
                throw
            }
            if ($m) {
                if ($m.type -eq 'cancel' -and $m.id -eq $msg.id) { $cancelled = $true }
                elseif ($m.type -eq 'limits') { Set-Limits $m }  # it may carry a new resume key
                else { $queue.Enqueue($m) }
            }
            if (-not $cancelled -and $sw.Elapsed.TotalSeconds -gt $timeout) { $timedOut = $true }
            if ($cancelled -or $timedOut) { try { $ps.Stop() } catch { }; break }
            Start-Sleep -Milliseconds 50
        }
        $out = ''
        try { $out = (@($ps.EndInvoke($h)) -join '') } catch { if (-not ($cancelled -or $timedOut)) { $out = $_.Exception.Message } }
        $n = 0; $exit = $null
        try { $n = [int]$rs.SessionStateProxy.GetVariable('__hzN'); $exit = $rs.SessionStateProxy.GetVariable('LASTEXITCODE') } catch { }
        foreach ($e in $ps.Streams.Error) { $out += "`n" + ($e | Out-String); $n++ }
        $ps.Dispose()
        if ($out.Length -gt $MaxOutput) { $out = $out.Substring(0, $MaxOutput / 2) + "`n...[truncated]...`n" + $out.Substring($out.Length - $MaxOutput / 2) }
        $lines = @($out.TrimEnd() -split "`r?`n")
        $shown = $lines | Select-Object -First 12
        foreach ($l in $shown) { Write-Host "    $l" -ForegroundColor DarkGray }
        if ($lines.Count -gt 12) { Write-Host ("    ... {0} more lines" -f ($lines.Count - 12)) -ForegroundColor DarkGray }
        $status = if ($timedOut) { 'timed out' } elseif ($cancelled) { 'cancelled' } elseif ($n -gt 0) { "$n error(s)" } else { 'ok' }
        Write-Host ("    [{0}, {1:N1}s]" -f $status, $sw.Elapsed.TotalSeconds) -ForegroundColor DarkGray
        Write-Log ("result: {0}`n{1}" -f $status, ($out.Substring(0, [Math]::Min($out.Length, 4000))))
        Send-Json @{ type = 'result'; id = $msg.id; output = $out; error_count = $n; exit_code = $exit
                     duration_ms = [int]$sw.Elapsed.TotalMilliseconds; timed_out = $timedOut; cancelled = $cancelled }
    }

    function Set-Limits($m) {
        $limits.idle = [int]$m.idle_timeout_minutes; $limits.resume = $m.resume
        $limits.since = Get-Date; $limits.warned = $false
        if ($limits.resume) {
            Write-Line '  This session stays open until you end it here (close this window or press Ctrl+C) or it is ended in Tether.' Yellow
            Write-Line '  If the connection drops, it reconnects by itself. Selecting text in this window pauses it.' Yellow
        } else {
            Write-Line "  The session ends after $($limits.idle) min idle, when you close this window, or with Ctrl+C." Yellow
        }
        Write-Log ('timeout: ' + $(if ($limits.resume) { 'none, stays open until ended' } else { "$($limits.idle) min idle" }))
    }
    function Wait-Task($task, $seconds, $what) {
        # Short waits, so Ctrl+C works meanwhile.
        $until = (Get-Date).AddSeconds($seconds)
        while (-not $task.IsCompleted) {
            if ((Get-Date) -gt $until) { throw $what }
            Start-Sleep -Milliseconds 100
        }
        $task.Wait()
    }

    # A session with a resume key (it lives in this window's memory only) reconnects after a lost connection.
    $endReason = 'window closed or Ctrl+C'
    $lostAt = $null; $pause = 2
    try {
        while ($true) {
            $final = $false; $welcome = $null
            try {
                if (-not $lostAt) { Write-Line "Connecting to $Server ..." DarkGray }
                $ws = New-Object System.Net.WebSockets.ClientWebSocket
                $ws.Options.KeepAliveInterval = [TimeSpan]::FromSeconds(20)
                $buf = New-Object byte[] 65536
                $ms.SetLength(0); $queue.Clear()
                Wait-Task ($ws.ConnectAsync($wsUri, $none)) 30 'No answer from the Tether server.'
                Start-Receive
                if ($limits.resume) { Send-Json @{ type = 'hello'; resume = $limits.resume; info = $info } }
                else { Send-Json @{ type = 'hello'; token = $Token; info = $info } }

                $deadline = (Get-Date).AddSeconds(20)
                while (-not $welcome -and (Get-Date) -lt $deadline) {
                    $m = Read-Message
                    if ($m -and $m.type -eq 'welcome') { $welcome = $m }
                    elseif ($m -and $m.type -eq 'bye') { $final = -not $m.again; throw "Rejected: $($m.reason)" }
                    else { Start-Sleep -Milliseconds 100 }
                }
                if (-not $welcome) { throw 'No answer from the Tether server.' }

                if ($lostAt) {
                    Write-Line ("  [{0:HH:mm:ss}] Connected again." -f (Get-Date)) Green
                    Write-Log 'connected again'
                    $lostAt = $null; $pause = 2; $endReason = 'window closed or Ctrl+C'
                } else {
                    try { $Host.UI.RawUI.WindowTitle = "Tether session - $Server (Ctrl+C to end)" } catch { }
                    Write-Line ''
                    Write-Line "  Connected to Tether as '$($welcome.name)'." Green
                    Write-Line "  Commands sent from $Server run in this window with your rights." Yellow
                    Write-Log "connected to $Server as $($welcome.name)"
                    Set-Limits $welcome
                    Write-Line "  Log: $logFile" DarkGray
                    Write-Line ''
                }

                while ($ws.State -eq [Net.WebSockets.WebSocketState]::Open) {
                    $m = if ($queue.Count) { $queue.Dequeue() } else { Read-Message }
                    if ($m) {
                        switch ($m.type) {
                            'exec' { Invoke-Remote $m; $limits.since = Get-Date; $limits.warned = $false }
                            'limits' { Set-Limits $m }
                        }
                        if ($m.type -eq 'bye') { $final = -not ($m.again -and $limits.resume); throw "closed by server: $($m.reason)" }
                        continue
                    }
                    if ($limits.idle) {
                        $idle = ((Get-Date) - $limits.since).TotalMinutes
                        if (-not $limits.warned -and $limits.idle -gt 5 -and $idle -ge ($limits.idle - 5)) {
                            Write-Line ("  No commands for {0:N0} min. The session closes in 5 min if nothing runs." -f $idle) Yellow
                            $limits.warned = $true
                        }
                        if ($idle -ge $limits.idle) {
                            try { Send-Json @{ type = 'bye'; reason = 'idle timeout' } } catch { }
                            $final = $true; throw "idle for $($limits.idle) minutes"
                        }
                    }
                    Start-Sleep -Milliseconds 150
                }
                throw 'the connection was lost'
            } catch {
                $endReason = $_.Exception.GetBaseException().Message
            }
            if ($final -or -not $limits.resume) { Write-Line "  $endReason" $(if ($welcome) { 'Yellow' } else { 'Red' }); break }

            if (-not $lostAt) {
                $lostAt = Get-Date
                Write-Line ("  [{0:HH:mm:ss}] Connection lost. Reconnecting; nothing to do here." -f $lostAt) Yellow
                Write-Log "connection lost: $endReason"
            } elseif (((Get-Date) - $lostAt).TotalDays -ge $ResumeDays) {
                $endReason = "no connection for $ResumeDays days"; break
            }
            try { $ws.Dispose() } catch { }
            Start-Sleep -Milliseconds ($pause * 1000 + (Get-Random -Maximum 1000))
            $pause = [Math]::Min($pause * 2, 60)
        }
    } finally {
        try { if ($ws.State -eq [Net.WebSockets.WebSocketState]::Open) {
                $ws.CloseAsync([Net.WebSockets.WebSocketCloseStatus]::NormalClosure, 'bye', $none).Wait(2000) | Out-Null } } catch { }
        if ($ws) { $ws.Dispose() }
        $limits.resume = $null
        $rs.Close(); $rs.Dispose()
        Write-Log "session ended: $endReason"
        try { $Host.UI.RawUI.WindowTitle = 'Windows PowerShell' } catch { }
        Write-Line "Tether session ended ($endReason). Nothing stays running on this computer." Green
    }
}
