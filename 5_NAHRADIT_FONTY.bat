@echo off
chcp 65001 >nul
setlocal EnableExtensions
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"
cd /d "%ROOT_DIR%"

echo ============================================================================
echo   UnityAutoTranslateSlovak+Fonts - Univerzálna náhrada a oprava fontov
echo   (Pôvodné súbory ostávajú bezpečne zálohované v Backup\)
echo ============================================================================
echo.

call :NAJDI_PYTHON
if errorlevel 1 goto :KONIEC_CHYBA

if not "%~1"=="" (
    set "VOLBA=%~1"
    goto :SPRACUJ_VOLBU
)

echo   --- TTF / OTF fonty (Roboto / Roboto Mono, 40/40 SK+CZ) ---
echo     [1]  AUTOMATICKY NAHRADIŤ NEÚPLNÉ TTF FONTY ROBOTO / ROBOTO MONO
echo     [2]  IBA ZOBRAZIŤ PLÁN NÁHRADY A VYTVORIŤ 'mapovanie_fontov.json'
echo     [3]  NAHRADIŤ VŠETKY TTF FONTY HRY ROBOTO / ROBOTO MONO
echo     [4]  OBNOVIŤ PÔVODNÉ TTF FONTY ZO ZÁLOHY 'Backup\'
echo.
echo   --- Statické TextMeshPro SDF fonty ---
echo     [5]  PRIDAŤ SK+CZ ZÁLOŽNÝ FONT DO 'TMP Settings' (Dynamic fallback)
echo     [6]  OBNOVIŤ PÔVODNÉ 'TMP Settings' (zrušiť SDF fallback)
echo     [7]  PREPNÚŤ STATICKÝ TMP SDF NA DYNAMIC / DYNAMIC OS (Arial SK+CZ)
echo     [8]  OBNOVIŤ PREPUNTÉ STATICKÉ TMP SDF FONTY ZO ZÁLOHY 'Backup\'
echo.
echo   --- Bitmapové a predbakené atlasové fonty (BMFont .fnt / Unity Font) ---
echo     [9]  NAHRADIŤ BITMAPOVÉ / BMFONT ATLASY NOVÝM ROBOTO SK+CZ ATLASOM
echo     [10] OBNOVIŤ PÔVODNÉ BITMAPOVÉ FONTY ZO ZÁLOHY 'Backup\'
echo     [11] IBA ANALÝZA BITMAPOVÝCH A BMFONT ATLASOV V HRE (bez zápisu)
echo.
set /p "VOLBA=Vaša voľba [1-11]: "

:SPRACUJ_VOLBU
if "%VOLBA%"=="4" (
    %PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim fonty-nahrad-obnov --pracovny-priecinok "%ROOT_DIR%"
    set "EXIT_CODE=%ERRORLEVEL%"
    goto :KONIEC
)
if "%VOLBA%"=="5" (
    %PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim sdf-fallback-pridaj --pracovny-priecinok "%ROOT_DIR%"
    set "EXIT_CODE=%ERRORLEVEL%"
    goto :KONIEC
)
if "%VOLBA%"=="6" (
    %PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim sdf-fallback-obnov --pracovny-priecinok "%ROOT_DIR%"
    set "EXIT_CODE=%ERRORLEVEL%"
    goto :KONIEC
)
if "%VOLBA%"=="7" (
    %PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim sdf-prepnuti-dynamic --pridat-do-tmp-settings --pracovny-priecinok "%ROOT_DIR%"
    set "EXIT_CODE=%ERRORLEVEL%"
    goto :KONIEC
)
if "%VOLBA%"=="8" (
    %PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim sdf-prepnuti-obnov --pracovny-priecinok "%ROOT_DIR%"
    set "EXIT_CODE=%ERRORLEVEL%"
    goto :KONIEC
)
if "%VOLBA%"=="10" (
    %PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim bitmap-obnov --pracovny-priecinok "%ROOT_DIR%"
    set "EXIT_CODE=%ERRORLEVEL%"
    goto :KONIEC
)

if "%VOLBA%"=="9" goto :OVER_PILLOW
if "%VOLBA%"=="11" goto :OVER_PILLOW
goto :OVER_FONTTOOLS

:OVER_PILLOW
%PY_CMD% -c "import PIL, fontTools" >nul 2>nul
if errorlevel 1 (
    echo [INFO] Inštalujem potrebné knižnice 'pillow' a 'fonttools'...
    %PY_CMD% -m pip install pillow fonttools lz4
    if errorlevel 1 (
        echo [CHYBA] Inštalácia zlyhala. Spustite 0_INSTALACIA_KNIZNIC.bat.
        goto :KONIEC_CHYBA
    )
)
if "%VOLBA%"=="9" (
    %PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim bitmap-nahrad --pracovny-priecinok "%ROOT_DIR%"
    set "EXIT_CODE=%ERRORLEVEL%"
    goto :KONIEC
)
if "%VOLBA%"=="11" (
    %PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim bitmap-analyza --pracovny-priecinok "%ROOT_DIR%"
    set "EXIT_CODE=%ERRORLEVEL%"
    goto :KONIEC
)

:OVER_FONTTOOLS
:: Pre analýzu aj výmenu TTF fontov overíme dostupnosť fonttools (ak chýba, automaticky ho doinštalujeme)
%PY_CMD% -c "import fontTools" >nul 2>nul
if errorlevel 1 (
    echo [INFO] Knižnica 'fonttools' ešte nie je nainštalovaná - inštalujem automaticky...
    %PY_CMD% -m pip install fonttools pillow lz4
    if errorlevel 1 (
        echo [CHYBA] Nepodarilo sa nainštalovať 'fonttools'. Spustite najprv 0_INSTALACIA_KNIZNIC.bat.
        goto :KONIEC_CHYBA
    )
)

if "%VOLBA%"=="1" (
    %PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim fonty-nahrad --pracovny-priecinok "%ROOT_DIR%"
    set "EXIT_CODE=%ERRORLEVEL%"
    goto :KONIEC
)
if "%VOLBA%"=="2" (
    %PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim fonty-nahrad --len-analyza --pracovny-priecinok "%ROOT_DIR%"
    set "EXIT_CODE=%ERRORLEVEL%"
    goto :KONIEC
)
if "%VOLBA%"=="3" (
    %PY_CMD% "%ROOT_DIR%\src_sk\prekladac_unity_sk.py" --rezim fonty-nahrad --nahrad-vsetky --pracovny-priecinok "%ROOT_DIR%"
    set "EXIT_CODE=%ERRORLEVEL%"
    goto :KONIEC
)

echo [CHYBA] Neplatná voľba '%VOLBA%'. Zadajte číslo 1 až 11.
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
