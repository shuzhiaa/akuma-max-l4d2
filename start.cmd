@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto use_python
py -3 -B -c "import sys,tkinter; sys.exit(sys.version_info[:2] < (3,11))" >nul 2>nul
if errorlevel 1 goto use_python
py -3 -B -m akuma_max %*
goto done
:use_python
where python >nul 2>nul
if errorlevel 1 goto missing
python -B -c "import sys,tkinter; sys.exit(sys.version_info[:2] < (3,11))" >nul 2>nul
if errorlevel 1 goto missing
python -B -m akuma_max %*
goto done
:missing
echo Python 3.11+ with Tcl/Tk is required. Install from python.org, or use the portable Windows build.
if "%~1"=="" pause
exit /b 1
:done
set "rc=%errorlevel%"
if not "%rc%"=="0" if "%~1"=="" pause
exit /b %rc%
