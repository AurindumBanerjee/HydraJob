# Running HydraJob on a schedule (Windows)

Two scripts do the daily work. Both are plain PowerShell and are safe to run by hand first.

| Script | What it does | Output |
|---|---|---|
| `scripts\refresh.ps1` | Scans every active source, scores jobs first seen since the last refresh, writes a markdown digest | `digests\YYYY-MM-DD.md` |
| `scripts\backup.ps1` | `pg_dump` of the database, taken inside the postgres container | `backups\hydrajob-YYYYMMDD-HHmm.dump` |

`digests\` and `backups\` are gitignored. They hold personal data.

## Try them by hand

```powershell
cd D:\MyStuff\GitHub\HydraJob
.\scripts\refresh.ps1                       # new jobs since the last refresh
.\scripts\refresh.ps1 -Since 2026-12-01     # look-back, does not move "last refresh"
.\scripts\refresh.ps1 -All                  # every active job, look-back too
.\scripts\backup.ps1 -Keep 14               # keep the newest 14 dumps, move older ones to backups\old
```

`refresh.ps1` starts postgres and the backend if they are not running and stops them again when it
finishes. If you already have the stack up, it leaves it up. A full refresh of all sources takes
a while (big boards such as Amazon and Datadog take minutes each), so give it a long time limit.

A scheduled run only needs to see that Docker Desktop is running. Set Docker Desktop to start at
login (Settings, General, "Start Docker Desktop when you sign in").

### Company notes in the digest

To link the digest to your per-company notes folders (Capgemini, HCLTech, ICICI, LPL Finance,
Sirius, ...), set the folder once:

```powershell
setx HYDRAJOB_NOTES_DIR "D:\MyStuff\College\.7thSemester\Placement\Companies"
```

A company in the digest gets a link when a folder name matches its name.

### What "new" means

- The refresh remembers when it last finished (`last_refresh_at` on the profile).
- The next default run reports jobs first seen after that moment. The very first run reports everything.
- The Jobs page marks jobs found by the latest refresh with `NEW`, and has a
  "New since last refresh" filter.
- `-Since` and `-All` are look-backs. They never move the marker.
- A run where every source failed does not move the marker either, so a day with no network does not
  hide anything.

## Scheduling with Task Scheduler

Register once, from an ordinary (non-admin) PowerShell window. These run only while you are logged
in, which is what you want because Docker Desktop runs in your session.

```powershell
$repo = 'D:\MyStuff\GitHub\HydraJob'
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopIfGoingOnBatteries `
    -AllowStartIfOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 3) -MultipleInstances IgnoreNew

# Daily refresh at 08:30. -StartWhenAvailable runs it at the next login if the laptop was off.
$refresh = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$repo\scripts\refresh.ps1`"" `
    -WorkingDirectory $repo
Register-ScheduledTask -TaskName 'HydraJob refresh' -Settings $settings `
    -Action $refresh -Trigger (New-ScheduledTaskTrigger -Daily -At 8:30am)

# Weekly backup, Sunday 09:30.
$backup = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$repo\scripts\backup.ps1`" -Keep 14" `
    -WorkingDirectory $repo
Register-ScheduledTask -TaskName 'HydraJob backup' -Settings $settings `
    -Action $backup -Trigger (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At 9:30am)
```

Backups need postgres up. If you only run the stack for refreshes, schedule the backup a few minutes
after the refresh instead, or run `docker compose up -d postgres` first.

Check, run and remove:

```powershell
Get-ScheduledTask -TaskName 'HydraJob*' | Get-ScheduledTaskInfo
Start-ScheduledTask -TaskName 'HydraJob refresh'
Unregister-ScheduledTask -TaskName 'HydraJob refresh' -Confirm:$false
```

## Good manners built in

- Sites are fetched through the polite client: robots.txt is obeyed, there is a per-site delay, and
  429 or 5xx answers make the scan skip that site (see `docs\sources.md`).
- `refresh.ps1` limits itself to 2 threads and skips the run if
  `D:\MyStuff\GitHub\.heavy-job.lock` is held by another job less than an hour old. While it runs it
  holds that lock itself, and releases it at the end, also on failure.
- Schedule at most one refresh a day. Sources change slowly, and more runs only add load.

## Restore a backup

```powershell
docker compose up -d postgres
docker compose cp backups\hydrajob-20261206-0930.dump postgres:/tmp/restore.dump
docker compose exec postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists /tmp/restore.dump'
docker compose exec postgres rm -f /tmp/restore.dump
```

Restoring replaces the current data, so take a fresh backup first if you are unsure.
