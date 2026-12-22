$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Wizard = Join-Path $ScriptDir "install_wizard.py"

$Python = $env:PYTHON
if (-not $Python) {
  $Candidates = @("py", "python", "python3")
  foreach ($Candidate in $Candidates) {
    $Command = Get-Command $Candidate -ErrorAction SilentlyContinue
    if ($Command) {
      $Python = $Candidate
      break
    }
  }
}

if (-not $Python) {
  Write-Error "Python is required. Install Python 3, then rerun this installer."
  exit 127
}

if ($Python -eq "py") {
  & $Python -3 $Wizard @args
} else {
  & $Python $Wizard @args
}
exit $LASTEXITCODE
