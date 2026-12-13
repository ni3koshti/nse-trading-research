# Run this commands when powershell window start
cd C:\Trading\day-trader-skill
C:\Trading\.venv\Scripts\Activate.ps1

# You should see:
(.venv) PS C:\Trading\day-trader-skill>

# Step 3 — Verify Python and Pandas
python --version
python -c "import pandas, numpy, yfinance; print('Environment ready')"

2. Enable automatic updates – one-time setup
Open PowerShell and execute:
cd C:\Trading\day-trader-skill

powershell.exe -NoProfile -ExecutionPolicy Bypass `
  -File nse-trader\scripts\Manage-NseTasks.ps1 `
  -Action install `
  -DailyTime "18:30" `
  -QuarterlyTime "19:00"


This registers two Windows tasks:
Scheduled task	Frequency
NSE-Swing-V1-Daily-Pipeline	Monday–Friday, 6:30 PM
NSE-Swing-V1-Quarterly-Fundamentals	Every 90 days, 7 PM

You don't need to repeat this installation every day.
3. Verify that automation is enabled
Run:
powershell.exe -NoProfile -ExecutionPolicy Bypass `
  -File nse-trader\scripts\Manage-NseTasks.ps1 `
  -Action status


This displays the scheduled task registration and latest job status.

You can also check the Dashboard's Automation & Job Status section.
4. Can you update manually?
Yes. Your dashboard has a Run Daily Scan button.

Use it whenever you want to trigger the workflow manually.

You can also run:
powershell.exe -NoProfile -ExecutionPolicy Bypass `
  -File nse-trader\scripts\Manage-NseTasks.ps1 `
  -Action run-daily


cd C:\Trading\day-trader-skill
.\nse-trader\scripts\Start-Dashboard.ps1