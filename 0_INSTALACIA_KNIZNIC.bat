@echo off
chcp 65001 >nul
setlocal EnableExtensions
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0"

echo ============================================================================
echo   UnityAutoTranslateSlovak+Fonts - Inštalácia doplnkových Python knižníc
echo ============================================================================
echo.

call :NAJDI_PYTHON
if errorlevel 1 goto :KONIEC_CHYBA

echo [INFO] Používam Python: %PY_CMD%
%PY_CMD% --version
echo.
echo [INFO] Inštalujem odporúčané knižnice 'fonttools' (TTF fonty), 'pillow' (bitmapové atlasy) a 'lz4' (rýchle bundle)...
%PY_CMD% -m pip install --upgrade fonttools pillow lz4
if errorlevel 1 (
    echo.
    echo [CHYBA] Inštalácia knižníc zlyhala. Skontrolujte pripojenie na internet.
    goto :KONIEC_CHYBA
)

echo.
echo [HOTOVO] Všetky doplnkové knižnice sú pripravené!
if /i "%~1"=="--bez-pauzy" exit /b 0
pause
exit /b 0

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
echo [CHYBA] V systéme nebol nájdený Python 3.11 alebo novší!
echo Stiahnite a nainštalujte Python z https://www.python.org/downloads/
echo (pri inštalácii zaškrtnite políčko "Add Python to PATH").
exit /b 1

:KONIEC_CHYBA
if /i "%~1"=="--bez-pauzy" exit /b 1
pause
exit /b 1
