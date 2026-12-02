@echo off
chcp 65001 >nul
setlocal EnableExtensions
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"
cd /d "%ROOT_DIR%"

echo ============================================================================
echo   UnityAutoTranslateSlovak+Fonts - Automatický režim (Extrakcia / Import)
echo ============================================================================
echo   1. beh (ak chýbajú TXT súbory)  : Vyextrahuje original.txt a preklad.txt
echo   2. beh (ak existuje preklad.txt): Skontroluje, zálohuje a naimportuje do hry
echo ============================================================================
echo.

call :NAJDI_PYTHON
if errorlevel 1 goto :KONIEC_CHYBA

if exist "%~1\" (
    %PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim auto --pracovny-priecinok "%ROOT_DIR%" --priecinok-hry "%~1"
) else (
    %PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim auto --pracovny-priecinok "%ROOT_DIR%" %*
)
set "EXIT_CODE=%ERRORLEVEL%"

echo.
if /i "%~1"=="--bez-pauzy" exit /b %EXIT_CODE%
for %%A in (%*) do if /i "%%~A"=="--neinteraktivne" exit /b %EXIT_CODE%
pause
exit /b %EXIT_CODE%

:NAJDI_PYTHON
where python >nul 2>nul
if not errorlevel 1 (
    set "PY_CMD=python"
    exit /b 0
)
where py >nul 2>nul
if not errorlevel 1 (
    set "PY_CMD=py -3"
    exit /b 0
)
echo [CHYBA] V systéme nebol nájdený Python 3.11+! Nainštalujte ho z https://www.python.org/downloads/
exit /b 1

:KONIEC_CHYBA
pause
exit /b 1
