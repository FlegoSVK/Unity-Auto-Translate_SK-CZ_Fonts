@echo off
chcp 65001 >nul
setlocal EnableExtensions
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"
cd /d "%ROOT_DIR%"

echo ============================================================================
echo   UnityAutoTranslateSlovak+Fonts - Kontrola prekladu a SK/CZ diakritiky
echo ============================================================================
echo.

call :NAJDI_PYTHON
if errorlevel 1 goto :KONIEC_CHYBA

%PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim skontroluj --pracovny-priecinok "%ROOT_DIR%" --kontrola-diakritiky %*
set "EXIT_CODE=%ERRORLEVEL%"

echo.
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
echo [CHYBA] V systéme nebol nájdený Python 3.11+!
exit /b 1

:KONIEC_CHYBA
pause
exit /b 1
