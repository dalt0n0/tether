"""Built-in agentic workflows (playbooks). Users can add their own from the UI."""
from __future__ import annotations

from . import db

BUILTIN = [
    dict(slug="health-check", name="Server health check", category="Diagnostics",
         description="CPU, memory, disks, uptime, failing services and recent critical events, with charts.",
         prompt=("Run a full health check of the attached server using read-only commands only.\n"
                 "1. Collect OS, uptime, last boot, CPU load, memory use, every fixed disk's size/free space, "
                 "automatic services that are not running, pending reboot state, and the 20 most recent Critical/Error "
                 "events from System and Application in the last 24 hours.\n"
                 "2. Use render_chart to show disk usage per volume (bar, percent used) and memory/CPU as gauges.\n"
                 "3. Finish with a short table: area, status (OK / Warning / Critical), finding, recommended action. "
                 "Do not change anything. {args}")),
    dict(slug="disk-space", name="Disk space analysis", category="Diagnostics",
         description="Find what is eating disk space and suggest safe cleanups.",
         args_hint="Drive letter or path (optional)",
         prompt=("Investigate disk usage on the attached server {args}. Show free space per volume as a chart, then find the "
                 "largest folders (top 15, two levels deep, skipping reparse points) and largest files over 500 MB. "
                 "Check common culprits: WinSxS, SoftwareDistribution, IIS logs, temp folders, Windows Error Reporting, "
                 "shadow copies, user profiles. Chart the top folders. Propose a cleanup plan with the space each step "
                 "frees and its risk. Run nothing that deletes data unless I approve it step by step.")),
    dict(slug="event-triage", name="Event log triage", category="Diagnostics",
         description="Group and explain recent errors from the event logs.",
         args_hint="Time window, e.g. 48h (optional)",
         prompt=("Triage the event logs on the attached server for the window {args} (default 24 hours). Pull Critical and "
                 "Error events from System, Application and any relevant role logs, group them by source and event ID, "
                 "chart the top sources by count, and explain each group: what it means, whether it matters, and what "
                 "to check next. Read-only.")),
    dict(slug="service-troubleshoot", name="Service troubleshooter", category="Remediation",
         description="Diagnose why a service is down or flapping and fix it with approval.",
         args_hint="Service name", default_mode="approve",
         prompt=("The service '{args}' on the attached server is failing. Diagnose it: status, start type, account, "
                 "dependencies and their state, recovery options, related events in the last 48 hours, the binary path "
                 "and whether it exists, port conflicts if it listens on a port. State the root cause with evidence. "
                 "Then propose the fix and run it only after approval, and verify the service stays running.")),
    dict(slug="windows-update", name="Windows Update status", category="Patching",
         description="Installed updates, pending updates, reboot state and WSUS/WUfB config.",
         prompt=("Report Windows Update status for the attached server: last 15 installed updates (chart installs per "
                 "month), whether a reboot is pending and why, Windows Update service state, WSUS / Windows Update for "
                 "Business policy settings from the registry, and recent update failures in the "
                 "WindowsUpdateClient event log. Read-only. {args}")),
    dict(slug="ad-health", name="Active Directory health", category="Identity",
         description="dcdiag, replication, FSMO, time sync and SYSVOL on a domain controller.",
         prompt=("The attached server is a domain controller. Check AD health with read-only tools: dcdiag (summarised), "
                 "repadmin /replsummary and /showrepl failures, FSMO role holders, w32tm time source and offset, "
                 "SYSVOL/NETLOGON shares, DFSR replication state, and DNS service health. Chart replication failures per "
                 "partner if any. Summarise problems by severity. {args}")),
    dict(slug="network-diag", name="Network diagnostics", category="Network",
         description="Connectivity, DNS, routes and ports from the server to a target.",
         args_hint="Target host or IP, optional port",
         prompt=("From the attached server, diagnose connectivity to {args}: adapter config and DNS servers, name "
                 "resolution, ping, traceroute (Test-NetConnection -TraceRoute), the port test if a port was given, the "
                 "route used, Windows Firewall profile state, and listening ports relevant to the problem. Chart latency "
                 "per hop if a trace was collected. Explain where the path breaks.")),
    dict(slug="perf-snapshot", name="Performance snapshot", category="Diagnostics",
         description="Top processes by CPU and memory with charts.",
         prompt=("Take a performance snapshot of the attached server: sample CPU twice 5 seconds apart, list the top 10 "
                 "processes by CPU and by working set, handle counts, and disk queue length. Use render_chart for top "
                 "processes by memory (bar) and CPU (bar). Point out anything abnormal. Read-only. {args}")),
    dict(slug="security-audit", name="Security quick audit", category="Security",
         description="Local admins, recent logons, firewall, Defender, RDP and risky settings.",
         prompt=("Run a read-only security quick audit of the attached server: members of the local Administrators "
                 "group, recent successful and failed logons (4624/4625 counts by account and source over 7 days; chart "
                 "failures by source), firewall profiles, Defender status and signature age, RDP and NLA settings, SMBv1, "
                 "LLMNR, unquoted service paths, scheduled tasks running as SYSTEM from user-writable paths, and pending "
                 "security updates. Rate each finding and recommend fixes. {args}")),
    dict(slug="pending-reboot", name="Pending reboot check", category="Patching",
         description="All the places Windows records a pending reboot.",
         prompt=("Check whether the attached server needs a reboot: CBS RebootPending, WindowsUpdate RebootRequired, "
                 "PendingFileRenameOperations, pending computer rename, SCCM client if present. Say which ones are set "
                 "and what set them. Read-only. {args}")),
]


def seed() -> None:
    for w in BUILTIN:
        db.ex(
            "INSERT INTO workflows(slug,name,description,category,prompt,requires_host,args_hint,default_mode,builtin) "
            "VALUES(?,?,?,?,?,1,?,?,1) ON CONFLICT(slug) DO UPDATE SET name=excluded.name, description=excluded.description, "
            "category=excluded.category, prompt=excluded.prompt, args_hint=excluded.args_hint, "
            "default_mode=excluded.default_mode WHERE workflows.builtin=1",
            (w["slug"], w["name"], w["description"], w["category"], w["prompt"], w.get("args_hint", ""),
             w.get("default_mode")))


def render(wf: dict, args: str) -> str:
    return wf["prompt"].replace("{args}", args.strip()).strip()
