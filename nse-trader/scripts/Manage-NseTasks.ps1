param(
    [ValidateSet("install", "status", "run-daily", "test-daily", "run-quarterly", "remove")]
    [string]$Action = "status",
    [string]$DailyTime = "18:30",
    [string]$QuarterlyTime = "19:00",
    [int]$QuarterlyDay = 1,
    [string]$TaskPrefix = "NSE-Swing-V1",
    [string]$TestSession = "",
    [string]$BhavcopyPath = "",
    [int]$Retries = 3,
    [int]$RetryDelaySeconds = 300,
    [string]$PythonExe = "C:\Trading\.venv\Scripts\python.exe"
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$NseDir = Split-Path -Parent $ScriptDir
$DailyTaskName = "$TaskPrefix-Daily-Pipeline"
$QuarterlyTaskName = "$TaskPrefix-Quarterly-Fundamentals"

if (-not (Test-Path $PythonExe)) {
    throw "Python executable not found: $PythonExe"
}

function Register-UserTask {
    param(
        [string]$TaskName,
        [string]$Description,
        [string]$Arguments,
        $Trigger
    )
    $actionObj = New-ScheduledTaskAction -Execute $PythonExe -Argument $Arguments -WorkingDirectory $NseDir
    $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
    Register-ScheduledTask -TaskName $TaskName -Description $Description -Action $actionObj -Trigger $Trigger -Principal $principal -Settings $settings -Force | Out-Null
    Write-Output "Registered scheduled task: $TaskName"
}

function Register-QuarterlyCalendarTask {
    param(
        [string]$TaskName,
        [string]$Description,
        [string]$Arguments,
        [int]$DayOfMonth,
        [string]$TimeHHMM
    )
    # Build standard Task Scheduler XML via ScheduledTasks cmdlets and substitute ScheduleByMonth
    # (Windows Task Scheduler caps repetition intervals at 31 days; use calendar monthly recurrence).
    $actionObj = New-ScheduledTaskAction -Execute $PythonExe -Argument $Arguments -WorkingDirectory $NseDir
    $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
    $templateTrigger = New-ScheduledTaskTrigger -Daily -At $TimeHHMM
    $xmlText = New-ScheduledTask -Action $actionObj -Description $Description -Trigger $templateTrigger -Principal $principal -Settings $settings | Export-ScheduledTask

    $xmlDoc = [xml]$xmlText
    $ns = $xmlDoc.Task.NamespaceURI
    $ct = $xmlDoc.Task.Triggers.CalendarTrigger
    # Keep StartBoundary in local Windows timezone (no trailing UTC 'Z').
    $ct.StartBoundary = (Get-Date).ToString("yyyy-MM-dd") + "T$($TimeHHMM):00"
    $sbDay = $ct.SelectSingleNode("*[local-name()='ScheduleByDay']")
    if ($null -ne $sbDay) {
        [void]$ct.RemoveChild($sbDay)
    }

    $sbm = $xmlDoc.CreateElement("ScheduleByMonth", $ns)
    $dom = $xmlDoc.CreateElement("DaysOfMonth", $ns)
    $dayNode = $xmlDoc.CreateElement("Day", $ns)
    $dayNode.InnerText = [string]$DayOfMonth
    [void]$dom.AppendChild($dayNode)
    [void]$sbm.AppendChild($dom)

    $monthsNode = $xmlDoc.CreateElement("Months", $ns)
    foreach ($mName in @("January", "April", "July", "October")) {
        [void]$monthsNode.AppendChild($xmlDoc.CreateElement($mName, $ns))
    }
    [void]$sbm.AppendChild($monthsNode)
    [void]$ct.AppendChild($sbm)

    Register-ScheduledTask -TaskName $TaskName -Xml $xmlDoc.OuterXml -Force | Out-Null
    Write-Output "Registered scheduled task: $TaskName"
}

switch ($Action) {
    "install" {
        if ($DailyTime -notmatch "^(?:[01]\d|2[0-3]):[0-5]\d$") {
            throw "DailyTime must use HH:MM 24-hour format"
        }
        if ($QuarterlyTime -notmatch "^(?:[01]\d|2[0-3]):[0-5]\d$") {
            throw "QuarterlyTime must use HH:MM 24-hour format"
        }
        if ($QuarterlyDay -lt 1 -or $QuarterlyDay -gt 28) {
            throw "QuarterlyDay must be between 1 and 28"
        }

        $dailyTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At $DailyTime
        $dailyArgs = "-m automation.cli daily --retries $Retries --retry-delay $RetryDelaySeconds --download-nse-index"
        Register-UserTask -TaskName $DailyTaskName -Description "NSE Daily Bhavcopy update, validation, and swing scan" -Arguments $dailyArgs -Trigger $dailyTrigger

        # Quarterly calendar check trigger: Jan 1, Apr 1, Jul 1, Oct 1 at QuarterlyTime (local timezone); workflow checks filing availability.
        $quarterlyArgs = "-m automation.cli quarterly --fetch-nse"
        Register-QuarterlyCalendarTask -TaskName $QuarterlyTaskName -Description "NSE Quarterly fundamental refresh and proposal staging" -Arguments $quarterlyArgs -DayOfMonth $QuarterlyDay -TimeHHMM $QuarterlyTime
    }

    "status" {
        foreach ($name in @($DailyTaskName, $QuarterlyTaskName)) {
            $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
            if ($null -eq $task) {
                Write-Output "$name : NOT_REGISTERED"
            } else {
                $info = Get-ScheduledTaskInfo -TaskName $name
                Write-Output ("$name : State=$($task.State) | LastRun=$($info.LastRunTime) | NextRun=$($info.NextRunTime) | LastResult=$($info.LastTaskResult)")
            }
        }
        Push-Location $NseDir
        try {
            & $PythonExe -m automation.cli status
        } finally {
            Pop-Location
        }
    }

    "run-daily" {
        Push-Location $NseDir
        try {
            & $PythonExe -m automation.cli daily --retries $Retries --retry-delay $RetryDelaySeconds --download-nse-index
        } finally {
            Pop-Location
        }
    }

    "test-daily" {
        if (-not $TestSession) {
            throw "Specify -TestSession YYYY-MM-DD for test-daily"
        }
        $cliArgs = @("-m", "automation.cli", "daily", "--test-session", $TestSession)
        if ($BhavcopyPath) {
            $cliArgs += @("--bhavcopy", $BhavcopyPath)
        }
        Push-Location $NseDir
        try {
            & $PythonExe @cliArgs
        } finally {
            Pop-Location
        }
    }

    "run-quarterly" {
        Push-Location $NseDir
        try {
            & $PythonExe -m automation.cli quarterly
        } finally {
            Pop-Location
        }
    }

    "remove" {
        foreach ($name in @($DailyTaskName, $QuarterlyTaskName)) {
            $existing = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
            if ($null -ne $existing) {
                Unregister-ScheduledTask -TaskName $name -Confirm:$false
                Write-Output "Removed scheduled task: $name"
            } else {
                Write-Output "Scheduled task not present: $name"
            }
        }
    }
}
