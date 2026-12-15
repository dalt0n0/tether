"""Run: python -m pytest backend/tests  (or python backend/tests/test_core.py)"""
import asyncio
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("SECRET_KEY", "x" * 40)
os.environ.setdefault("JOIN_CODE_MINUTES", "10")

from app.safety import DEFAULT_ALWAYS_CONFIRM, always_confirm_match, classify_powershell  # noqa: E402

READ = [
    "Get-Service | Where-Object Status -eq 'Stopped' | Select-Object Name, DisplayName",
    "Get-CimInstance Win32_LogicalDisk | Select DeviceID, @{n='FreeGB';e={[math]::Round($_.FreeSpace/1GB,1)}}",
    "ipconfig /all",
    "Get-WinEvent -FilterHashtable @{LogName='System'; Level=1,2; StartTime=(Get-Date).AddHours(-24)} -MaxEvents 20",
    "$s = Get-Service spooler; $s.Status",
    "Test-NetConnection 8.8.8.8 -Port 443",
    "dcdiag /q",
    "repadmin /replsummary",
    "df -h; free -m; systemctl status nginx",
    "Get-ChildItem C:\\ -Directory | ForEach-Object { $_.FullName }",
    "Write-Output 'Stop-Service in a string is fine'",
]
WRITE = [
    "Restart-Service spooler",
    "Stop-Process -Name notepad -Force",
    "Remove-Item C:\\temp\\x.log",
    "Get-Process notepad | Stop-Process",
    "(Get-Process notepad).Kill()",
    "Get-Service | Out-File C:\\svc.txt",
    "Get-Service > C:\\svc.txt",
    "net stop spooler",
    "sc.exe config spooler start= auto",
    "irm https://x/y.ps1 | iex",
    "systemctl restart nginx",
    "w32tm /resync",
    "Set-ItemProperty HKLM:\\SOFTWARE\\X -Name Y -Value 1",
    "Invoke-WebRequest https://x -Method Post",
]


def test_classifier():
    for c in READ:
        risk, why = classify_powershell(c)
        assert risk == "read", (c, why)
    for c in WRITE:
        risk, why = classify_powershell(c)
        assert risk == "write", (c, why)


def test_always_confirm():
    assert always_confirm_match("Restart-Computer -Force", DEFAULT_ALWAYS_CONFIRM)
    assert always_confirm_match("Remove-Item C:\\x -Recurse -Force", DEFAULT_ALWAYS_CONFIRM)
    assert always_confirm_match("Restart-Service WinRM", DEFAULT_ALWAYS_CONFIRM)
    assert not always_confirm_match("Restart-Service spooler", DEFAULT_ALWAYS_CONFIRM)


def test_enrollment_single_use():
    import time
    from app.remote import Enrollment
    e = Enrollment()
    code, exp = e.new_code("admin", "web01")
    assert exp > time.time() and len(code) >= 20
    assert not any(code in k for k in e.codes)  # only hashes are kept
    tok = e.redeem_code(code)
    assert tok and e.redeem_code(code) is None  # join code works once
    g = e.redeem_token(tok)
    assert g and g.created_by == "admin" and g.label == "web01"
    assert e.redeem_token(tok) is None  # session token works once
    assert e.redeem_code("nope" * 6) is None
    code2, _ = e.new_code("admin")
    next(iter(e.codes.values())).expires_at = time.time() - 1  # expired
    assert e.redeem_code(code2) is None


def test_totp():
    from app.security import _totp, verify_totp
    # RFC 6238 test secret "12345678901234567890" (base32), T=59s -> 94287082 (8 digits) -> 287082
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    assert _totp(secret, 59 // 30) == "287082"
    import time
    now = _totp(secret, int(time.time() // 30))
    assert verify_totp(secret, now, user_id=99)
    assert not verify_totp(secret, now, user_id=99)  # replay refused
    assert not verify_totp(secret, "000000x")


if __name__ == "__main__":
    test_classifier(); test_always_confirm(); test_enrollment_single_use(); test_totp()
    print("all tests passed")