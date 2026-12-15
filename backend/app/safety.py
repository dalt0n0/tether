"""Risk classification for commands the agent wants to run.

`classify_powershell` is deliberately conservative: a command counts as read-only only if every
cmdlet, alias and executable it uses is on a known read-only list. Anything unknown is "write".
`always_confirm` patterns force a human approval even in auto mode.
"""
from __future__ import annotations

import re

READ_VERBS = {
    "get", "test", "measure", "select", "where", "sort", "format", "find", "resolve", "search",
    "show", "convertto", "convertfrom", "compare", "group", "foreach", "join", "split", "out",
    "write", "trace", "confirm", "read",
}
# Out-/Write-/Read- verbs that are not harmless:
WRITE_CMDLETS = {"out-file", "out-printer", "write-eventlog", "read-host", "out-gridview",
                 "export-csv", "export-clixml", "tee-object", "set-content", "add-content"}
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
    "date", "env", "printenv", "mount", "lscpu", "lsof", "stat", "wc", "awk", "sort", "uniq",
}
# Executables that are read-only only with some sub-commands.
EXE_WRITE_ARGS = {
    "w32tm": r"/(resync|config|register|unregister)",
    "wevtutil": r"\b(cl|clear-log|sl|set-log|im|install-manifest|um)\b",
    "certutil": r"-(delstore|addstore|repairstore|setreg|install)",
    "netsh": r".",  # netsh is write unless proven otherwise
    "systemctl": r"\b(start|stop|restart|reload|enable|disable|mask|kill|daemon-reload)\b",
    "repadmin": r"/(syncall|replicate|add|del|kcc|options)",
    "dnscmd": r"/(record|zone)(add|delete|reset)",
    "find": r"-(delete|exec)",
}
KEYWORDS = {"if", "else", "elseif", "foreach", "for", "while", "do", "try", "catch", "finally", "return",
            "switch", "param", "begin", "process", "end", "function", "break", "continue", "throw",
            "in", "true", "false", "null", "not", "and", "or", "then", "fi", "done", "echo"}
DANGEROUS_METHODS = re.compile(
    r"\.(Kill|Delete|Remove\w*|Stop\w*|Start\w*|Set\w+|Invoke\w*|Create\w*|Write\w*|Move\w*|Copy\w*|Clear|Reset\w*|"
    r"Shutdown|Reboot|Terminate|Uninstall|Install|Put|Save|Commit|ExecQuery)\s*\(", re.I)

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

_STRING = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"`]|`.)*\"")
_SPLIT = re.compile(r"[;|\n&(){}]+")


def _strip_strings(cmd: str) -> str:
    return _STRING.sub("''", cmd)


def classify_powershell(command: str) -> tuple[str, str]:
    """Return ("read" | "write", reason)."""
    raw = command.strip()
    if not raw:
        return "read", "empty"
    body = _strip_strings(raw)
    # strip comments
    body = re.sub(r"<#.*?#>", " ", body, flags=re.S)
    body = re.sub(r"(?m)#.*$", " ", body)

    if DANGEROUS_METHODS.search(body):
        return "write", "calls a .NET method that can change state"
    if re.search(r"(?<![0-9*])>{1,2}(?!\s*&|\s*\$null)", body):
        return "write", "redirects output to a file"

    # Every Verb-Noun token must be read-only.
    for m in re.finditer(r"\b([A-Za-z]+)-([A-Za-z][\w]*)\b", body):
        name = f"{m.group(1)}-{m.group(2)}".lower()
        verb = m.group(1).lower()
        # skip parameters like -ErrorAction (preceded by space+dash) - handled by regex boundary:
        start = m.start()
        if start > 0 and body[start - 1] == "-":
            continue
        if name in WRITE_CMDLETS:
            return "write", f"uses {m.group(0)}"
        if verb not in READ_VERBS:
            return "write", f"uses {m.group(0)}"

    # Inspect the first word of every statement / pipeline segment.
    for seg in _SPLIT.split(body):
        seg = seg.strip()
        if not seg:
            continue
        seg = re.sub(r"^\$[\w:]+\s*[+\-]?=\s*", "", seg)  # $x = ...
        if re.match(r"^\w+\s*=", seg):  # hashtable entry such as n='Name'
            continue
        if not seg or seg.startswith(("$", "-", "'", '"', ",", "@", "[", ".", "!")) or seg[0].isdigit():
            continue
        word = re.split(r"\s+", seg, maxsplit=1)[0].lower()
        word = word.removesuffix(".exe")
        if word in KEYWORDS or re.fullmatch(r"[a-z]+-[a-z]\w*", word):
            continue  # cmdlets already checked above
        if word in READ_ALIASES:
            continue
        if word in READ_EXES:
            pat = EXE_WRITE_ARGS.get(word)
            if pat and re.search(pat, seg[len(word):], re.I):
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
