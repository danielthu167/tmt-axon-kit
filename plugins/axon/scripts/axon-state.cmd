: << 'CMDBLOCK'
@echo off
REM Cross-platform AXON state CLI wrapper.
REM Windows cmd.exe runs this block; Unix shells run the section below it.
set "AXON_DIR=%~dp0"
set "PYTHONUTF8=1"

where py >nul 2>nul
if not errorlevel 1 goto run_py
where python >nul 2>nul
if not errorlevel 1 goto run_python
where python3 >nul 2>nul
if not errorlevel 1 goto run_python3

echo axon-state: no Python interpreter found (tried py, python, python3) >&2
exit /b 9

:run_py
py -3 "%AXON_DIR%task_state.py" %*
exit /b %ERRORLEVEL%

:run_python
python "%AXON_DIR%task_state.py" %*
exit /b %ERRORLEVEL%

:run_python3
python3 "%AXON_DIR%task_state.py" %*
exit /b %ERRORLEVEL%
CMDBLOCK

# Unix: resolve python3 first, then python, and preserve the CLI exit code.
AXON_DIR="$(cd "$(dirname "$0")" && pwd)"
export PYTHONUTF8=1
if command -v python3 >/dev/null 2>&1; then
  exec python3 "${AXON_DIR}/task_state.py" "$@"
elif command -v python >/dev/null 2>&1; then
  exec python "${AXON_DIR}/task_state.py" "$@"
fi
echo "axon-state: no Python interpreter found (tried python3, python)" >&2
exit 9
