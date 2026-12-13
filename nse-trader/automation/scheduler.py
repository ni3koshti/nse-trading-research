"""Windows Task Scheduler configuration builder and read-only status inspector."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import getpass
import json
from pathlib import Path
import re
import subprocess
from typing import Any
from xml.sax.saxutils import escape as xml_escape

TIME_PATTERN = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")

WINDOWS_MONTH_ELEMENTS: dict[int, str] = {
    1: "January",
    2: "February",
    3: "March",
    4: "April",
    5: "May",
    6: "June",
    7: "July",
    8: "August",
    9: "September",
    10: "October",
    11: "November",
    12: "December",
}


@dataclass(frozen=True)
class TaskScheduleConfig:
    task_prefix: str = "NSE-Swing-V1"
    daily_time: str = "18:30"
    quarterly_day: int = 1
    quarterly_time: str = "19:00"
    quarterly_months: tuple[int, ...] = (1, 4, 7, 10)
    python_exe: str = r"C:\Trading\.venv\Scripts\python.exe"
    nse_dir: Path = Path(__file__).resolve().parents[1]
    retries: int = 3
    retry_delay_seconds: int = 300
    download_nse_index: bool = True

    def __post_init__(self) -> None:
        if not self.task_prefix.strip():
            raise ValueError("task_prefix is required")
        if not TIME_PATTERN.fullmatch(self.daily_time):
            raise ValueError("daily_time must use 24-hour HH:MM format")
        if not TIME_PATTERN.fullmatch(self.quarterly_time):
            raise ValueError("quarterly_time must use 24-hour HH:MM format")
        if not 1 <= int(self.quarterly_day) <= 28:
            raise ValueError("quarterly_day must be between 1 and 28")
        months = tuple(int(m) for m in self.quarterly_months)
        if not months or any(m not in WINDOWS_MONTH_ELEMENTS for m in months):
            raise ValueError("quarterly_months must contain valid month numbers 1..12")
        if int(self.retries) < 1 or int(self.retry_delay_seconds) < 0:
            raise ValueError("Invalid retry settings")


def next_quarterly_run_dates(
    config: TaskScheduleConfig = TaskScheduleConfig(),
    *,
    after: datetime | None = None,
    count: int = 4,
) -> list[datetime]:
    """Compute the next `count` local calendar trigger timestamps for quarterly schedule."""
    if count < 1:
        return []
    anchor = after or datetime.now()
    hour, minute = (int(p) for p in config.quarterly_time.split(":"))
    months = sorted({int(m) for m in config.quarterly_months})
    day = int(config.quarterly_day)

    upcoming: list[datetime] = []
    year = anchor.year
    while len(upcoming) < count:
        for month in months:
            candidate = datetime(year, month, day, hour, minute, 0)
            if candidate > anchor:
                upcoming.append(candidate)
                if len(upcoming) >= count:
                    break
        year += 1
    return upcoming


def build_quarterly_task_xml(
    config: TaskScheduleConfig = TaskScheduleConfig(),
    *,
    user_id: str | None = None,
    start_date: date | None = None,
) -> str:
    """Render standard Windows Task Scheduler XML using ScheduleByMonth (local timezone, no P90D)."""
    uid = xml_escape(user_id or getpass.getuser())
    base_dt = start_date or date.today()
    hour, minute = (int(p) for p in config.quarterly_time.split(":"))
    start_boundary = f"{base_dt.isoformat()}T{hour:02d}:{minute:02d}:00"
    months_xml = "".join(
        f"<{WINDOWS_MONTH_ELEMENTS[int(m)]} />"
        for m in sorted({int(x) for x in config.quarterly_months})
    )
    nse_dir = xml_escape(str(Path(config.nse_dir)))
    exe = xml_escape(str(config.python_exe))
    args = xml_escape("-m automation.cli quarterly --fetch-nse")
    desc = xml_escape(
        "Quarterly NSE fundamental refresh and proposal staging (Jan 1, Apr 1, Jul 1, Oct 1)"
    )
    return (
        '<?xml version="1.0" encoding="UTF-16"?>'
        '<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">'
        f"<RegistrationInfo><Description>{desc}</Description></RegistrationInfo>"
        "<Triggers>"
        "<CalendarTrigger>"
        f"<StartBoundary>{start_boundary}</StartBoundary>"
        "<Enabled>true</Enabled>"
        "<ScheduleByMonth>"
        f"<DaysOfMonth><Day>{int(config.quarterly_day)}</Day></DaysOfMonth>"
        f"<Months>{months_xml}</Months>"
        "</ScheduleByMonth>"
        "</CalendarTrigger>"
        "</Triggers>"
        "<Principals>"
        "<Principal>"
        f"<UserId>{uid}</UserId>"
        "<LogonType>InteractiveToken</LogonType>"
        "<RunLevel>LeastPrivilege</RunLevel>"
        "</Principal>"
        "</Principals>"
        "<Settings>"
        "<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>"
        "<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>"
        "<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>"
        "<AllowHardTerminate>true</AllowHardTerminate>"
        "<StartWhenAvailable>true</StartWhenAvailable>"
        "<RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>"
        "<AllowStartOnDemand>true</AllowStartOnDemand>"
        "<Enabled>true</Enabled>"
        "<Hidden>false</Hidden>"
        "<RunOnlyIfIdle>false</RunOnlyIfIdle>"
        "<DisallowStartOnRemoteAppSession>false</DisallowStartOnRemoteAppSession>"
        "<UseUnifiedSchedulingEngine>true</UseUnifiedSchedulingEngine>"
        "<WakeToRun>false</WakeToRun>"
        "<ExecutionTimeLimit>PT72H</ExecutionTimeLimit>"
        "<Priority>7</Priority>"
        "</Settings>"
        "<Actions>"
        f"<Exec><Command>{exe}</Command><Arguments>{args}</Arguments><WorkingDirectory>{nse_dir}</WorkingDirectory></Exec>"
        "</Actions>"
        "</Task>"
    )


def build_task_definitions(config: TaskScheduleConfig = TaskScheduleConfig()) -> list[dict[str, Any]]:
    """Build deterministic Windows Task Scheduler definitions without requiring Admin rights."""
    nse_dir = str(Path(config.nse_dir))
    daily_args = [
        "-m",
        "automation.cli",
        "daily",
        "--retries",
        str(config.retries),
        "--retry-delay",
        str(config.retry_delay_seconds),
    ]
    if config.download_nse_index:
        daily_args.append("--download-nse-index")

    quarterly_args = [
        "-m",
        "automation.cli",
        "quarterly",
        "--fetch-nse",
    ]

    return [
        {
            "task_name": f"{config.task_prefix}-Daily-Pipeline",
            "description": (
                "Daily post-close NSE Bhavcopy update, normalization, validation, and technical swing scan"
            ),
            "schedule_type": "WEEKLY",
            "days_of_week": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"],
            "start_time": config.daily_time,
            "run_level": "Limited",
            "executable": config.python_exe,
            "arguments": " ".join(daily_args),
            "working_directory": nse_dir,
        },
        {
            "task_name": f"{config.task_prefix}-Quarterly-Fundamentals",
            "description": (
                "Quarterly NSE fundamental filing availability check, refresh, and proposal staging"
            ),
            "schedule_type": "MONTHLY_QUARTERLY",
            "calendar_trigger": "ScheduleByMonth",
            "timezone": "LOCAL",
            "months": list(config.quarterly_months),
            "month_names": [WINDOWS_MONTH_ELEMENTS[int(m)] for m in config.quarterly_months],
            "day_of_month": int(config.quarterly_day),
            "start_time": config.quarterly_time,
            "run_level": "Limited",
            "executable": config.python_exe,
            "arguments": " ".join(quarterly_args),
            "working_directory": nse_dir,
        },
    ]


def query_scheduled_task_status(task_prefix: str = "NSE-Swing-V1") -> list[dict[str, Any]]:
    """Query Windows Task Scheduler for registered tasks matching task_prefix."""
    expected = [
        f"{task_prefix}-Daily-Pipeline",
        f"{task_prefix}-Quarterly-Fundamentals",
    ]
    ps_script = (
        f"$names = @('{expected[0]}', '{expected[1]}'); "
        "$out = foreach ($n in $names) { "
        "  $t = Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue; "
        "  if ($null -eq $t) { "
        "    [pscustomobject]@{ task_name = $n; state = 'NOT_REGISTERED'; last_run_time = ''; next_run_time = ''; last_task_result = $null } "
        "  } else { "
        "    $i = Get-ScheduledTaskInfo -TaskName $n -ErrorAction SilentlyContinue; "
        "    [pscustomobject]@{ "
        "      task_name = $n; "
        "      state = [string]$t.State; "
        "      last_run_time = if ($i -and $i.LastRunTime) { $i.LastRunTime.ToString('s') } else { '' }; "
        "      next_run_time = if ($i -and $i.NextRunTime) { $i.NextRunTime.ToString('s') } else { '' }; "
        "      last_task_result = if ($i) { $i.LastTaskResult } else { $null } "
        "    } "
        "  } "
        "}; "
        "$out | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            parsed = json.loads(proc.stdout.strip())
            if isinstance(parsed, dict):
                return [parsed]
            if isinstance(parsed, list):
                return parsed
    except Exception:
        pass

    return [
        {
            "task_name": name,
            "state": "UNKNOWN_OR_NOT_QUERIED",
            "last_run_time": "",
            "next_run_time": "",
            "last_task_result": None,
        }
        for name in expected
    ]
