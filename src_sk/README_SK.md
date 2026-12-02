# UnityAutoTranslateSlovak+Fonts (`src_sk/`)

Čistý, modulárny Python nástroj v slovenčine na bezpečnú extrakciu, validáciu a spätný import herných prekladov pre Unity hry (vrátane **Unity 6 / SerializedFile v22** a **UnityFS `.bundle`**), s voliteľnými modulmi pre SK+CZ diakritiku a automatické dopĺňanie slovenských aj českých glyfov do fontov.

## Rýchle spustenie cez `.bat` súbory (pre komunitu)

- `0_INSTALACIA_KNIZNIC.bat` – jednorazovo nainštaluje `fonttools`, `pillow` a `lz4` pre TTF/bitmapové fonty a rýchle bundle archívy.
- `1_SPUSTIT_PREKLADAC_AUTO.bat` – **1. beh** vyextrahuje `original.txt` + `preklad.txt`; **2. beh** zvaliduje, zazálohuje do `Backup/` a naimportuje preklad do hry.
- `2_SKONTROLOVAT_PREKLAD.bat` – skontroluje 1:1 počet riadkov, `{premenné}`, `<RichText>` značky a SK/CZ kódovanie.
- `3_UPRAVIT_FONTY_SK_CZ.bat` – menu pre herné fonty; pri každej úprave fontov **vždy súčasne pridáva všetky slovenské aj české znaky (`ľščťžýáíéóäúôňďŕĺ` + `ěůř` + veľké = 40 písmen) aj diakritické znamienka (`´, ˇ, ˆ, ¨, ˚`)**.
- `4_OBNOVIT_ZALOHU_ORIGINALU.bat` – obnoví pôvodné anglické súbory zo zálohy `Backup/`.
- `5_NAHRADIT_FONTY.bat` – univerzálna náhrada všetkých typov Unity fontov (voľby `1`–`11`):
  - `1`–`4`: výmena neúplných TTF fontov za `Roboto` / `Roboto Condensed` / `Roboto Mono` (40/40 SK+CZ) + obnova.
  - `5`–`8`: statické `TMP_FontAsset` fonty – pridanie globálneho SK+CZ fallbacku do `TMP Settings` alebo prepnutie statického SDF na `Dynamic` / `DynamicOS` (`Arial`) + obnova.
  - `9`–`11`: bitmapové a atlasové fonty (`BMFont` `.fnt`+`.png` / Unity `TextAsset`+`Texture2D` aj Unity Legacy Bitmap `Font` `ClassID 128` s `m_CharacterRects`) – vygeneruje nový SK+CZ `Roboto` atlas cez `Pillow` + obnova.

## Spustenie cez príkazový riadok (`python src_sk/prekladac_unity_sk.py`)

```powershell
# Prehľad lokalizovateľných objektov:
python src_sk/prekladac_unity_sk.py --rezim analyzuj --priecinok-hry "Cesta\Ku\Hre_Data"

# Automatický 1. beh (extrakcia) / 2. beh (import):
python src_sk/prekladac_unity_sk.py --pracovny-priecinok ".\projekt_sk" --priecinok-hry "Cesta\Ku\Hre_Data"

# Kontrola prekladu a diakritiky:
python src_sk/prekladac_unity_sk.py --rezim skontroluj --pracovny-priecinok ".\projekt_sk" --kontrola-diakritiky

# Jednokrokové doplnenie SK + CZ znakov a diakritiky do fontov + import do hry:
python src_sk/prekladac_unity_sk.py --rezim fonty-sk-cz --pracovny-priecinok ".\projekt_sk" --priecinok-hry "Cesta\Ku\Hre_Data"

# Plán a náhrada fontov štandardným Roboto / Roboto Mono (originály sa neupravujú):
python src_sk/prekladac_unity_sk.py --rezim fonty-nahrad --len-analyza --pracovny-priecinok ".\projekt_sk" --priecinok-hry "Cesta\Ku\Hre_Data"
python src_sk/prekladac_unity_sk.py --rezim fonty-nahrad --pracovny-priecinok ".\projekt_sk" --priecinok-hry "Cesta\Ku\Hre_Data"

# Obnovenie pôvodných fontov zo zálohy (preklad textov zostane zachovaný):
python src_sk/prekladac_unity_sk.py --rezim fonty-nahrad-obnov --pracovny-priecinok ".\projekt_sk"

# Globálny SK+CZ záložný font pre statické TMP SDF fonty (TMP Settings) a prepnutie Static -> DynamicOS:
python src_sk/prekladac_unity_sk.py --rezim sdf-fallback-analyza --priecinok-hry "Cesta\Ku\Hre_Data"
python src_sk/prekladac_unity_sk.py --rezim sdf-fallback-pridaj --pracovny-priecinok ".\projekt_sk" --priecinok-hry "Cesta\Ku\Hre_Data"
python src_sk/prekladac_unity_sk.py --rezim sdf-prepnuti-dynamic --sdf-rezim dynamic_os --os-font Arial --pridat-do-tmp-settings --pracovny-priecinok ".\projekt_sk" --priecinok-hry "Cesta\Ku\Hre_Data"
python src_sk/prekladac_unity_sk.py --rezim sdf-prepnuti-obnov --pracovny-priecinok ".\projekt_sk"

# Bitmapové a BMFont atlasové fonty (analýza, náhrada SK+CZ atlasom cez Pillow, obnova):
python src_sk/prekladac_unity_sk.py --rezim bitmap-analyza --priecinok-hry "Cesta\Ku\Hre_Data"
python src_sk/prekladac_unity_sk.py --rezim bitmap-nahrad --pracovny-priecinok ".\projekt_sk" --priecinok-hry "Cesta\Ku\Hre_Data"
python src_sk/prekladac_unity_sk.py --rezim bitmap-obnov --pracovny-priecinok ".\projekt_sk"
```
