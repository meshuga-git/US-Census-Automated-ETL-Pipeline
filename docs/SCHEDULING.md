# Scheduling

Use the noninteractive `job` command for recurring acquisition, publication, and
source reconstruction audit. Schedules belong to the client and run on the
client's computer. The application does not require a hosted service. Setup,
acceptance, and the menu do not create or modify an operating-system schedule.

Choose the schedule, account, time zone, selected releases, and output directory
before registering a task. No schedule was registered as part of this delivery.
The examples use 09:00 only to show the syntax; replace it with your chosen time.

## Verify a manual job first

Use the project's private Python and the same account and environment that the
scheduler will use. On Windows:

```powershell
.\.venv\Scripts\python.exe -m census_etl validate --config config.local.toml
.\.venv\Scripts\python.exe -m census_etl job --config config.local.toml --refresh
.\.venv\Scripts\python.exe -m census_etl status --output output
```

On Linux or macOS:

```sh
.venv/bin/python -m census_etl validate --config config.local.toml
sh deployment/run-job.sh config.local.toml --refresh
.venv/bin/python -m census_etl status --output output
```

Replace `output` if the configuration uses another output path. Supply the
configured key environment variable, normally `CENSUS_API_KEY`, when the
configuration includes API datasets. The job never prompts for a key. Bulk-only
acquisition does not need an API key.

Use `--refresh` for scheduled checks for revisions. Without it, a job reuses
cached statistical responses according to normal ETL behavior. A fixed `years`
list remains fixed. To discover later releases, deliberately select `latest` or
`all` as described in [Configuration](CONFIGURATION.md); review how the changed
selection affects the current snapshot.

## Preview a Windows task

The helper requires Windows PowerShell 5.1 or newer and the Windows
`ScheduledTasks` module. Open PowerShell in the extracted M3 directory and run:

```powershell
.\deployment\schedule-windows.ps1 -ProjectRoot 'C:\Users\YourName\Documents\CensusETL M3' -ConfigPath 'config.local.toml' -TaskName CensusETL -At 09:00 -Refresh
```

Without `-Register`, the helper prints a JSON plan and changes no scheduled
tasks. Review the executable, quoted configuration path, working directory,
account, local time, interval, refresh argument, and settings. The project and
configuration must exist so that the preview uses concrete paths. The helper
quotes paths to support spaces and Unicode; verify the intended path on the
target Windows computer. It rejects percent signs, quotation marks, and line
breaks in paths to avoid expansion or argument ambiguity.

The task runs the private Python executable directly. It does not start a
command shell or interactive menu. Its parameters are:

| Parameter | Purpose |
| --- | --- |
| `-ProjectRoot` | Extracted project directory. Defaults to the helper's parent directory. |
| `-ConfigPath` | Configuration file, absolute or relative to the project root. |
| `-TaskName` | New task name of up to 80 characters, starting with a letter or digit. Other characters can be letters, digits, periods, underscores, or hyphens. |
| `-At` | Required `HH:mm` time in the target computer's local time zone. |
| `-DaysInterval` | Days between runs, from 1 to 365. Defaults to 1. |
| `-Refresh` | Adds `--refresh` to the job command. |
| `-Register` | Creates the reviewed task. Omit this switch for a preview. |

## Register and verify the Windows task

After reviewing the preview, run the same command with `-Register`:

```powershell
.\deployment\schedule-windows.ps1 -ProjectRoot 'C:\Users\YourName\Documents\CensusETL M3' -ConfigPath 'config.local.toml' -TaskName CensusETL -At 09:00 -Refresh -Register
```

The helper refuses an existing task name. It does not replace or start a task.
To change a schedule, review and disable the old task in Task Scheduler, then
choose a new name or deliberately remove the old task before registering its
replacement. The application does not need administrator privileges for its own
files; local policy may limit the user's right to register scheduled tasks.

The template uses the current interactive account with limited privileges. That
account must be logged on for the task to run. It does not store an account
password. Running while logged off or under a service account requires a
separately reviewed account and credential setup on the target computer.

Provide the API key to the task's environment under the variable named in the
configuration. A value set with `$env:CENSUS_API_KEY` in one terminal applies to
that process and its children; do not assume Task Scheduler inherits it. Use
the client's approved user-environment or credential mechanism, and verify a
task started by Task Scheduler itself. Keys must not appear in task arguments,
task descriptions, source code, configuration files, logs, or Git.

The helper configures `IgnoreNew` for overlapping task instances and allows a
missed run to start when available. It sets no scheduler execution time limit
(`PT0S`), so a long historical download is not terminated merely for reaching a
scheduler duration. Monitor jobs and stop an unresponsive process deliberately.
The application's writer lock still rejects other writers against the same
output directory. The task uses ordinary power settings; availability and
battery policy can delay runs. Review these settings on the target computer.

In Task Scheduler, inspect the task's Actions and Triggers, choose **Run** once,
and review its history and last result. Then inspect the application's saved
job report and run `status`. A successful registration alone does not establish
that the scheduled environment can access the API or write the selected output.

This template does not redirect console output. If the task fails before writing
a job report, run the preview's executable and arguments in a terminal under the
same account to read the configuration, path, or permission error. Configure
separate console-log capture if the client needs those early errors retained
automatically.

The template was written against Microsoft's
[task action](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/new-scheduledtaskaction),
[trigger](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/new-scheduledtasktrigger),
[principal](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/new-scheduledtaskprincipal),
[settings](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/new-scheduledtasksettingsset),
[registration](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/register-scheduledtask),
and [execution time limit](https://learn.microsoft.com/en-us/windows/win32/taskschd/tasksettings-executiontimelimit)
documentation. Refer to the release test report for platform execution evidence;
the presence of this template is not a claim that Windows was available during
development verification.

## Prepare a POSIX cron entry

`deployment/run-job.sh` locates the project from its own path, switches to that
directory, and uses `.venv/bin/python`. It forwards the job's exit status and
remaining command-line arguments. Invoke it with `/bin/sh` when file execute
permissions have not survived ZIP extraction.

Cron normally supplies a limited environment and does not load your interactive
shell's setup. Arrange the configured API key through your own environment
loader or local credential mechanism. For a standalone local option, create an
account-owned shell environment file outside the repository, for example
`/home/yourname/.config/census-etl/environment.sh`. Add an `export` assignment for
the variable named by `key_env`, using the activated key. Restrict that directory
to the account and the file
to mode `600`; never commit the file or put the key in the crontab. This file is
local credential storage, not part of the deliverable or its backup archive.
You can instead have the file obtain the value from your existing credential
store. Do not print the value while diagnosing a job.

Create an existing writable log directory, then prepare this entry in a text
file for review. The example assumes ordinary Linux paths without percent signs,
line breaks, or single quotes. Replace every path and the time before installing
it:

```cron
0 9 * * * /bin/sh -ec '. "/home/yourname/.config/census-etl/environment.sh"; exec /bin/sh "/home/yourname/CensusETL M3/deployment/run-job.sh" "/home/yourname/CensusETL M3/config.local.toml" --refresh' >> "/home/yourname/census-logs/scheduler.log" 2>&1
```

For a bulk-only configuration that needs no API key, use:

```cron
0 9 * * * /bin/sh "/home/yourname/CensusETL M3/deployment/run-job.sh" "/home/yourname/CensusETL M3/config.local.toml" --refresh >> "/home/yourname/census-logs/scheduler.log" 2>&1
```

Run the selected command manually under the intended account before editing its
crontab. Use `crontab -l` to inspect existing entries and `crontab -e` to add the
reviewed line without replacing unrelated jobs. Keep a copy of the previous
crontab. Installing a crontab is an explicit client action; no delivery command
installs one. The example uses the cron host's schedule time zone. Verify your
cron implementation's time-zone and daylight-saving behavior before relying on
a specific wall-clock time.

Do not paste arbitrary path names into this sample without adapting its shell
and cron escaping. In particular, cron interprets an unescaped `%` specially
even within the command field. See the operating system's `crontab` manual; the
[Oracle crontab reference](https://docs.oracle.com/cd/E19082-01/819-2239/6n4hsf6gt/index.html)
documents the default environment and percent-sign handling. macOS users can
run the wrapper from a client-managed launchd job instead; this release does not
install or test a launchd configuration.

## Monitor and maintain the schedule

Keep the process exit status, scheduler history, and application reports. A
passed job returns zero; failures return nonzero. Job reports are written under
the configured `output/jobs/` directory, with `jobs/latest.json` identifying the
latest completed report. A startup or configuration failure can precede that
report, so retain standard error as well.

If acquisition or transformation fails, the previous current generation remains.
If the audit fails after publication, the job fails but the newly published
generation is not rolled back automatically. Review its evidence before allowing
downstream use; [Maintenance](MAINTENANCE.md) describes recovery to a new folder.

Set log rotation and backup retention according to the client's storage policy.
M3 does not prune reports, raw objects, or historical generations automatically.
Before an upgrade, disable the old schedule, wait for any writer to finish,
create a verified backup, and follow [Maintenance](MAINTENANCE.md). Recreate the
private environment and review all scheduler paths after moving the project.
