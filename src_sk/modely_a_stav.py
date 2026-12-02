"""Dátové modely, výnimky a stavový automat pre UnityAutoTranslateSlovak."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
import hashlib
import json
from pathlib import Path
from typing import Any

__all__ = [
    "KONFIGURACIA_SUBOR",
    "LEGACY_KONFIGURACIA_SUBOR",
    "LEGACY_ORIGINAL_SUBOR",
    "LEGACY_TRANSLATED_SUBOR",
    "ORIGINAL_SUBOR",
    "PREKLAD_SUBOR",
    "TRANSLATED_SUBOR",
    "ZALOHA_PRIECINOK",
    "ChybaPrekladaca",
    "KonfiguraciaPrekladu",
    "RezimBehu",
    "StavPracovnehoPriecinka",
    "ZaznamObjektu",
    "nacitaj_textove_riadky",
    "uloz_textove_riadky",
    "vypocitaj_sha256_suboru",
    "zisti_stav_priecinka",
]

# Štandardné názvy pracovných súborov (v slovenčine + podpora externého translated.txt a legacy názvov)
ORIGINAL_SUBOR = "original.txt"
PREKLAD_SUBOR = "preklad.txt"
TRANSLATED_SUBOR = "translated.txt"
KONFIGURACIA_SUBOR = "konfiguracia_prekladu.json"
ZALOHA_PRIECINOK = "Backup"

# Spätná kompatibilita s pôvodným nástrojom Universal By EmOo
LEGACY_ORIGINAL_SUBOR = "ORIGINAL.txt"
LEGACY_TRANSLATED_SUBOR = "TRANSLATED.txt"
LEGACY_KONFIGURACIA_SUBOR = "translation_config.json"


class ChybaPrekladaca(Exception):
    """Riadená chyba nástroja s prehľadným slovenským vysvetlením pre používateľa."""


class RezimBehu(StrEnum):
    """Rozhodnutie stavového automatu podľa prítomných súborov v pracovnom priečinku."""

    EXTRAKCIA_PRVY_BEH = "extrakcia_prvy_beh"
    REEXPORT_Z_KONFIGURACIE = "reexport_z_konfiguracie"
    IMPORT_DRUHY_BEH = "import_druhy_beh"
    NEKONZISTENTNY_STAV = "nekonzistentny_stav"


@dataclass(slots=True)
class ZaznamObjektu:
    """Konfigurácia jedného extrahovaného objektu (TextAsset, MonoBehaviour alebo textový súbor)."""

    relativna_cesta: str
    typ_kontajnera: str  # "unity_assets" | "unityfs_bundle" | "plain_text"
    typ_objektu: str  # "textasset" | "monobehaviour" | "plain_file"
    path_id: int
    meno_objektu: str
    format_obsahu: str  # "json" | "csv" | "tsv" | "xml" | "plain_lines" | "mono_strings"
    kodovanie: str = "utf-8"
    uzol_v_bundle: str = ""
    oddelovac_tabulky: str = ""
    koniec_riadkov: str = "\n"
    json_odsadenie: int | None = 2
    kluce_zaznamov: list[str] = field(default_factory=list)
    pocet_riadkov: int = 0


@dataclass(slots=True)
class KonfiguraciaPrekladu:
    """Hlavná konfigurácia projektu uložená v konfiguracia_prekladu.json."""

    verzia_formatu: int
    koren_dat_hry: str
    kodovanie_pracovnych_suborov: str
    original_sha256: str
    celkovy_pocet_riadkov: int
    objekty: list[ZaznamObjektu] = field(default_factory=list)
    poznamka: str = "Tento súbor slúži na bezpečný spätný import. Neupravujte poradie položiek."

    def uloz(self, cesta: Path) -> None:
        """Uloží konfiguráciu v čistom UTF-8 JSON formáte."""
        obsah = {
            "verzia_formatu": self.verzia_formatu,
            "koren_dat_hry": self.koren_dat_hry,
            "kodovanie_pracovnych_suborov": self.kodovanie_pracovnych_suborov,
            "original_sha256": self.original_sha256,
            "celkovy_pocet_riadkov": self.celkovy_pocet_riadkov,
            "poznamka": self.poznamka,
            "objekty": [asdict(obj) for obj in self.objekty],
        }
        cesta.write_text(json.dumps(obsah, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    @classmethod
    def nacitaj(cls, cesta: Path) -> KonfiguraciaPrekladu:
        """Načíta a zvaliduje štruktúru konfiguračného JSON súboru."""
        if not cesta.is_file():
            raise ChybaPrekladaca(f"Konfiguračný súbor neexistuje: {cesta}")
        try:
            surovy = json.loads(cesta.read_text(encoding="utf-8-sig"))
        except UnicodeDecodeError as exc:
            raise ChybaPrekladaca(f"Konfiguračný súbor '{cesta.name}' nemá platné UTF-8 kódovanie.") from exc
        except json.JSONDecodeError as exc:
            raise ChybaPrekladaca(f"Konfiguračný súbor '{cesta.name}' obsahuje neplatný JSON: {exc}") from exc

        if not isinstance(surovy, dict) or "objekty" not in surovy:
            raise ChybaPrekladaca(
                f"Súbor '{cesta.name}' nemá očakávanú štruktúru UnityAutoTranslateSlovak."
            )

        objekty: list[ZaznamObjektu] = []
        for polozka in surovy.get("objekty", []):
            if not isinstance(polozka, dict):
                raise ChybaPrekladaca("Neplatný záznam objektu v konfiguračnom súbore.")
            objekty.append(ZaznamObjektu(**_filtruj_polia_objektu(polozka)))

        return cls(
            verzia_formatu=int(surovy.get("verzia_formatu", 1)),
            koren_dat_hry=str(surovy.get("koren_dat_hry", "")),
            kodovanie_pracovnych_suborov=str(surovy.get("kodovanie_pracovnych_suborov", "utf-8")),
            original_sha256=str(surovy.get("original_sha256", "")),
            celkovy_pocet_riadkov=int(surovy.get("celkovy_pocet_riadkov", 0)),
            objekty=objekty,
            poznamka=str(surovy.get("poznamka", "")),
        )


def _filtruj_polia_objektu(polozka: dict[str, Any]) -> dict[str, Any]:
    povolene = {
        "relativna_cesta",
        "typ_kontajnera",
        "typ_objektu",
        "path_id",
        "meno_objektu",
        "format_obsahu",
        "kodovanie",
        "uzol_v_bundle",
        "oddelovac_tabulky",
        "koniec_riadkov",
        "json_odsadenie",
        "kluce_zaznamov",
        "pocet_riadkov",
    }
    return {k: v for k, v in polozka.items() if k in povolene}


@dataclass(slots=True)
class StavPracovnehoPriecinka:
    """Výsledok kontroly pracovného priečinka pred spustením 1. alebo 2. behu."""

    pracovny_priecinok: Path
    rezim: RezimBehu
    cesta_original: Path | None
    cesta_preklad: Path | None
    cesta_externy_translated: Path | None
    cesta_konfiguracia: Path | None
    sprava: str


def _najdi_existujuci_subor_presne(priecinok: Path, kandidati: tuple[str, ...]) -> Path | None:
    """Nájde súbor v priečinku (na Windows nerozlišuje veľkosť písmen pri Path.exists, preto kontroluje reálne mená)."""
    if not priecinok.is_dir():
        return None
    existujuce = {p.name: p for p in priecinok.iterdir() if p.is_file()}
    for meno in kandidati:
        if meno in existujuce:
            return existujuce[meno]
    existujuce_male = {p.name.lower(): p for p in existujuce.values()}
    for meno in kandidati:
        if meno.lower() in existujuce_male:
            return existujuce_male[meno.lower()]
    return None


def zisti_stav_priecinka(
    pracovny_priecinok: Path,
    preferovany_preklad: Path | None = None,
) -> StavPracovnehoPriecinka:
    """Vyhodnotí stav pracovného priečinka podľa pravidiel 1. a 2. behu."""
    priecinok = pracovny_priecinok.resolve()
    cesta_orig = _najdi_existujuci_subor_presne(priecinok, (ORIGINAL_SUBOR, LEGACY_ORIGINAL_SUBOR))
    cesta_preklad = _najdi_existujuci_subor_presne(priecinok, (PREKLAD_SUBOR,))
    cesta_ext = _najdi_existujuci_subor_presne(priecinok, (TRANSLATED_SUBOR, LEGACY_TRANSLATED_SUBOR))
    cesta_konfig = _najdi_existujuci_subor_presne(priecinok, (KONFIGURACIA_SUBOR,))

    if preferovany_preklad is not None:
        vybrany_preklad: Path | None = preferovany_preklad.resolve() if preferovany_preklad.is_file() else None
    elif cesta_preklad is not None and cesta_ext is not None:
        # Ak existujú oba (preklad.txt aj externý translated.txt), uprednostníme ten, ktorý sa líši od original.txt
        vybrany_preklad = _vyber_aktivny_preklad(cesta_orig, cesta_preklad, cesta_ext)
    else:
        vybrany_preklad = cesta_preklad or cesta_ext

    ma_orig = cesta_orig is not None
    ma_preklad = vybrany_preklad is not None
    ma_konfig = cesta_konfig is not None

    if not ma_orig and not ma_preklad and not ma_konfig:
        return StavPracovnehoPriecinka(
            pracovny_priecinok=priecinok,
            rezim=RezimBehu.EXTRAKCIA_PRVY_BEH,
            cesta_original=None,
            cesta_preklad=None,
            cesta_externy_translated=cesta_ext,
            cesta_konfiguracia=None,
            sprava="1. beh (Extrakcia): pracovné súbory zatiaľ neexistujú, spúšťam novú extrakciu.",
        )

    if not ma_orig and not ma_preklad and ma_konfig:
        return StavPracovnehoPriecinka(
            pracovny_priecinok=priecinok,
            rezim=RezimBehu.REEXPORT_Z_KONFIGURACIE,
            cesta_original=None,
            cesta_preklad=None,
            cesta_externy_translated=None,
            cesta_konfiguracia=cesta_konfig,
            sprava="Opätovná extrakcia: nájdený iba konfiguračný súbor, obnovujem original.txt a preklad.txt.",
        )

    if ma_orig and ma_preklad:
        if not ma_konfig:
            return StavPracovnehoPriecinka(
                pracovny_priecinok=priecinok,
                rezim=RezimBehu.NEKONZISTENTNY_STAV,
                cesta_original=cesta_orig,
                cesta_preklad=vybrany_preklad,
                cesta_externy_translated=cesta_ext,
                cesta_konfiguracia=None,
                sprava=(
                    f"Chýba konfiguračný súbor '{KONFIGURACIA_SUBOR}', bez ktorého nie je možné bezpečne "
                    "priradiť riadky k cieľovým herným objektom."
                ),
            )
        return StavPracovnehoPriecinka(
            pracovny_priecinok=priecinok,
            rezim=RezimBehu.IMPORT_DRUHY_BEH,
            cesta_original=cesta_orig,
            cesta_preklad=vybrany_preklad,
            cesta_externy_translated=cesta_ext,
            cesta_konfiguracia=cesta_konfig,
            sprava=f"2. beh (Validácia + Import): použije sa '{vybrany_preklad.name}' voči '{cesta_orig.name}'.",
        )

    chybajuci = f"'{PREKLAD_SUBOR}' (alebo '{TRANSLATED_SUBOR}')" if ma_orig else f"'{ORIGINAL_SUBOR}'"
    pritomny = cesta_orig.name if ma_orig and cesta_orig else (vybrany_preklad.name if vybrany_preklad else "")
    return StavPracovnehoPriecinka(
        pracovny_priecinok=priecinok,
        rezim=RezimBehu.NEKONZISTENTNY_STAV,
        cesta_original=cesta_orig,
        cesta_preklad=vybrany_preklad,
        cesta_externy_translated=cesta_ext,
        cesta_konfiguracia=cesta_konfig,
        sprava=(
            f"Nekonzistentný stav: nájdený iba súbor '{pritomny}', ale chýba {chybajuci}. "
            "Pre bezpečný import musia byť prítomné oba súbory súčasne."
        ),
    )


def _vyber_aktivny_preklad(cesta_orig: Path | None, cesta_preklad: Path, cesta_ext: Path) -> Path:
    """Ak existuje preklad.txt aj translated.txt, vyberie ten, ktorý obsahuje zmeny oproti original.txt."""
    if cesta_orig is None:
        return cesta_preklad
    try:
        orig_hash = vypocitaj_sha256_suboru(cesta_orig)
        preklad_hash = vypocitaj_sha256_suboru(cesta_preklad)
        ext_hash = vypocitaj_sha256_suboru(cesta_ext)
        if preklad_hash == orig_hash and ext_hash != orig_hash:
            return cesta_ext
    except OSError:
        pass
    return cesta_preklad


def vypocitaj_sha256_suboru(cesta: Path) -> str:
    """Vypočíta SHA-256 odtlačok súboru (normalizované konce riadkov CRLF -> LF pre textovú stabilitu)."""
    surove = cesta.read_bytes()
    # Odstránime prípadný UTF-8 BOM a normalizujeme CRLF na LF, aby uloženie v Poznámkovom bloku nezmenilo hash
    if surove.startswith(b"\xef\xbb\xbf"):
        surove = surove[3:]
    normalizovane = surove.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    if normalizovane.endswith(b"\n"):
        normalizovane = normalizovane[:-1]
    return hashlib.sha256(normalizovane).hexdigest()


def nacitaj_textove_riadky(cesta: Path) -> list[str]:
    """Načíta riadky pracovného TXT súboru v UTF-8 (akceptuje aj UTF-8 s BOM), bez straty prázdnych vnútorných riadkov."""
    if not cesta.is_file():
        raise ChybaPrekladaca(f"Textový súbor neexistuje: {cesta}")
    try:
        obsah = cesta.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ChybaPrekladaca(
            f"Súbor '{cesta.name}' nemá platné kódovanie UTF-8 (bajt na pozícii {exc.start}). "
            "Uložte súbor v kódovaní UTF-8."
        ) from exc

    normalizovany = obsah.replace("\r\n", "\n").replace("\r", "\n")
    if normalizovany.endswith("\n"):
        normalizovany = normalizovany[:-1]
    if normalizovany == "":
        raise ChybaPrekladaca(f"Súbor '{cesta.name}' je prázdny.")
    return normalizovany.split("\n")


def uloz_textove_riadky(cesta: Path, riadky: list[str], kodovanie: str = "utf-8") -> None:
    """Uloží zoznam riadkov bezpečne v UTF-8 (predvolene čisté UTF-8 bez BOM) s koncovým odriadkovaním."""
    spojene = "\n".join(riadky) + "\n"
    cesta.write_text(spojene, encoding=kodovanie, newline="\n")
