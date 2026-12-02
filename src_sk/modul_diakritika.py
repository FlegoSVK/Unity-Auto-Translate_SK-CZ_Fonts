"""
Voliteľný modul pre podporu slovenskej a českej diakritiky (ľ, š, č, ť, ž, ý, á, í, é, ä, ú, ô, ň, ď, ŕ, ĺ, ě, ů, ř).

Nevnucuje sa do základného behu – aktivuje sa iba na vyžiadanie používateľa cez CLI prepínače
alebo priamym importom tohto modulu.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from enum import StrEnum
import unicodedata

from .import_dat import TransformatorRiadku
from .modely_a_stav import ZaznamObjektu

__all__ = [
    "CESKE_ZNAKY_NAVYSE",
    "SAMOSTATNE_DIAKRITICKE_ZNAMIENKA",
    "SK_CZ_ZNAKY_SPOLU",
    "SLOVENSKE_ZNAKY",
    "RezimDiakritiky",
    "SpravaDiakritiky",
    "analyzuj_diakritiku_riadkov",
    "naformatuj_spravu_diakritiky",
    "odstran_diakritiku_selektivne",
    "vytvor_transformator_diakritiky",
]

# Kompletná sada slovenskej a českej diakritiky (malé aj veľké písmená + samostatné znamienka)
SLOVENSKE_MALE = "ľščťžýáíéóäúôňďŕĺ"
SLOVENSKE_VELKE = "ĽŠČŤŽÝÁÍÉÓÄÚÔŇĎŔĹ"
SLOVENSKE_ZNAKY = SLOVENSKE_MALE + SLOVENSKE_VELKE

CESKE_MALE_NAVYSE = "ěůř"
CESKE_VELKE_NAVYSE = "ĚŮŘ"
CESKE_ZNAKY_NAVYSE = CESKE_MALE_NAVYSE + CESKE_VELKE_NAVYSE

SAMOSTATNE_DIAKRITICKE_ZNAMIENKA = "´¨ˆˇ˚"

SK_CZ_ZNAKY_SPOLU = SLOVENSKE_ZNAKY + CESKE_ZNAKY_NAVYSE
_MNOZINA_SK_CZ = frozenset(SK_CZ_ZNAKY_SPOLU)

# Typické sekvencie poškodeného kódovania (Mojibake pri nesprávnom uložení UTF-8 ako Windows-1250 / Latin-1)
_MOJIBAKE_VZORY = (
    "ÄŤ",  # č
    "Ĺˇ",  # š
    "Ĺľ",  # ž
    "ĹĄ",  # ť
    "Äľ",  # ľ
    "Ăˇ",  # á
    "Ă©",  # é
    "Ă­",  # í
    "Ă´",  # ô
    "Ăş",  # ú
    "Ă˝",  # ý
    "Ĺˆ",  # ň
    "ÄŹ",  # ď
    "Ä›",  # ě
    "Ĺ™",  # ř
    "ĹŻ",  # ů
)


class RezimDiakritiky(StrEnum):
    """Voliteľné režimy spracovania diakritiky pri importe."""

    PONECHAT = "ponechat"
    ODSTRANIT_IBA_CHYBAJUCE = "odstranit_chybajuce"
    BEZ_DIAKRITIKY = "bez_diakritiky"


@dataclass(slots=True)
class SpravaDiakritiky:
    """Výsledok kontroly znakov a kódovania v súbore prekladu."""

    celkovo_riadkov: int
    riadkov_s_diakritikou: int
    vyskyty_sk_cz: dict[str, int]
    chybajuce_vo_fonte: list[str] = field(default_factory=list)
    riadky_s_chybajucimi_glyfmi: list[tuple[int, str]] = field(default_factory=list)
    riadky_s_mojibake: list[tuple[int, str]] = field(default_factory=list)
    riadky_s_nahradnym_znakom: list[int] = field(default_factory=list)

    @property
    def ma_problemy_kodovania(self) -> bool:
        return bool(self.riadky_s_mojibake or self.riadky_s_nahradnym_znakom)


def analyzuj_diakritiku_riadkov(
    riadky: list[str],
    podporovane_codepointy_fontu: set[int] | None = None,
) -> SpravaDiakritiky:
    """
    Skontroluje výskyt slovenskej a českej diakritiky, odhalí poškodené kódovanie (Mojibake / U+FFFD)
    a voliteľne overí, či všetky použité znaky existujú v zadanom hernom fonte.
    """
    pocitadlo: Counter[str] = Counter()
    riadkov_s_diak = 0
    chybajuce_znaky: set[str] = set()
    riadky_chybajuce: list[tuple[int, str]] = []
    riadky_mojibake: list[tuple[int, str]] = []
    riadky_ufffd: list[int] = []

    for cislo, riadok in enumerate(riadky, start=1):
        if "\ufffd" in riadok:
            riadky_ufffd.append(cislo)

        for vzor in _MOJIBAKE_VZORY:
            if vzor in riadok:
                riadky_mojibake.append((cislo, vzor))
                break

        najdene_v_riadku = [ch for ch in riadok if ch in _MNOZINA_SK_CZ]
        if najdene_v_riadku:
            riadkov_s_diak += 1
            pocitadlo.update(najdene_v_riadku)

        if podporovane_codepointy_fontu is not None:
            chybaju_tu = sorted({ch for ch in najdene_v_riadku if ord(ch) not in podporovane_codepointy_fontu})
            if chybaju_tu:
                chybajuce_znaky.update(chybaju_tu)
                riadky_chybajuce.append((cislo, "".join(chybaju_tu)))

    zoradene_vyskyty = {
        znak: pocitadlo[znak] for znak in SK_CZ_ZNAKY_SPOLU if pocitadlo[znak] > 0
    }
    return SpravaDiakritiky(
        celkovo_riadkov=len(riadky),
        riadkov_s_diakritikou=riadkov_s_diak,
        vyskyty_sk_cz=zoradene_vyskyty,
        chybajuce_vo_fonte=sorted(chybajuce_znaky),
        riadky_s_chybajucimi_glyfmi=riadky_chybajuce,
        riadky_s_mojibake=riadky_mojibake,
        riadky_s_nahradnym_znakom=riadky_ufffd,
    )


def _zakladny_ascii_ekvivalent(znak: str) -> str:
    rozklad = unicodedata.normalize("NFD", znak)
    bez_znamenok = "".join(c for c in rozklad if unicodedata.category(c) != "Mn")
    return bez_znamenok if bez_znamenok else znak


def odstran_diakritiku_selektivne(
    text: str,
    povolene_codepointy: set[int] | None = None,
) -> str:
    """
    Nahradí znaky s diakritikou ich základným tvarom (č -> c, ô -> o, ů -> u).
    Ak je zadané `povolene_codepointy`, nahradí IBA tie znaky, ktoré vo fonte chýbajú,
    a všetky podporované znaky (napr. á, é, í, ý, ô v Latin-1 fontoch) ponechá s diakritikou!
    """
    vystup: list[str] = []
    for znak in text:
        if znak in _MNOZINA_SK_CZ:
            if povolene_codepointy is None or ord(znak) not in povolene_codepointy:
                vystup.append(_zakladny_ascii_ekvivalent(znak))
                continue
        vystup.append(znak)
    return "".join(vystup)


def vytvor_transformator_diakritiky(
    rezim: RezimDiakritiky | str,
    podporovane_codepointy_fontu: set[int] | None = None,
) -> TransformatorRiadku | None:
    """Vytvorí voliteľný transformátor riadkov pre `import_dat.spusti_import`."""
    zvoleny = RezimDiakritiky(rezim)
    if zvoleny == RezimDiakritiky.PONECHAT:
        return None

    if zvoleny == RezimDiakritiky.BEZ_DIAKRITIKY:
        def _transformuj_vsetko(hodnota: str, _obj: ZaznamObjektu, _kluc: str) -> str:
            return odstran_diakritiku_selektivne(hodnota, povolene_codepointy=None)

        return _transformuj_vsetko

    # RezimDiakritiky.ODSTRANIT_IBA_CHYBAJUCE
    if podporovane_codepointy_fontu is None:
        return None

    def _transformuj_chybajuce(hodnota: str, _obj: ZaznamObjektu, _kluc: str) -> str:
        return odstran_diakritiku_selektivne(hodnota, povolene_codepointy=podporovane_codepointy_fontu)

    return _transformuj_chybajuce


def naformatuj_spravu_diakritiky(sprava: SpravaDiakritiky, nazov_fontu: str = "") -> str:
    """Prehľadný slovenský výstup kontroly diakritiky a kódovania."""
    casti = [
        "=== Kontrola slovenskej a českej diakritiky ===",
        f"  Riadkov s SK/CZ diakritikou : {sprava.riadkov_s_diakritikou} z {sprava.celkovo_riadkov}",
    ]
    if sprava.vyskyty_sk_cz:
        prehlad = ", ".join(f"{z}:{p}" for z, p in sprava.vyskyty_sk_cz.items())
        casti.append(f"  Použité SK/CZ znaky         : {prehlad}")
    else:
        casti.append("  Použité SK/CZ znaky         : žiadne")

    if sprava.riadky_s_nahradnym_znakom:
        casti.append(
            f"  [CHYBA KÓDOVANIA] Nájdený znak poškodeného dekódovania (U+FFFD) na riadkoch: "
            f"{sprava.riadky_s_nahradnym_znakom[:15]}"
        )
    if sprava.riadky_s_mojibake:
        ukazka_m = ", ".join(f"riadok {r} ('{vz}')" for r, vz in sprava.riadky_s_mojibake[:10])
        casti.append(f"  [UPOZORNENIE MOJIBAKE] Podozrenie na pokazené Windows-1250/UTF-8 kódovanie: {ukazka_m}")

    if nazov_fontu:
        if sprava.chybajuce_vo_fonte:
            casti.append(
                f"  [CHÝBAJÚCE GLYFY vo fonte '{nazov_fontu}'] "
                f"Chýba {len(sprava.chybajuce_vo_fonte)} znakov: {''.join(sprava.chybajuce_vo_fonte)} "
                f"(zasiahnutých {len(sprava.riadky_s_chybajucimi_glyfmi)} riadkov)"
            )
        else:
            casti.append(f"  [OK FONT] Font '{nazov_fontu}' obsahuje všetky použité SK/CZ znaky!")

    return "\n".join(casti)
