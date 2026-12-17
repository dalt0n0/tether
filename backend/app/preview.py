"""Preview a PowerShell change before approving it, using PowerShell's own WhatIf.

The command is first parsed on the server (never run) and only previewed if every part of it is safe to run
with $WhatIfPreference on: cmdlets and advanced functions that declare -WhatIf (so they only report what they
would do), cmdlets with read-only verbs (Get-, Test-, Select-...), a short list of harmless string and date
methods, and nothing that writes a file, changes the WhatIf preference, calls an application or script, or
builds a command name at run time. Anything else gets a list of reasons and is not run at all.

A command that passes runs in a short-lived child PowerShell (the same executable as the session), because
PowerShell writes "What if:" lines to the console host, which the session's runspace doesn't have. The child
starts clean: variables and functions from earlier commands in the session aren't defined there. The command
reaches the child through an environment variable, not its command line.
"""
from __future__ import annotations

import base64

MAX_PREVIEW = 20_000  # characters
MARK = "PREVIEW-UNAVAILABLE"

_CHECK = r"""& {
$src = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('__SRC__'))
$tok = $null; $err = $null
$ast = [System.Management.Automation.Language.Parser]::ParseInput($src, [ref]$tok, [ref]$err)
$why = [System.Collections.Generic.List[string]]::new()
if ($err.Count) { $why.Add("it doesn't parse: " + $err[0].Message) }
$safe = '^(Get|Test|Select|Where|Sort|Group|Measure|Compare|Format|ConvertTo|ConvertFrom|Resolve|Join|Split)-|^(ForEach-Object|Out-String|Out-Null|Write-(Output|Host|Verbose|Warning|Information|Debug))$'
$methods = '^(ToString|Trim|TrimStart|TrimEnd|Split|Replace|Substring|Contains|StartsWith|EndsWith|ToLower|ToUpper|ToLowerInvariant|ToUpperInvariant|IndexOf|LastIndexOf|PadLeft|PadRight|Join|Format|Round|Floor|Ceiling|Abs|Max|Min|Equals|GetType|CompareTo|AddDays|AddHours|AddMinutes|AddSeconds|ToShortDateString|ToLongDateString|Parse)$'
foreach ($n in $ast.FindAll({ $true }, $true)) {
  if ($n -is [System.Management.Automation.Language.CommandAst]) {
    $name = $n.GetCommandName()
    if (-not $name) { $why.Add('a command whose name is only known when it runs'); continue }
    $c = Get-Command $name -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($c -and $c.CommandType -eq 'Alias') { $c = $c.ResolvedCommand }
    if (-not $c) { $why.Add("$name isn't available on this server"); continue }
    if ($c.CommandType -in 'Cmdlet','Function' -and $c.Parameters -and $c.Parameters.ContainsKey('WhatIf')) { continue }
    if ($c.CommandType -eq 'Cmdlet' -and $c.Name -match $safe) { continue }
    if ($c.CommandType -in 'Cmdlet','Function') { $why.Add("$($c.Name) has no -WhatIf") }
    elseif ($c.CommandType -eq 'Application') { $why.Add("$($c.Name) is a program, not a PowerShell command, so it has no -WhatIf") }
    else { $why.Add("$($c.Name) is a $($c.CommandType.ToString().ToLower()), which has no -WhatIf") }
  } elseif ($n -is [System.Management.Automation.Language.InvokeMemberExpressionAst]) {
    $m = $n.Member.Value
    if (-not ($m -is [string]) -or $m -notmatch $methods) { $why.Add("the method call $($n.Extent.Text)") }
  } elseif ($n -is [System.Management.Automation.Language.FileRedirectionAst]) {
    if ($n.Location.Extent.Text -ne '$null') { $why.Add('output is redirected to a file') }
  } elseif ($n -is [System.Management.Automation.Language.CommandParameterAst]) {
    if ($n.ParameterName -eq 'WhatIf' -and $n.Argument) { $why.Add('-WhatIf is set explicitly') }
  } elseif ($n -is [System.Management.Automation.Language.VariableExpressionAst]) {
    if ($n.VariablePath.UserPath -match '^(WhatIfPreference|ConfirmPreference)$') { $why.Add('it changes $' + $n.VariablePath.UserPath) }
  } elseif ($n -is [System.Management.Automation.Language.AssignmentStatementAst]) {
    if ($n.Left -is [System.Management.Automation.Language.MemberExpressionAst]) { $why.Add('it sets a property on an object') }
  }
}
if ($why.Count) {
  '__MARK__'
  $why | Select-Object -Unique | ForEach-Object { "- $_" }
} else {
  $env:TETHER_PREVIEW = '__SRC__'  # base64, decoded in the child: no code page can alter the command
  try {
    # Each output line comes back as base64 UTF-8 behind "L:", since console code pages turn other characters into
    # '?'. "What if:" lines are written to the host, not the output, so they arrive as plain text, in order.
    $child = "`$WhatIfPreference = `$true; `$ConfirmPreference = 'None'; `$e = { process { 'L:' + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes([string]`$_)) } }; try { . ([scriptblock]::Create([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(`$env:TETHER_PREVIEW)))) 2>&1 | Out-String -Stream -Width 200 | & `$e } catch { `$_ | Out-String -Stream -Width 200 | & `$e }`n`n"
    $child | & (Get-Process -Id $PID).Path -NoProfile -NonInteractive -NoLogo -Command - 2>&1 | ForEach-Object {
      $l = [string]$_
      if ($l -match '^L:([A-Za-z0-9+/=]*)$') { [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($Matches[1])) } else { $l }
    } | Out-String -Width 220
  } finally { Remove-Item Env:TETHER_PREVIEW -ErrorAction SilentlyContinue }
}
}"""


def script(command: str) -> str:
    """The text sent to the session for one preview."""
    src = base64.b64encode(command.encode("utf-8")).decode()
    return _CHECK.replace("__SRC__", src).replace("__MARK__", MARK)


def result(output: str, ok: bool) -> dict:
    """What the approval card shows: the preview, or why there is none."""
    text = output.strip()
    if MARK in text:
        reasons = [line[2:] for line in text.split(MARK, 1)[1].splitlines() if line.startswith("- ")]
        return {"available": False, "reasons": reasons, "output": ""}
    return {"available": True, "reasons": [], "output": text or "(the preview printed nothing)", "ok": ok}
