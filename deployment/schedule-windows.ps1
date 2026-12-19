#requires -Version 5.1
<#
.SYNOPSIS
Previews or registers a client-owned daily CensusETL task.
.DESCRIPTION
The default operation prints the task definition as JSON and changes no tasks.
Use -Register explicitly to create a new task after reviewing that definition.
Existing task names are refused. The task uses the current interactive user,
normal privileges, an explicit working directory, and the private Python.
API keys must already be available to that user's scheduled process through
the environment variable named in the configuration. No credential is stored
in the task arguments. This helper does not run the job during registration.
.PARAMETER ProjectRoot
Extracted project directory. The default is this script's parent directory.
.PARAMETER ConfigPath
Configuration path. A relative path is resolved from ProjectRoot.
.PARAMETER TaskName
New task name of up to 80 characters, starting with a letter or digit and using
letters, digits, periods, underscores, or hyphens.
.PARAMETER At
Required daily time in HH:mm format, interpreted in this computer's local time.
.PARAMETER DaysInterval
Number of days between runs. The default is one day.
.PARAMETER Refresh
Passes --refresh to request current source bytes instead of cached responses.
.PARAMETER Register
Registers the reviewed task. Without this switch, only the definition is shown.
.EXAMPLE
.\deployment\schedule-windows.ps1 -ConfigPath config.local.toml -TaskName CensusETL -At 09:00 -Refresh
.EXAMPLE
.\deployment\schedule-windows.ps1 -ConfigPath config.local.toml -TaskName CensusETL -At 09:00 -Refresh -Register
#>
[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$ConfigPath = 'config.local.toml',
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$')]
    [string]$TaskName = 'CensusETL',
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^([01][0-9]|2[0-3]):[0-5][0-9]$')]
    [string]$At,
    [ValidateRange(1, 365)]
    [int]$DaysInterval = 1,
    [switch]$Refresh,
    [switch]$Register
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

try {
    $projectItem = Get-Item -LiteralPath $ProjectRoot
    if (-not $projectItem.PSIsContainer -or $projectItem.PSProvider.Name -ne 'FileSystem') {
        throw 'ProjectRoot must be a local project directory.'
    }
    $projectPath = $projectItem.FullName
    if (-not [System.IO.Path]::IsPathRooted($ConfigPath)) {
        $ConfigPath = Join-Path -Path $projectPath -ChildPath $ConfigPath
    }
    $configItem = Get-Item -LiteralPath $ConfigPath
    if ($configItem.PSIsContainer -or $configItem.PSProvider.Name -ne 'FileSystem') {
        throw 'ConfigPath must be a configuration file.'
    }
    $configFullPath = $configItem.FullName
    $pythonPath = Join-Path -Path $projectPath -ChildPath '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
        throw 'The private Python environment is missing. Run SETUP-WINDOWS.bat first.'
    }
    foreach ($value in @($projectPath, $configFullPath, $pythonPath)) {
        if ($value -match '[%"\r\n]') {
            throw 'Scheduler paths must not contain percent signs, quotes, or line breaks.'
        }
    }
    $arguments = '-m census_etl job --config "' + $configFullPath + '"'
    if ($Refresh) {
        $arguments += ' --refresh'
    }
    $account = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    $plan = [ordered]@{
        status = $(if ($Register) { 'registration_requested' } else { 'preview' })
        task_name = $TaskName
        executable = $pythonPath
        arguments = $arguments
        working_directory = $projectPath
        local_time = $At
        days_interval = $DaysInterval
        user = $account
        logon_type = 'Interactive'
        run_level = 'Limited'
        multiple_instances = 'IgnoreNew'
        start_when_available = $true
        execution_time_limit = 'PT0S'
        credentials_in_arguments = $false
    }
    $plan | ConvertTo-Json -Depth 4
    if (-not $Register) {
        Write-Host 'Preview only. No scheduled task was created or changed.'
        exit 0
    }
    if (Get-ScheduledTask -TaskName $TaskName -TaskPath '\' -ErrorAction SilentlyContinue) {
        throw 'That task name already exists. Review it in Task Scheduler and choose a new name.'
    }
    $action = New-ScheduledTaskAction -Execute $pythonPath -Argument $arguments -WorkingDirectory $projectPath
    $time = [DateTime]::ParseExact($At, 'HH:mm', [Globalization.CultureInfo]::InvariantCulture)
    $trigger = New-ScheduledTaskTrigger -Daily -DaysInterval $DaysInterval -At $time
    $principal = New-ScheduledTaskPrincipal -UserId $account -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)
    Register-ScheduledTask -TaskName $TaskName -TaskPath '\' -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'CensusETL acquisition, publication, and source audit using client-controlled configuration.' | Out-Null
    Write-Host ('Registered ' + $TaskName + '. The job has not been started by this helper.')
    exit 0
}
catch {
    Write-Error ('Task setup failed: ' + $_.Exception.Message) -ErrorAction Continue
    exit 1
}
