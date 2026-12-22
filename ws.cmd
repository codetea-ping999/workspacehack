:: ws.cmd - run `ws` on Windows without installing:  .\ws.cmd status
@echo off
setlocal
set PYTHONUTF8=1
where py >nul 2>nul
if not errorlevel 1 (
  py -3 -m ws %*
) else (
  python -m ws %*
)
exit /b %errorlevel%
