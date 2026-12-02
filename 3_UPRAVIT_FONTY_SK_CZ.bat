@echo off
chcp 65001 >nul
setlocal EnableExtensions
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"
cd /d "%ROOT_DIR%"

echo ============================================================================
echo   UnityAutoTranslateSlovak+Fonts - Správa a úprava herných fontov (SK + CZ)
echo   (Pri úprave fontov sa VŽDY pridávajú slovenské AJ české znaky a diakritika)
echo ============================================================================
echo.

call :NAJDI_PYTHON
if errorlevel 1 goto :KONIEC_CHYBA

if not "%~1"=="" (
    set "VOLBA=%~1"
    goto :SPRACUJ_VOLBU
)

echo   Vyberte požadovanú akciu pre fonty hry:
echo     [1] AUTOMATICKY DOPLNIŤ SK + CZ ZNAKY A DIAKRITIKU A NAIMPORTOVAŤ DO HRY (Odporúčané)
echo     [2] IBA ANALÝZA FONTOV HRY (zistí stav SK+CZ diakritiky bez zmeny súborov)
echo     [3] EXPORTOVAŤ FONTY SO SK + CZ DIAKRITIKOU DO 'fonty_export\' (na ručnú úpravu)
echo     [4] NAIMPORTOVAŤ UPRAVENÉ FONTY Z 'fonty_export\' SPÄŤ DO HRY (s kontrolou SK+CZ)
echo.
set /p "VOLBA=Vaša voľba [1-4]: "

:SPRACUJ_VOLBU
if "%VOLBA%"=="2" (
    %PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim fonty-analyza --pracovny-priecinok "%ROOT_DIR%"
    set "EXIT_CODE=%ERRORLEVEL%"
    goto :KONIEC
)

:: Pre úpravu fontov overíme dostupnosť fonttools (ak chýba, automaticky ho doinštalujeme)
%PY_CMD% -c "import fontTools" >nul 2>nul
if errorlevel 1 (
    echo [INFO] Knižnica 'fonttools' ešte nie je nainštalovaná - inštalujem automaticky...
    %PY_CMD% -m pip install fonttools lz4
    if errorlevel 1 (
        echo [CHYBA] Nepodarilo sa nainštalovať 'fonttools'. Spustite najprv 0_INSTALACIA_KNIZNIC.bat.
        goto :KONIEC_CHYBA
    )
)

if "%VOLBA%"=="1" (
    %PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim fonty-sk-cz --pracovny-priecinok "%ROOT_DIR%"
    set "EXIT_CODE=%ERRORLEVEL%"
    goto :KONIEC
)
if "%VOLBA%"=="3" (
    %PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim fonty-export --dopln-sk-cz-pri-exporte --pracovny-priecinok "%ROOT_DIR%"
    set "EXIT_CODE=%ERRORLEVEL%"
    goto :KONIEC
)
if "%VOLBA%"=="4" (
    %PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim fonty-import --pracovny-priecinok "%ROOT_DIR%"
    set "EXIT_CODE=%ERRORLEVEL%"
    goto :KONIEC
)

echo [CHYBA] Neplatná voľba '%VOLBA%'. Zadajte číslo 1 až 4.
set "EXIT_CODE=1"

:KONIEC
echo.
if /i "%~2"=="--bez-pauzy" exit /b %EXIT_CODE%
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
if /i "%~2"=="--bez-pauzy" exit /b 1
pause
exit /b 1
