"""Risk classification for commands the agent wants to run.

`classify_powershell` is deliberately conservative: a command counts as read-only only if every
cmdlet, alias, executable and .NET method it uses is on a known read-only list. Anything unknown,
and anything it can't follow (the call operator, dot-sourcing, code hidden in strings), is "write".
`always_confirm` patterns force a human approval even in auto mode.

The input is read the way PowerShell reads it: single- and double-quoted strings (typographic quotes
too), here-strings, backtick escapes and comments. Code inside an expandable string ("...$(...)...")
runs, so it is classified as well.
"""
from __future__ import annotations

import re

READ_VERBS = {
    "get", "test", "measure", "select", "where", "sort", "format", "find", "resolve", "search",
    "show", "convertto", "convertfrom", "compare", "group", "foreach", "join", "split", "trace", "confirm",
}
# PowerShell's approved verbs (Get-Verb) plus the built-in unapproved ones. A Verb-Noun word with another
# verb is an argument (a host or account name such as svc-intranet), unless it starts a statement.
APPROVED_VERBS = {
    "add", "clear", "close", "copy", "enter", "exit", "find", "format", "get", "hide", "join", "lock", "move",
    "new", "open", "optimize", "pop", "push", "redo", "remove", "rename", "reset", "resize", "search", "select",
    "set", "show", "skip", "split", "step", "switch", "undo", "unlock", "watch", "connect", "disconnect", "read",
    "receive", "send", "write", "backup", "checkpoint", "compare", "compress", "convert", "convertfrom",
    "convertto", "dismount", "edit", "expand", "export", "group", "import", "initialize", "limit", "merge",
    "mount", "out", "publish", "restore", "save", "sync", "unpublish", "update", "debug", "measure", "ping",
    "repair", "resolve", "test", "trace", "approve", "assert", "build", "complete", "confirm", "deny", "deploy",
    "disable", "enable", "install", "invoke", "register", "request", "restart", "resume", "start", "stop",
    "submit", "suspend", "uninstall", "unregister", "wait", "block", "grant", "protect", "revoke", "unblock",
    "unprotect", "use", "where", "foreach", "sort", "tee", "kill",
}
# Out-, Write- and Read- cmdlets can send data anywhere (files, printers, S3, SQL tables): only these are harmless.
READ_OUT_WRITE = {
    "out-string", "out-null", "out-host", "out-default", "write-output", "write-host", "write-verbose",
    "write-debug", "write-warning", "write-error", "write-information", "write-progress",
}
# Cmdlets with a read-only verb that still change state.
WRITE_CMDLETS = {"format-volume", "get-wuinstall"}
# Cmdlets with a read-only verb that change state with some parameters.
CMDLET_WRITE_ARGS = {
    "test-computersecurechannel": r"-r(e(p(a(i(r)?)?)?)?)?\b",
    "get-windowsupdate": r"-(install|download|hide|accept\w*|autoreboot|ignorereboot)\b",
    "search-mailbox": r"-(deletecontent|targetmailbox|targetfolder)\b",
}
READ_ALIASES = {
    "ls", "dir", "gci", "cat", "gc", "type", "select", "where", "?", "%", "foreach", "sort", "ft", "fl",
    "fw", "gps", "ps", "gsv", "gwmi", "gcim", "measure", "echo", "write", "gm", "gi", "gp", "gl", "pwd",
    "group", "compare", "diff", "h", "history", "gal", "gcm", "help", "man", "sls", "select-string",
    "gv", "gdr", "ghy", "gjb", "rvpa",
}
READ_EXES = {
    "ipconfig", "ping", "nslookup", "netstat", "whoami", "hostname", "systeminfo", "tracert", "pathping",
    "quser", "qwinsta", "query", "route", "arp", "getmac", "nltest", "dcdiag", "repadmin", "gpresult",
    "w32tm", "driverquery", "tasklist", "wevtutil", "klist", "certutil", "dfsrdiag", "dnscmd",
    "uname", "uptime", "df", "du", "free", "top", "ps", "ss", "ip", "dig", "host", "journalctl",
    "systemctl", "cat", "grep", "tail", "head", "ls", "find", "lsblk", "id", "who", "w", "last",
    "date", "env", "printenv", "mount", "lscpu", "lsof", "stat", "wc", "sort", "uniq",
}
# Executables that are read-only only without these arguments.
EXE_WRITE_ARGS = {
    "w32tm": r"/(resync|config|register|unregister)",
    "wevtutil": r"\b(cl|clear-log|sl|set-log|im|install-manifest|um|uninstall-manifest|epl|export-log|al|archive-log)\b",
    "certutil": r"-(delstore|addstore|repairstore|setreg|delreg|install\w*|urlcache|decode\w*|encode\w*|importpfx|"
                r"exportpfx|importcert|importkms|mergepfx|convertepf|dspublish|delkey|vroot|shutdown|revoke|resubmit|"
                r"deny|deleterow|restore\w*|backup\w*|setcasites|sign|addenrollmentserver|deleteenrollmentserver|f)\b",
    "netsh": r".",  # netsh is write unless proven otherwise
    "systemctl": r"\b(start|stop|restart|reload|enable|disable|mask|unmask|kill|daemon-reload|daemon-reexec|isolate|"
                 r"reboot|poweroff|halt|suspend|hibernate|set-property|set-default|edit|preset|preset-all|link|revert|"
                 r"try-restart|reload-or-restart|try-reload-or-restart|condrestart|reset-failed|import-environment|"
                 r"set-environment|unset-environment|rescue|emergency|default|kexec|exit|switch-root|freeze|thaw|"
                 r"clean|bind|mount-image|add-wants|add-requires)\b",
    "repadmin": r"/(syncall|replicate|add|del\w*|kcc|options|rehost|unhost|removelingeringobjects|setattr|"
                r"rodcpwdrepl|siteoptions|replsingleobj|prp)\b",
    "dnscmd": r"/(record\w+|zone(add|delete|reset\w*|reload|refresh|writeback|pause|resume|export|"
              r"changedirectorypartition)|config|clearcache|ageallrecords|startscavenging|resetforwarders|"
              r"resetlistenaddresses|\w*directorypartition\w*|writebackfiles)\b",
    "find": r"-(delete|exec\w*|ok\w*|fprint\w*|fls)\b",
    "env": r"\S",  # env runs whatever command follows it
    "mount": r"\S",  # bare `mount` lists; anything else mounts
    "hostname": r"^\s+[^-\s]",  # a name argument sets it
    "date": r"(^|\s)(-s|--set)\b",
    "sort": r"(^|\s)(-o|--output)\b",
    "uniq": r"(^|\s)[^-\s]\S*\s+[^-\s]",  # uniq INPUT OUTPUT writes OUTPUT
    "ip": r"\b(add|del|delete|set|change|replace|flush|append|prepend)\b",
    "route": r"(^|\s)(add|delete|change|-f|-p)\b",
    "arp": r"(^|\s)-[ds]\b",
    "ss": r"(^|\s)(-K|--kill)\b",
    "journalctl": r"--(vacuum\S*|rotate|flush|relinquish-var|setup-keys|sync)",
    "dcdiag": r"/fix\b",
    "nltest": r"/(sc_reset|sc_change_pwd|dsregdns|dsderegdns|shutdown|scavenge|transport_notify)",
    "klist": r"\b(purge|purge_bind|add_bind)\b",
    "gpresult": r"/[hx]\b",
    "ipconfig": r"/(release|renew|flushdns|registerdns|setclassid)",
}
KEYWORDS = {"if", "else", "elseif", "foreach", "for", "while", "do", "try", "catch", "finally", "return",
            "switch", "param", "begin", "process", "end", "function", "break", "continue", "throw",
            "in", "true", "false", "null", "not", "and", "or", "then", "fi", "done", "echo"}
# .NET methods (obj.Name(...) and [Type]::Name(...)) that only compute or read. Anything else is "write".
READ_METHODS = re.compile(
    r"(to\w*|get\w*|trim\w*|split|substring|contains\w*|replace|equals|startswith|endswith|(last)?indexof\w*|"
    r"pad(left|right)|round|floor|ceiling|truncate|abs|max|min|pow|sqrt|log\d*|"
    r"add(days|hours|minutes|seconds|milliseconds|months|years|ticks)|subtract|format|join|compare\w*|"
    r"(try)?parse\w*|exists|normalize|is\w+|has\w+|match(es)?|escape|unescape|count|sum|average|"
    r"reverse|distinct|movenext|clone|where|foreach|readall\w*|readline|readtoend|read)", re.I)
_METHOD_CALL = re.compile(r"(?:\.|::)\s*([A-Za-z_]\w*)\s*\(")
# Members that change state, when named rather than called (ForEach-Object Kill, % Delete).
DANGEROUS_MEMBER = re.compile(
    r"(kill|delete|remove|stop|start|set|invoke|create|write|move|copy|clear|reset|shutdown|reboot|terminate|"
    r"uninstall|install|put|save|commit|change|add|rename|format|dismount|mount|disable|enable|join|unjoin|"
    r"unlock|update|send|upload|download|exec|run|close|abort|cancel|resume|suspend|pause|publish|import|"
    r"export|apply|grant|revoke|restore|backup|flush|purge)\w*", re.I)

DEFAULT_ALWAYS_CONFIRM = [
    r"Remove-Item\b.*-Recurse",
    r"\b(Format-Volume|Clear-Disk|Initialize-Disk|Remove-Partition|Set-Disk)\b",
    r"\b(Stop-Computer|Restart-Computer|shutdown(\.exe)?|reboot|poweroff|halt)\b",
    r"\b(Stop|Restart)-Service\b.*\b(WinRM|sshd|TermService|Netlogon|NTDS|DNS)\b",
    r"\b(Disable-NetAdapter|Remove-NetIPAddress|Set-NetIPAddress|New-NetFirewallRule|Set-NetFirewallProfile)\b",
    r"\bnetsh\s+(advfirewall|interface|int)\b",
    r"\b(diskpart|bcdedit|bcdboot|cipher\s+/w|sdelete)\b",
    r"\b(vssadmin|wbadmin)\s+delete\b",
    r"\b(Remove-AD\w+|Disable-ADAccount|Set-ADAccountPassword|Remove-Mailbox|Remove-Computer|Reset-ComputerMachinePassword)\b",
    r"\bUninstall-\w+\b",
    r"\bSet-ExecutionPolicy\b",
    r"\brm\s+-[a-z]*r[a-z]*f?\b",
    r"\b(mkfs|dd\s+if=|fdisk|parted|wipefs)\b",
    r"\b(Clear-EventLog|wevtutil\s+cl)\b",
    r"\b(Invoke-Expression|iex)\b.*\b(DownloadString|irm|iwr|Invoke-RestMethod|Invoke-WebRequest)\b",
]

_SQ = "'‘’‚‛"  # PowerShell treats typographic quotes as quotes too
_DQ = "\"“”„"
_SPLIT = re.compile(r"[;|\n&(){}]+")
_HERE = re.compile("@([" + _SQ + _DQ + r"])[ \t]*\r?\n")


def _subexpressions(text: str) -> list[str]:
    """Code inside $( ... ) in an expandable string. Unbalanced text runs to the end (more is safer)."""
    out = []
    for m in re.finditer(r"\$\(", text):
        depth, j = 1, m.end()
        while j < len(text) and depth:
            depth += {"(": 1, ")": -1}.get(text[j], 0)
            j += 1
        out.append(text[m.end():j - 1 if depth == 0 else j])
    return out


def _scan(cmd: str) -> tuple[str, list[str]]:
    """The command with string contents and comments removed, plus the code found inside expandable strings."""
    out: list[str] = []
    inner: list[str] = []
    i, n = 0, len(cmd)

    def token_start() -> bool:
        return not out or out[-1].isspace() or out[-1] in ";|&(){},="

    while i < n:
        ch = cmd[i]
        here = _HERE.match(cmd, i) if ch == "@" else None
        if here:
            quotes = _DQ if here.group(1) in _DQ else _SQ
            end = re.compile(r"\r?\n[" + quotes + "]@").search(cmd, here.end())
            content = cmd[here.end():end.start() if end else n]
            if quotes == _DQ:
                inner += _subexpressions(content)
            out.append("''")
            i = end.end() if end else n
        elif ch in _SQ:
            j = i + 1
            while j < n and not (cmd[j] in _SQ and not (j + 1 < n and cmd[j + 1] in _SQ)):
                j += 2 if cmd[j] in _SQ else 1
            out.append("''")
            i = j + 1
        elif ch in _DQ:
            j = i + 1
            while j < n:
                if cmd[j] == "`":
                    j += 2
                elif cmd[j] in _DQ:
                    if j + 1 < n and cmd[j + 1] in _DQ:
                        j += 2
                    else:
                        break
                else:
                    j += 1
            inner += _subexpressions(cmd[i + 1:j])
            out.append("''")
            i = j + 1
        elif ch == "`":  # escape: the next character is literal; backtick-newline continues the line
            out.append(" " if i + 1 >= n or cmd[i + 1] in "\r\n" else "x")
            i += 2
        elif ch == "<" and cmd.startswith("<#", i) and token_start():
            end_at = cmd.find("#>", i + 2)
            out.append(" ")
            i = n if end_at < 0 else end_at + 2
        elif ch == "#" and token_start():
            end_at = cmd.find("\n", i)
            i = n if end_at < 0 else end_at
        else:
            out.append(ch)
            i += 1
    return "".join(out), inner


def _segment_end(body: str, start: int) -> int:
    m = _SPLIT.search(body, start)
    return m.start() if m else len(body)


def classify_powershell(command: str, _depth: int = 0) -> tuple[str, str]:
    """Return ("read" | "write", reason)."""
    raw = command.strip()
    if not raw:
        return "read", "empty"
    body, inner = _scan(raw)
    for code in inner:
        if _depth >= 4:
            return "write", "code nested deep inside strings"
        risk, why = classify_powershell(code, _depth + 1)
        if risk == "write":
            return "write", f"{why} (inside a string)"

    for m in re.finditer(r"(?<![>&])&(?!&)", body):
        rest = body[m.end():].lstrip(" \t")
        if rest and rest[0] not in "{;|)\r\n&":
            return "write", "runs a command through the call operator (&)"
    for m in _METHOD_CALL.finditer(body):
        name = m.group(1)
        if not READ_METHODS.fullmatch(name):
            return "write", f"calls the .NET method {name}()"
        if name.lower() in ("foreach", "where") and not body[m.end():].lstrip().startswith("{"):
            return "write", f"calls .{name}() with a member name"
    if re.search(r"(\$[\w:]+|\))(\.\w+)+\s*[-+*/]?=(?!=)", body):
        return "write", "sets a property on an object"
    if re.search(r">{1,2}(?!\s*&\d)(?!\s*\$null\b)", body):
        return "write", "redirects output to a file"

    # Every Verb-Noun token must be read-only.
    for m in re.finditer(r"\b([A-Za-z]+)-([A-Za-z][\w]*)\b", body):
        if m.start() > 0 and body[m.start() - 1] == "-":
            continue  # a parameter such as -ErrorAction
        name, verb = m.group(0).lower(), m.group(1).lower()
        if verb not in APPROVED_VERBS:
            continue  # an argument; at the start of a statement the check below catches it
        if name in WRITE_CMDLETS:
            return "write", f"uses {m.group(0)}"
        if verb in ("out", "write"):
            if name not in READ_OUT_WRITE:
                return "write", f"uses {m.group(0)}"
            continue
        if verb not in READ_VERBS:
            return "write", f"uses {m.group(0)}"
        pat = CMDLET_WRITE_ARGS.get(name)
        if pat and re.search(pat, body[m.end():_segment_end(body, m.end())], re.I):
            return "write", f"{m.group(0)} with modifying parameters"

    # Inspect the first word of every statement / pipeline segment.
    for seg in _SPLIT.split(body):
        seg = seg.strip()
        if not seg:
            continue
        if re.match(r"\.(\s+\S|\$|\.?[\\/])", seg):
            return "write", "runs a script (dot-sourcing or a relative path)"
        seg = re.sub(r"^\$[\w:]+\s*[+\-]?=\s*", "", seg)  # $x = ...
        if re.match(r"^\w+\s*=", seg):  # hashtable entry such as n='Name'
            continue
        if not seg or seg.startswith(("$", "-", "'", '"', ",", "@", "[", ".", "!")) or seg[0].isdigit():
            continue
        word = re.split(r"\s+", seg, maxsplit=1)[0].lower()
        word = word.removesuffix(".exe")
        if word in ("%", "foreach", "foreach-object"):
            for tok in seg[len(word):].split():
                if tok == "''":
                    return "write", "ForEach-Object with a member named in a string"
                if re.fullmatch(r"[A-Za-z_]\w*", tok) and DANGEROUS_MEMBER.fullmatch(tok):
                    return "write", f"ForEach-Object calls {tok}"
            continue
        if re.fullmatch(r"[a-z]+-[a-z]\w*", word):
            if word.split("-", 1)[0] in APPROVED_VERBS:
                continue  # cmdlets already checked above
            return "write", f"unknown command '{word}'"
        if word in KEYWORDS:
            continue
        if word in READ_ALIASES:
            continue
        if word in READ_EXES:
            pat = EXE_WRITE_ARGS.get(word)
            if pat and re.search(pat, seg[len(word):].removeprefix(".exe"), re.I):
                return "write", f"{word} with modifying arguments"
            continue
        if word in EXE_WRITE_ARGS:
            return "write", f"uses {word}"
        if word in {"-eq", "-ne", "-like", "-match", "-gt", "-lt", "-and", "-or"}:
            continue
        return "write", f"unknown command '{word}'"
    return "read", "only read-only commands"


def always_confirm_match(command: str, patterns: list[str]) -> str | None:
    for p in patterns:
        try:
            if re.search(p, command, re.I | re.S):
                return p
        except re.error:
            continue
    return None
