"""Striktná kontrola pred importom: 1:1 zhoda riadkov, integrita original.txt, premenných a RichText značiek."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
import re

from .modely_a_stav import (
    ChybaPrekladaca,
    KonfiguraciaPrekladu,
    nacitaj_textove_riadky,
    vypocitaj_sha256_suboru,
)

__all__ = [
    "ChybaRiadku",
    "VysledokValidacie",
    "naformatuj_spravu_validacie",
    "over_pred_importom",
    "porovnaj_subory_prekladu",
]

# Zložené premenné: {0}, {0:0.#}, {SpellName}, {e0:GetDamageString} (aj vnútri <color=#{2}>)
_VZOR_ZLOZENE_PREMENNE = re.compile(r"\{[A-Za-z0-9_.:#+\-]+\}")

# Známe Unity RichText a TextMeshPro značky (neoznačuje obyčajný anglický text v <...> ako chybu)
_VZOR_RICHTEXT_ZNACKY = re.compile(
    r"</?(?:b|i|u|s|sup|sub|allcaps|smallcaps|uppercase|lowercase|nobr|noparse|br"
    r"|color(?:=[^<>]+)?|size=[^<>]+|sprite(?:\s+[^<>]+|=[^<>]+)?|align=[^<>]+"
    r"|alpha=[^<>]+|cspace=[^<>]+|font=[^<>]+|indent=[^<>]+|line-height=[^<>]+"
    r"|line-indent=[^<>]+|link(?:=[^<>]+)?|margin=[^<>]+|mark=[^<>]+|mspace=[^<>]+"
    r"|page|pos=[^<>]+|rotate=[^<>]+|space=[^<>]+|style=[^<>]+|voffset=[^<>]+|width=[^<>]+)\s*/?>",
    re.IGNORECASE,
)

# Printf zástupné symboly: %s, %d, %.1f, %1$s (ignoruje bežné "50%" alebo "100 %")
_VZOR_PRINTF_PREMENNE = re.compile(r"%(?:\d+\$)?[+-]?(?:\d+)?(?:\.\d+)?[sdifuxX]")


@dataclass(slots=True)
class ChybaRiadku:
    """Konkrétny problém nájdený na konkrétnom čísle riadku (1-indexované)."""

    cislo_riadku: int
    kategoria: str
    popis: str
    original_ukazka: str
    preklad_ukazka: str


@dataclass(slots=True)
class VysledokValidacie:
    """Súhrnný výsledok validácie pracovných súborov pred importom do hry."""

    je_platny: bool
    cesta_original: Path
    cesta_preklad: Path
    celkovo_riadkov_original: int
    celkovo_riadkov_preklad: int
    prelozenych_riadkov: int
    nezmenenych_riadkov: int
    original_hash_sedi: bool
    chyby: list[str] = field(default_factory=list)
    chyby_riadkov: list[ChybaRiadku] = field(default_factory=list)
    upozornenia: list[str] = field(default_factory=list)


def _skrat(text: str, limit: int = 75) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _ma_neukoncene_lomeno(riadok: str) -> bool:
    pocet_lomiek = 0
    for znak in reversed(riadok):
        if znak == "\\":
            pocet_lomiek += 1
        else:
            break
    return (pocet_lomiek % 2) == 1


def _normalizuj_znacku(znacka: str) -> str:
    return re.sub(r"\s+", " ", znacka.strip().lower())


def porovnaj_subory_prekladu(
    cesta_original: Path,
    cesta_preklad: Path,
    konfiguracia: KonfiguraciaPrekladu | None = None,
    prisna_kontrola_znackiek: bool = True,
) -> VysledokValidacie:
    """
    Porovná preklad.txt (alebo externý translated.txt) voči referenčnému original.txt
    a voliteľne voči konfiguracia_prekladu.json.
    """
    chyby: list[str] = []
    chyby_riadkov: list[ChybaRiadku] = []
    upozornenia: list[str] = []

    riadky_orig = nacitaj_textove_riadky(cesta_original)
    riadky_prekl = nacitaj_textove_riadky(cesta_preklad)

    pocet_orig = len(riadky_orig)
    pocet_prekl = len(riadky_prekl)

    hash_sedi = True
    if konfiguracia is not None:
        aktualny_hash = vypocitaj_sha256_suboru(cesta_original)
        if konfiguracia.original_sha256 and aktualny_hash != konfiguracia.original_sha256:
            hash_sedi = False
            chyby.append(
                f"Referenčný súbor '{cesta_original.name}' bol po extrakcii zmenený "
                "(SHA-256 nesedí s konfiguráciou). Súbor original.txt sa nesmie upravovať."
            )

        ocakavany_pocet = sum(obj.pocet_riadkov for obj in konfiguracia.objekty)
        if pocet_orig != ocakavany_pocet or pocet_orig != konfiguracia.celkovy_pocet_riadkov:
            chyby.append(
                f"Počet riadkov v '{cesta_original.name}' ({pocet_orig}) nesedí s konfiguráciou "
                f"({konfiguracia.celkovy_pocet_riadkov})."
            )

    if pocet_orig != pocet_prekl:
        rozdiel = pocet_prekl - pocet_orig
        znamienko = f"+{rozdiel}" if rozdiel > 0 else str(rozdiel)
        chyby.append(
            f"KRITICKÁ CHYBA POSUNU RIADKOV: '{cesta_original.name}' má {pocet_orig} riadkov, "
            f"ale '{cesta_preklad.name}' má {pocet_prekl} riadkov (rozdiel {znamienko}). "
            "Import bol zablokovaný, aby sa neposunuli texty v hre."
        )
        return VysledokValidacie(
            je_platny=False,
            cesta_original=cesta_original,
            cesta_preklad=cesta_preklad,
            celkovo_riadkov_original=pocet_orig,
            celkovo_riadkov_preklad=pocet_prekl,
            prelozenych_riadkov=0,
            nezmenenych_riadkov=0,
            original_hash_sedi=hash_sedi,
            chyby=chyby,
            chyby_riadkov=chyby_riadkov,
            upozornenia=upozornenia,
        )

    prelozenych = 0
    nezmenenych = 0

    for idx, (orig, prekl) in enumerate(zip(riadky_orig, riadky_prekl, strict=True), start=1):
        if orig == prekl:
            nezmenenych += 1
            continue
        prelozenych += 1

        if orig.strip() and not prekl.strip():
            chyby_riadkov.append(
                ChybaRiadku(
                    cislo_riadku=idx,
                    kategoria="prazdny_preklad",
                    popis="Preložený riadok je prázdny, zatiaľ čo originál obsahuje text.",
                    original_ukazka=_skrat(orig),
                    preklad_ukazka=_skrat(prekl),
                )
            )
            continue

        if _ma_neukoncene_lomeno(prekl) and not _ma_neukoncene_lomeno(orig):
            chyby_riadkov.append(
                ChybaRiadku(
                    cislo_riadku=idx,
                    kategoria="escape_lomeno",
                    popis="Riadok končí osamelou spätnou lomkou '\\' (použite '\\\\').",
                    original_ukazka=_skrat(orig),
                    preklad_ukazka=_skrat(prekl),
                )
            )

        # 1. Kontrola zložených premenných {0}, {SpellName}, atď.
        prem_orig = Counter(_VZOR_ZLOZENE_PREMENNE.findall(orig))
        prem_prekl = Counter(_VZOR_ZLOZENE_PREMENNE.findall(prekl))
        if prem_orig != prem_prekl:
            chybaju = list((prem_orig - prem_prekl).elements())
            navyse = list((prem_prekl - prem_orig).elements())
            detail = []
            if chybaju:
                detail.append(f"chýba {chybaju}")
            if navyse:
                detail.append(f"neznáme/navyše {navyse}")
            chyby_riadkov.append(
                ChybaRiadku(
                    cislo_riadku=idx,
                    kategoria="premenne",
                    popis=f"Nesúlad premenných {{...}}: {', '.join(detail)}",
                    original_ukazka=_skrat(orig),
                    preklad_ukazka=_skrat(prekl),
                )
            )

        # 2. Kontrola RichText / TextMeshPro značiek <color=...>, </b>, <sprite ...>
        tagy_orig = Counter(_normalizuj_znacku(t) for t in _VZOR_RICHTEXT_ZNACKY.findall(orig))
        tagy_prekl = Counter(_normalizuj_znacku(t) for t in _VZOR_RICHTEXT_ZNACKY.findall(prekl))
        if tagy_orig != tagy_prekl:
            chybaju_t = list((tagy_orig - tagy_prekl).elements())
            navyse_t = list((tagy_prekl - tagy_orig).elements())
            detail_t = []
            if chybaju_t:
                detail_t.append(f"chýba {chybaju_t}")
            if navyse_t:
                detail_t.append(f"zmenené/navyše {navyse_t}")
            popis_tag = f"Nesúlad RichText/TMP značiek: {', '.join(detail_t)}"
            if prisna_kontrola_znackiek:
                chyby_riadkov.append(
                    ChybaRiadku(
                        cislo_riadku=idx,
                        kategoria="znacky",
                        popis=popis_tag,
                        original_ukazka=_skrat(orig),
                        preklad_ukazka=_skrat(prekl),
                    )
                )
            else:
                upozornenia.append(f"Riadok {idx}: {popis_tag}")

        # 3. Kontrola printf tokenov (%s, %d, %.1f)
        printf_orig = Counter(_VZOR_PRINTF_PREMENNE.findall(orig))
        printf_prekl = Counter(_VZOR_PRINTF_PREMENNE.findall(prekl))
        if printf_orig != printf_prekl:
            chyby_riadkov.append(
                ChybaRiadku(
                    cislo_riadku=idx,
                    kategoria="printf",
                    popis=f"Nesúlad formátovacích značiek %: očakávané {dict(printf_orig)}, nájdené {dict(printf_prekl)}",
                    original_ukazka=_skrat(orig),
                    preklad_ukazka=_skrat(prekl),
                )
            )

    if prelozenych == 0:
        upozornenia.append(
            f"Súbor '{cesta_preklad.name}' je zatiaľ zhodný s '{cesta_original.name}' (0 preložených riadkov)."
        )

    je_platny = (len(chyby) == 0) and (len(chyby_riadkov) == 0)
    return VysledokValidacie(
        je_platny=je_platny,
        cesta_original=cesta_original,
        cesta_preklad=cesta_preklad,
        celkovo_riadkov_original=pocet_orig,
        celkovo_riadkov_preklad=pocet_prekl,
        prelozenych_riadkov=prelozenych,
        nezmenenych_riadkov=nezmenenych,
        original_hash_sedi=hash_sedi,
        chyby=chyby,
        chyby_riadkov=chyby_riadkov,
        upozornenia=upozornenia,
    )


def over_pred_importom(
    cesta_original: Path,
    cesta_preklad: Path,
    cesta_konfiguracia: Path,
    prisna_kontrola_znackiek: bool = True,
) -> tuple[KonfiguraciaPrekladu, VysledokValidacie]:
    """Vykoná kompletnú validáciu pred 2. behom; pri neplatnosti vyhodí ChybaPrekladaca."""
    konfig = KonfiguraciaPrekladu.nacitaj(cesta_konfiguracia)
    vysledok = porovnaj_subory_prekladu(
        cesta_original=cesta_original,
        cesta_preklad=cesta_preklad,
        konfiguracia=konfig,
        prisna_kontrola_znackiek=prisna_kontrola_znackiek,
    )
    if not vysledok.je_platny:
        raise ChybaPrekladaca(naformatuj_spravu_validacie(vysledok))
    return konfig, vysledok


def naformatuj_spravu_validacie(vysledok: VysledokValidacie, max_riadkovych_chyb: int = 15) -> str:
    """Vytvorí prehľadný slovenský report z validácie."""
    stav_txt = "PLATNÝ (pripravený na import)" if vysledok.je_platny else "NEPLATNÝ (import zablokovaný)"
    casti = [
        f"=== Výsledok kontroly prekladu: {stav_txt} ===",
        f"  Originál : {vysledok.cesta_original.name} ({vysledok.celkovo_riadkov_original} riadkov)",
        f"  Preklad  : {vysledok.cesta_preklad.name} ({vysledok.celkovo_riadkov_preklad} riadkov)",
        f"  Zmenené  : {vysledok.prelozenych_riadkov} preložených / {vysledok.nezmenenych_riadkov} pôvodných",
    ]
    for ch in vysledok.chyby:
        casti.append(f"  [CHYBA] {ch}")
    for ch_r in vysledok.chyby_riadkov[:max_riadkovych_chyb]:
        casti.append(
            f"  [CHYBA riadok {ch_r.cislo_riadku}] ({ch_r.kategoria}) {ch_r.popis}\n"
            f"      Originál : {ch_r.original_ukazka}\n"
            f"      Preklad  : {ch_r.preklad_ukazka}"
        )
    if len(vysledok.chyby_riadkov) > max_riadkovych_chyb:
        zvisok = len(vysledok.chyby_riadkov) - max_riadkovych_chyb
        casti.append(f"  ... a ďalších {zvisok} riadkových chýb.")
    for up in vysledok.upozornenia:
        casti.append(f"  [UPOZORNENIE] {up}")
    return "\n".join(casti)
