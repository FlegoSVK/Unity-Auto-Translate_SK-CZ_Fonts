"""
Voliteľný modul pre analýzu, extrakciu, automatické doplnenie SK+CZ diakritiky a spätný import herných fontov.

ZÁSADA PRI ÚPRAVE FONTOV:
  Vždy, keď sa upravujú alebo importujú fonty, pridávajú sa SLOVENSKÉ aj ČESKÉ znaky
  spolu so samostatnými diakritickými znamienkami súčasne (kompletných 40 písmen + znamienka):
    SK + CZ písmená : ľščťžýáíéóäúôňďŕĺ + ĽŠČŤŽÝÁÍÉÓÄÚÔŇĎŔĹ + ěůř + ĚŮŘ
    Znamienka       : ´ (dlžeň), ˇ (mäkčeň), ˆ (vokáň), ¨ (prehláska), ˚ (krúžok)
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
import io
import json
from pathlib import Path
import shutil
import struct
from typing import Any

from .modely_a_stav import ZALOHA_PRIECINOK, ChybaPrekladaca
from .modul_diakritika import SAMOSTATNE_DIAKRITICKE_ZNAMIENKA, SK_CZ_ZNAKY_SPOLU
from .unity_formaty import (
    analyzuj_hlavicku_assets,
    analyzuj_hlavicku_assets_z_bajtov,
    citaj_zarovnany_retazec,
    nacitaj_unityfs_bundle,
    precitaj_meno_monobehaviour,
    precitaj_objekt_assets,
    prepis_assets_prudovo,
    prepis_assets_v_pamati,
    prepis_unityfs_bundle,
    zarovnaj,
)

__all__ = [
    "FONTY_MANIFEST_SUBOR",
    "InfoHernyFont",
    "VysledokDoplneniaFontu",
    "analyzuj_fonty_v_priecinku",
    "automaticky_uprav_a_importuj_fonty_sk_cz",
    "dopln_sk_cz_do_priecinka_fontov",
    "dopln_sk_cz_glyfy_do_ttf_bajtov",
    "extrahuj_fonty_hry",
    "importuj_upravene_fonty",
    "naformatuj_prehlad_fontov",
    "precitaj_codepointy_ttf",
    "zjednot_codepointy_hlavnych_fontov",
]

FONTY_MANIFEST_SUBOR = "manifest_fontov.json"
_SFNT_MAGICS = (b"\x00\x01\x00\x00", b"OTTO", b"true", b"ttcf")
_OCAKAVANE_OTF_TABULKY = frozenset({b"head", b"cmap", b"maxp", b"name", b"hhea", b"OS/2"})

# Samostatné a kombinujúce diakritické znamienka pridávané vždy spolu s SK+CZ písmenami:
# (codepoint, meno_glyfu, typ_znamienka, je_nulova_sirka)
_SAMOSTATNA_DIAKRITIKA_RECEPTY: tuple[tuple[int, str, str, bool], ...] = (
    (0x00B4, "acute", "acute", False),
    (0x02C7, "caron", "caron", False),
    (0x02C6, "circumflex", "circumflex", False),
    (0x00A8, "dieresis", "dieresis", False),
    (0x02DA, "ring", "ring", False),
    (0x0301, "acutecomb", "acute", True),
    (0x030C, "caroncomb", "caron", True),
    (0x0302, "circumflexcomb", "circumflex", True),
    (0x0308, "dieresiscomb", "dieresis", True),
    (0x030A, "ringcomb", "ring", True),
)

# Kompletný receptár 40 SK + CZ písmen s diakritikou:
# (cieľový_znak, základný_znak, typ_znamienka: acute|caron|slovak_apostrophe|circumflex|dieresis|ring, adobe_meno)
_SK_CZ_PISMENA_RECEPTY: tuple[tuple[str, str, str, str], ...] = (
    # --- Spoločné a slovenské malé písmená ---
    ("á", "a", "acute", "aacute"),
    ("ä", "a", "dieresis", "adieresis"),
    ("č", "c", "caron", "ccaron"),
    ("ď", "d", "slovak_apostrophe", "dcaron"),
    ("é", "e", "acute", "eacute"),
    ("í", "i", "acute", "iacute"),
    ("ĺ", "l", "acute", "lacute"),
    ("ľ", "l", "slovak_apostrophe", "lcaron"),
    ("ň", "n", "caron", "ncaron"),
    ("ó", "o", "acute", "oacute"),
    ("ô", "o", "circumflex", "ocircumflex"),
    ("ŕ", "r", "acute", "racute"),
    ("š", "s", "caron", "scaron"),
    ("ť", "t", "slovak_apostrophe", "tcaron"),
    ("ú", "u", "acute", "uacute"),
    ("ý", "y", "acute", "yacute"),
    ("ž", "z", "caron", "zcaron"),
    # --- České špecifické malé písmená (vždy pridávané súčasne!) ---
    ("ě", "e", "caron", "ecaron"),
    ("ř", "r", "caron", "rcaron"),
    ("ů", "u", "ring", "uring"),
    # --- Spoločné a slovenské veľké písmená ---
    ("Á", "A", "acute", "Aacute"),
    ("Ä", "A", "dieresis", "Adieresis"),
    ("Č", "C", "caron", "Ccaron"),
    ("Ď", "D", "caron", "Dcaron"),
    ("É", "E", "acute", "Eacute"),
    ("Í", "I", "acute", "Iacute"),
    ("Ĺ", "L", "acute", "Lacute"),
    ("Ľ", "L", "slovak_apostrophe", "Lcaron"),
    ("Ň", "N", "caron", "Ncaron"),
    ("Ó", "O", "acute", "Oacute"),
    ("Ô", "O", "circumflex", "Ocircumflex"),
    ("Ŕ", "R", "acute", "Racute"),
    ("Š", "S", "caron", "Scaron"),
    ("Ť", "T", "caron", "Tcaron"),
    ("Ú", "U", "acute", "Uacute"),
    ("Ý", "Y", "acute", "Yacute"),
    ("Ž", "Z", "caron", "Zcaron"),
    # --- České špecifické veľké písmená (vždy pridávané súčasne!) ---
    ("Ě", "E", "caron", "Ecaron"),
    ("Ř", "R", "caron", "Rcaron"),
    ("Ů", "U", "ring", "Uring"),
)


@dataclass(slots=True)
class InfoHernyFont:
    """Informácie o jednom nájdenom fonte (surový TTF/OTF ClassID 128 alebo TMP_FontAsset SDF ClassID 114)."""

    relativna_cesta: str
    typ_kontajnera: str  # "unity_assets" | "unityfs_bundle"
    uzol_v_bundle: str
    path_id: int
    meno_fontu: str
    druh_fontu: str  # "ttf_otf_class128" | "tmp_sdf_class114"
    pripona_exportu: str  # ".ttf" | ".otf" | ".tmp_fontasset.bin"
    velkost_bajtov: int
    pocet_znakov: int
    podporovane_sk_cz: str
    chybajuce_sk_cz: str
    exportovany_subor: str = ""


@dataclass(slots=True)
class VysledokDoplneniaFontu:
    """Štatistika súčasného doplnenia slovenských aj českých znakov a diakritiky do jedného fontu."""

    meno_suboru: str
    pridane_pismena: str
    pridane_znamienka: int
    chybajuce_po_uprave: str


# ============================================================================
# Vstavaný čistý Python parser SFNT (TTF/OTF) a TMP_FontAsset glyfových tabuliek
# ============================================================================


def _over_a_najdi_sfnt_tabulky(data: bytes) -> dict[bytes, tuple[int, int]] | None:
    if len(data) < 12 or data[:4] not in _SFNT_MAGICS:
        return None
    if data[:4] == b"ttcf":
        if len(data) < 16:
            return None
        (prvy_off,) = struct.unpack_from(">I", data, 12)
        if prvy_off + 12 > len(data):
            return None
        zaklad = prvy_off
    else:
        zaklad = 0

    (pocet_tabuliek,) = struct.unpack_from(">H", data, zaklad + 4)
    if not (3 <= pocet_tabuliek <= 64) or zaklad + 12 + pocet_tabuliek * 16 > len(data):
        return None

    tabulky: dict[bytes, tuple[int, int]] = {}
    poz = zaklad + 12
    for _ in range(pocet_tabuliek):
        tag = data[poz : poz + 4]
        _csum, t_off, t_len = struct.unpack_from(">III", data, poz + 4)
        if t_off + t_len > len(data):
            return None
        tabulky[tag] = (t_off, t_len)
        poz += 16

    if len(_OCAKAVANE_OTF_TABULKY.intersection(tabulky.keys())) < 3:
        return None
    return tabulky


def _mapa_cp_gid_ttf(ttf_bajty: bytes) -> dict[int, int]:
    """Vráti mapu codepoint -> glyph ID priamo z binárnej `cmap` tabuľky TTF/OTF fontu."""
    tabulky = _over_a_najdi_sfnt_tabulky(ttf_bajty)
    if not tabulky or b"cmap" not in tabulky:
        return {}

    cmap_off, cmap_len = tabulky[b"cmap"]
    cmap = ttf_bajty[cmap_off : cmap_off + cmap_len]
    if len(cmap) < 4:
        return {}

    _ver, pocet_podtabuliek = struct.unpack_from(">HH", cmap, 0)
    if 4 + pocet_podtabuliek * 8 > len(cmap):
        return {}

    codepointy: dict[int, int] = {}
    podtabulky_off: set[int] = set()
    for i in range(pocet_podtabuliek):
        plat_id, _enc_id, sub_off = struct.unpack_from(">HHI", cmap, 4 + i * 8)
        if plat_id in (0, 3) and sub_off < len(cmap):
            podtabulky_off.add(sub_off)

    for sub_off in podtabulky_off:
        if sub_off + 2 > len(cmap):
            continue
        (fmt,) = struct.unpack_from(">H", cmap, sub_off)

        if fmt == 4 and sub_off + 14 <= len(cmap):
            seg_count_x2 = struct.unpack_from(">H", cmap, sub_off + 6)[0]
            seg_count = seg_count_x2 // 2
            end_pos = sub_off + 14
            start_pos = end_pos + seg_count_x2 + 2
            delta_pos = start_pos + seg_count_x2
            range_pos = delta_pos + seg_count_x2
            if range_pos + seg_count_x2 > len(cmap):
                continue
            for s in range(seg_count):
                end_c = struct.unpack_from(">H", cmap, end_pos + s * 2)[0]
                start_c = struct.unpack_from(">H", cmap, start_pos + s * 2)[0]
                id_delta = struct.unpack_from(">h", cmap, delta_pos + s * 2)[0]
                id_range_off = struct.unpack_from(">H", cmap, range_pos + s * 2)[0]
                if start_c == 0xFFFF and end_c == 0xFFFF:
                    continue
                if id_range_off == 0:
                    for cp in range(start_c, end_c + 1):
                        gid_f = (cp + id_delta) & 0xFFFF
                        if gid_f != 0:
                            codepointy[cp] = gid_f
                else:
                    ro_adresa = range_pos + s * 2 + id_range_off
                    for cp in range(start_c, end_c + 1):
                        g_adresa = ro_adresa + (cp - start_c) * 2
                        if g_adresa + 2 <= len(cmap):
                            g_id = struct.unpack_from(">H", cmap, g_adresa)[0]
                            gid_f = (g_id + id_delta) & 0xFFFF
                            if g_id != 0 and gid_f != 0:
                                codepointy[cp] = gid_f

        elif fmt == 12 and sub_off + 16 <= len(cmap):
            (pocet_skupin,) = struct.unpack_from(">I", cmap, sub_off + 12)
            g_poz = sub_off + 16
            if g_poz + pocet_skupin * 12 > len(cmap):
                continue
            for _ in range(pocet_skupin):
                start_cp, end_cp, start_gid = struct.unpack_from(">III", cmap, g_poz)
                g_poz += 12
                limit_end = min(end_cp, 0x2FFFF)
                for posun, cp in enumerate(range(start_cp, limit_end + 1)):
                    if start_gid + posun != 0:
                        codepointy[cp] = start_gid + posun

    return codepointy


def _hash_obrysov_glyfov(ttf_bajty: bytes) -> dict[int, bytes] | None:
    """Pre TrueType font vráti {gid: surové bajty obrysu}; None ak font nemá glyf/loca (napr. CFF)."""
    tab = _over_a_najdi_sfnt_tabulky(ttf_bajty)
    if not tab or b"glyf" not in tab or b"loca" not in tab or b"head" not in tab:
        return None
    h_off = tab[b"head"][0]
    (fmt_loca,) = struct.unpack_from(">h", ttf_bajty, h_off + 50)
    l_off, l_len = tab[b"loca"]
    g_off, g_len = tab[b"glyf"]
    polozka = 4 if fmt_loca else 2
    pocet = l_len // polozka
    pozicie: list[int] = []
    for k in range(pocet):
        if fmt_loca:
            (v,) = struct.unpack_from(">I", ttf_bajty, l_off + k * 4)
        else:
            (v,) = struct.unpack_from(">H", ttf_bajty, l_off + k * 2)
            v *= 2
        pozicie.append(v)
    vysl: dict[int, bytes] = {}
    for gid in range(pocet - 1):
        a, b = pozicie[gid], pozicie[gid + 1]
        if b > a and g_off + b <= len(ttf_bajty):
            vysl[gid] = ttf_bajty[g_off + a : g_off + b]
    return vysl


def precitaj_codepointy_ttf(ttf_bajty: bytes) -> set[int]:
    """
    Sada skutočne podporovaných znakov. Znaky >= U+0080, ktoré font mapuje na rovnaký obrys
    (napr. prázdny štvorček .notdef pod rôznymi menami) u 3 a viac znakov, sa NEPOČÍTAJÚ ako podporované.
    """
    from collections import Counter

    mapa = _mapa_cp_gid_ttf(ttf_bajty)
    obrysy = _hash_obrysov_glyfov(ttf_bajty)

    def kluc(gid: int) -> object:
        if obrysy is not None:
            return obrysy.get(gid, gid)
        return gid

    zdielanie = Counter(kluc(g) for cp, g in mapa.items() if cp >= 0x80)
    return {cp for cp, g in mapa.items() if cp < 0x80 or zdielanie[kluc(g)] < 3}


# ============================================================================
# Automatický vektorový syntetizátor SK + CZ znakov a diakritiky (cez fonttools)
# ============================================================================


def _nakresli_polygon_po_smere_hodin(pen: Any, body: list[tuple[int, int]]) -> None:
    """Zapíše uzavretú vektorovú kontúru (pre TrueType vonkajší obrys v smere hodinových ručičiek)."""
    pen.moveTo(body[0])
    for bod in body[1:]:
        pen.lineTo(bod)
    pen.closePath()


def _vykresli_geometricke_znamienko(
    pen: Any,
    typ_znamienka: str,
    stred_x: int,
    spodok_y: int,
    hrubka: int,
    vyska_akcentu: int,
) -> None:
    """
    Vykreslí čisté proporcionálne vektorové diakritické znamienko v súradniciach fontu:
      - acute (dlžeň ´)
      - caron (mäkčeň ˇ)
      - slovak_apostrophe (bočný mäkčeň ď, ť, ľ, Ľ)
      - circumflex (vokáň ˆ)
      - dieresis (dve bodky ¨)
      - ring (český krúžok ˚ nad ů / Ů s vnútorným výrezom!)
    """
    h = max(16, vyska_akcentu)
    w = max(12, hrubka)
    pol_w = max(6, w // 2)

    if typ_znamienka == "acute":
        # Šikmý dlžeň zdola-vľavo doprava-nahor (CW poradie vrcholov)
        x0 = stred_x - int(w * 0.45)
        x1 = x0 + int(w * 0.78)
        x2 = stred_x + int(w * 1.15)
        x3 = x2 - int(w * 1.05)
        _nakresli_polygon_po_smere_hodin(
            pen,
            [(x0, spodok_y), (x3, spodok_y + h), (x2, spodok_y + h), (x1, spodok_y)],
        )
        return

    if typ_znamienka == "slovak_apostrophe":
        # Bočný slovenský mäkčeň/apostrof pre ď, ť, ľ, Ľ (zvislý vrch zúžený nadol vľavo)
        vrch_y = spodok_y + int(h * 1.15)
        stred_lom = spodok_y + int(h * 0.45)
        _nakresli_polygon_po_smere_hodin(
            pen,
            [
                (stred_x - pol_w, vrch_y),
                (stred_x + pol_w + max(2, w // 5), vrch_y),
                (stred_x + pol_w, stred_lom),
                (stred_x - pol_w - max(3, w // 4), spodok_y),
                (stred_x - pol_w - max(6, w // 2), spodok_y + max(4, h // 6)),
                (stred_x - pol_w, stred_lom + max(2, h // 8)),
            ],
        )
        return

    if typ_znamienka == "caron":
        # Klinový mäkčeň ˇ (čistý otvorený tvar V, CW poradie vrcholov)
        rozpatie = max(int(w * 1.65), int(h * 1.05))
        rameno_w = max(8, int(w * 0.72))
        vrch_vnutorny = spodok_y + max(6, int(h * 0.40))
        _nakresli_polygon_po_smere_hodin(
            pen,
            [
                (stred_x - rozpatie, spodok_y + h),
                (stred_x - rozpatie + rameno_w, spodok_y + h),
                (stred_x, vrch_vnutorny),
                (stred_x + rozpatie - rameno_w, spodok_y + h),
                (stred_x + rozpatie, spodok_y + h),
                (stred_x + max(4, int(w * 0.35)), spodok_y),
                (stred_x - max(4, int(w * 0.35)), spodok_y),
            ],
        )
        return

    if typ_znamienka == "circumflex":
        # Vokáň ˆ (čisté obrátené V pre ô / Ô, CW poradie vrcholov)
        rozpatie = max(int(w * 1.65), int(h * 1.05))
        rameno_w = max(8, int(w * 0.72))
        spodok_vnutorny = spodok_y + h - max(6, int(h * 0.40))
        _nakresli_polygon_po_smere_hodin(
            pen,
            [
                (stred_x - max(4, int(w * 0.35)), spodok_y + h),
                (stred_x + max(4, int(w * 0.35)), spodok_y + h),
                (stred_x + rozpatie, spodok_y),
                (stred_x + rozpatie - rameno_w, spodok_y),
                (stred_x, spodok_vnutorny),
                (stred_x - rozpatie + rameno_w, spodok_y),
                (stred_x - rozpatie, spodok_y),
            ],
        )
        return

    if typ_znamienka == "dieresis":
        # Dve bodky ¨ pre ä / Ä (dva štvorce/obdĺžniky CW)
        velkost_bodky = max(int(w * 0.85), int(h * 0.55))
        rozostup = max(int(velkost_bodky * 0.85), pol_w + 4)
        for posun_x in (-rozostup - velkost_bodky // 2, rozostup - velkost_bodky // 2):
            bx = stred_x + posun_x
            _nakresli_polygon_po_smere_hodin(
                pen,
                [
                    (bx, spodok_y),
                    (bx, spodok_y + velkost_bodky),
                    (bx + velkost_bodky, spodok_y + velkost_bodky),
                    (bx + velkost_bodky, spodok_y),
                ],
            )
        return

    # ring (český krúžok ˚ pre ů / Ů): vonkajší 8-uholník CW + vnútorný 8-uholník CCW (výrez!)
    r_vonk = max(int(h * 0.58), int(w * 0.95))
    r_vnut = max(4, int(r_vonk * 0.46))
    cy = spodok_y + r_vonk
    k_vonk = int(r_vonk * 0.4142)  # tan(pi/8) pre pravidelný 8-uholník
    k_vnut = max(2, int(r_vnut * 0.4142))

    vonkajsi_cw = [
        (stred_x - k_vonk, cy + r_vonk),
        (stred_x + k_vonk, cy + r_vonk),
        (stred_x + r_vonk, cy + k_vonk),
        (stred_x + r_vonk, cy - k_vonk),
        (stred_x + k_vonk, cy - r_vonk),
        (stred_x - k_vonk, cy - r_vonk),
        (stred_x - r_vonk, cy - k_vonk),
        (stred_x - r_vonk, cy + k_vonk),
    ]
    _nakresli_polygon_po_smere_hodin(pen, vonkajsi_cw)

    # Vnútorný otvor musí ísť v opačnom smere (CCW), aby vznikla diera v strede krúžku!
    vnutorny_ccw = [
        (stred_x - k_vnut, cy + r_vnut),
        (stred_x - r_vnut, cy + k_vnut),
        (stred_x - r_vnut, cy - k_vnut),
        (stred_x - k_vnut, cy - r_vnut),
        (stred_x + k_vnut, cy - r_vnut),
        (stred_x + r_vnut, cy - k_vnut),
        (stred_x + r_vnut, cy + k_vnut),
        (stred_x + k_vnut, cy + r_vnut),
    ]
    _nakresli_polygon_po_smere_hodin(pen, vnutorny_ccw)


def _rozdel_zaznam_na_kontury(operacie: list[tuple[str, tuple[Any, ...]]]) -> list[list[tuple[str, tuple[Any, ...]]]]:
    kontury: list[list[tuple[str, tuple[Any, ...]]]] = []
    aktualna: list[tuple[str, tuple[Any, ...]]] = []
    for op, args in operacie:
        aktualna.append((op, args))
        if op in ("closePath", "endPath"):
            kontury.append(aktualna)
            aktualna = []
    if aktualna:
        kontury.append(aktualna)
    return kontury


def _rozsah_y_kontury(kontura: list[tuple[str, tuple[Any, ...]]]) -> tuple[float, float] | None:
    ys: list[float] = []
    for _op, args in kontura:
        for bod in args:
            if isinstance(bod, tuple) and len(bod) == 2 and bod[1] is not None:
                ys.append(float(bod[1]))
    return (min(ys), max(ys)) if ys else None


def _odstran_bodku_z_maleho_i(operacie: list[tuple[str, tuple[Any, ...]]]) -> list[tuple[str, tuple[Any, ...]]]:
    """Pri skladaní 'í' z bežného 'i' odstráni hornú bodku, aby sa dlžeň neprekrýval s bodkou."""
    kontury = _rozdel_zaznam_na_kontury(operacie)
    if len(kontury) < 2:
        return operacie
    rozsahy = [(_rozsah_y_kontury(k), k) for k in kontury]
    platne = [(r, k) for r, k in rozsahy if r is not None]
    if len(platne) < 2:
        return operacie
    # Driek je kontúra s najnižším yMin; bodka leží celá nad yMax drieku
    driek_rozsah, _ = min(platne, key=lambda x: x[0][0])  # type: ignore[index]
    driek_ymax = driek_rozsah[1]  # type: ignore[index]
    ponechane: list[tuple[str, tuple[Any, ...]]] = []
    for r, k in rozsahy:
        if r is not None and r[0] > driek_ymax:
            continue
        ponechane.extend(k)
    return ponechane if ponechane else operacie


def dopln_sk_cz_glyfy_do_ttf_bajtov(
    ttf_bajty: bytes,
    meno_pre_log: str = "font",
) -> tuple[bytes, VysledokDoplneniaFontu]:
    """
    Súčasne doplní všetky chýbajúce SLOVENSKÉ aj ČESKÉ znaky (40 písmen)
    a samostatné/kombinujúce diakritické znamienka do TTF/OTF fontu.
    Existujúce glyfy vo fonte zachová bez zmeny.
    """
    try:
        from fontTools.pens.boundsPen import BoundsPen  # type: ignore[import-not-found]
        from fontTools.pens.recordingPen import RecordingPen  # type: ignore[import-not-found]
        from fontTools.pens.transformPen import TransformPen  # type: ignore[import-not-found]
        from fontTools.pens.ttGlyphPen import TTGlyphPen  # type: ignore[import-not-found]
        from fontTools.ttLib import TTFont  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ChybaPrekladaca(
            "Pre automatické dopĺňanie SK+CZ glyfov do fontov chýba knižnica 'fonttools'. "
            "Spustite 0_INSTALACIA_ZAVISLOSTI.bat alebo príkaz: pip install fonttools"
        ) from exc

    tt = TTFont(io.BytesIO(ttf_bajty))
    if "glyf" not in tt:
        # Ak je to CFF OpenType font a už má všetky SK/CZ znaky, vrátime bez úpravy
        exist_cps = precitaj_codepointy_ttf(ttf_bajty)
        chybaju_cff = "".join(ch for ch in SK_CZ_ZNAKY_SPOLU if ord(ch) not in exist_cps)
        if not chybaju_cff:
            return ttf_bajty, VysledokDoplneniaFontu(meno_pre_log, "", 0, "")
        raise ChybaPrekladaca(
            f"Font '{meno_pre_log}' používa CFF krivky a chýbajú v ňom znaky ({chybaju_cff}); "
            "preveďte ho na TrueType (.ttf) alebo doplňte vo FontForge."
        )

    cmap_najlepsia = tt.getBestCmap() or {}
    glyph_set = tt.getGlyphSet()
    glyf_tabulka = tt["glyf"]
    hmtx_metriky = tt["hmtx"].metrics
    poradie_glyfov = list(tt.getGlyphOrder())
    mnozina_mien = set(poradie_glyfov)

    upem = int(tt["head"].unitsPerEm)

    def zmeraj_hranice(meno_g: str) -> tuple[int, int, int, int] | None:
        if meno_g not in glyph_set:
            return None
        bp = BoundsPen(glyph_set)
        glyph_set[meno_g].draw(bp)
        if bp.bounds is None:
            return None
        return (int(bp.bounds[0]), int(bp.bounds[1]), int(bp.bounds[2]), int(bp.bounds[3]))

    # Odvodenie optických metrík priamo z písmen tohto fontu (hrúbka ťahu, výška malých a veľkých písmen)
    hrubka_tahu = max(16, int(upem * 0.085))
    for skus_tah in ("I", "l", "H", "i"):
        g_tah = cmap_najlepsia.get(ord(skus_tah))
        b_tah = zmeraj_hranice(g_tah) if g_tah else None
        if b_tah:
            sirka_kandidat = b_tah[2] - b_tah[0]
            if int(upem * 0.03) <= sirka_kandidat <= int(upem * 0.28):
                hrubka_tahu = sirka_kandidat
                break

    x_height = int(upem * 0.52)
    for skus_x in ("x", "o", "e", "a"):
        g_x = cmap_najlepsia.get(ord(skus_x))
        b_x = zmeraj_hranice(g_x) if g_x else None
        if b_x and b_x[3] > 0:
            x_height = b_x[3]
            break

    cap_height = int(upem * 0.72)
    for skus_c in ("H", "O", "E", "A"):
        g_c = cmap_najlepsia.get(ord(skus_c))
        b_c = zmeraj_hranice(g_c) if g_c else None
        if b_c and b_c[3] > 0:
            cap_height = b_c[3]
            break

    vyska_akcentu = max(int(upem * 0.145), int(hrubka_tahu * 1.45))
    medzera_nad = max(int(upem * 0.042), int(hrubka_tahu * 0.42))

    nove_mapovania_cmap: dict[int, str] = {}
    pridane_pismena: list[str] = []
    pridane_znamienka = 0

    # Detekcia falošných "prázdnych štvorčekov" (keď font mapuje desiatky chýbajúcich znakov na ten istý box glyf!)
    from collections import Counter as _Counter
    _povodne_obrysy = _hash_obrysov_glyfov(ttf_bajty) or {}
    _gid_podla_mena = {m: k for k, m in enumerate(tt.getGlyphOrder())}

    def _kluc_obrysu(meno_k: str) -> object:
        return _povodne_obrysy.get(_gid_podla_mena.get(meno_k, -1), meno_k)

    zdielane_glyfy = _Counter(_kluc_obrysu(meno_g) for cp_k, meno_g in cmap_najlepsia.items() if cp_k >= 0x80)

    def je_platny_existujuci_glyf(cp_test: int) -> bool:
        meno_exist = cmap_najlepsia.get(cp_test)
        if not meno_exist or meno_exist in (".notdef", ".null", "nonmarkingreturn"):
            return False
        if zdielane_glyfy[_kluc_obrysu(meno_exist)] >= 3:
            return False
        b_ex = zmeraj_hranice(meno_exist)
        return b_ex is not None and (b_ex[2] - b_ex[0]) > 2 and (b_ex[3] - b_ex[1]) > 2

    def pridaj_novy_glyf(navrh_mena: str, glyph_obj: Any, sirka_adv: int, lsb: int, codepoint: int) -> None:
        meno_final = navrh_mena
        poc = 1
        while meno_final in mnozina_mien:
            meno_final = f"{navrh_mena}.skcz{poc}"
            poc += 1
        poradie_glyfov.append(meno_final)
        mnozina_mien.add(meno_final)
        glyf_tabulka[meno_final] = glyph_obj
        hmtx_metriky[meno_final] = (max(0, int(sirka_adv)), int(lsb))
        cmap_najlepsia[codepoint] = meno_final
        nove_mapovania_cmap[codepoint] = meno_final

    # 1. KROK: Doplnenie chýbajúcich samostatných a kombinujúcich diakritických znamienok
    sirka_medzery = int(upem * 0.33)
    if ord(" ") in cmap_najlepsia and cmap_najlepsia[ord(" ")] in hmtx_metriky:
        sirka_medzery = max(int(upem * 0.25), hmtx_metriky[cmap_najlepsia[ord(" ")]][0])

    for cp_z, meno_z, typ_z, nulova_sirka in _SAMOSTATNA_DIAKRITIKA_RECEPTY:
        if je_platny_existujuci_glyf(cp_z):
            continue
        pen_z = TTGlyphPen(None)
        stred_z = 0 if nulova_sirka else (sirka_medzery // 2)
        spodok_z = x_height + medzera_nad
        _vykresli_geometricke_znamienko(pen_z, typ_z, stred_z, spodok_z, hrubka_tahu, vyska_akcentu)
        g_obj_z = pen_z.glyph()
        g_obj_z.recalcBounds(glyf_tabulka)
        adv_z = 0 if nulova_sirka else sirka_medzery
        lsb_z = int(getattr(g_obj_z, "xMin", 0))
        pridaj_novy_glyf(meno_z, g_obj_z, adv_z, lsb_z, cp_z)
        pridane_znamienka += 1

    # Pomocník na načítanie natívneho akcentu z fontu (ak už existoval v origináli, zachová presný umelecký štýl!)
    mapa_akcent_cp = {
        "acute": (0x00B4, 0x0301),
        "caron": (0x02C7, 0x030C),
        "circumflex": (0x02C6, 0x0302),
        "dieresis": (0x00A8, 0x0308),
        "ring": (0x02DA, 0x030A),
    }

    # Obnovíme glyph_set po prípadnom pridaní znamienok
    tt.setGlyphOrder(poradie_glyfov)
    glyph_set = tt.getGlyphSet()

    # 2. KROK: Súčasné doplnenie všetkých 40 SK + CZ písmen (ľščťžýáíéóäúôňďŕĺ + ěůř + veľké)
    for ciel_znak, zaklad_znak, typ_akcentu, adobe_meno in _SK_CZ_PISMENA_RECEPTY:
        ciel_cp = ord(ciel_znak)
        if je_platny_existujuci_glyf(ciel_cp):
            continue

        # Pre malé 'í' uprednostníme bezbodkové 'ı' (U+0131), ak je vo fonte
        if ciel_znak == "í" and 0x0131 in cmap_najlepsia:
            zaklad_g_meno = cmap_najlepsia[0x0131]
            odstranit_bodku_i = False
        else:
            zaklad_g_meno = cmap_najlepsia.get(ord(zaklad_znak)) or cmap_najlepsia.get(ord(zaklad_znak.upper()))
            odstranit_bodku_i = ciel_znak == "í"

        if not zaklad_g_meno or zaklad_g_meno not in glyph_set:
            continue

        rec_zaklad = RecordingPen()
        glyph_set[zaklad_g_meno].draw(rec_zaklad)
        operacie_zaklad = (
            _odstran_bodku_z_maleho_i(rec_zaklad.value) if odstranit_bodku_i else rec_zaklad.value
        )

        # Zistíme presný bounding box základného znaku (po prípadnom odstránení bodky na 'i')
        pen_test = TTGlyphPen(None)
        for op_n, op_a in operacie_zaklad:
            getattr(pen_test, op_n)(*op_a)
        docasny_g = pen_test.glyph()
        docasny_g.recalcBounds(glyf_tabulka)

        bx_min = int(getattr(docasny_g, "xMin", 0))
        by_min = int(getattr(docasny_g, "yMin", 0))
        bx_max = int(getattr(docasny_g, "xMax", int(upem * 0.4)))
        by_max = int(getattr(docasny_g, "yMax", cap_height if ciel_znak.isupper() else x_height))
        zaklad_adv, _zaklad_lsb = hmtx_metriky.get(zaklad_g_meno, (bx_max + int(upem * 0.05), bx_min))

        pen_ciel = TTGlyphPen(None)
        for op_n, op_a in operacie_zaklad:
            getattr(pen_ciel, op_n)(*op_a)

        nova_sirka_adv = zaklad_adv

        if typ_akcentu == "slovak_apostrophe":
            # Bočný mäkčeň pre ď, ť, ľ, Ľ umiestnený hneď vpravo vedľa hornej časti drieku
            medzera_bok = max(int(upem * 0.03), int(hrubka_tahu * 0.35))
            if ciel_znak == "Ľ":
                # Pri 'L' je zvislý driek vľavo a vodorovná pätka dole vpravo -> mäkčeň ide vpravo od horného drieku!
                stred_akc_x = min(bx_max, bx_min + hrubka_tahu + medzera_bok + (hrubka_tahu // 2))
            elif ciel_znak == "ť":
                stred_akc_x = bx_max + (medzera_bok // 2)
            else:  # ď, ľ
                stred_akc_x = bx_max + medzera_bok + (hrubka_tahu // 2)

            spodok_akc_y = max(x_height, by_max - int(vyska_akcentu * 1.05))
            _vykresli_geometricke_znamienko(
                pen_ciel,
                "slovak_apostrophe",
                stred_akc_x,
                spodok_akc_y,
                max(12, int(hrubka_tahu * 0.78)),
                int(vyska_akcentu * 0.95),
            )
            if ciel_znak in ("ď", "ľ"):
                potrebna_sirka = stred_akc_x + int(hrubka_tahu * 0.75) + max(8, int(upem * 0.03))
                nova_sirka_adv = max(zaklad_adv, potrebna_sirka)
        else:
            stred_akc_x = (bx_min + bx_max) // 2
            spodok_akc_y = by_max + medzera_nad
            mierka_velke = 0.88 if ciel_znak.isupper() else 1.0

            # Skúsime použiť natívny akcent z pôvodného fontu (iba ak má rozumnú veľkosť a výšku naozajstného akcentu!)
            pouzity_nativny = False
            for akc_cp in mapa_akcent_cp.get(typ_akcentu, ()):
                if je_platny_existujuci_glyf(akc_cp) and akc_cp not in nove_mapovania_cmap:
                    akc_meno = cmap_najlepsia[akc_cp]
                    akc_b = zmeraj_hranice(akc_meno)
                    if (
                        akc_b
                        and 4 < (akc_b[3] - akc_b[1]) <= int(upem * 0.42)
                        and akc_b[1] >= int(x_height * 0.45)
                    ):
                        dx = stred_akc_x - ((akc_b[0] + akc_b[2]) // 2)
                        dy = spodok_akc_y - akc_b[1]
                        t_pen = TransformPen(pen_ciel, (1, 0, 0, 1, dx, dy))
                        glyph_set[akc_meno].draw(t_pen)
                        pouzity_nativny = True
                        break

            if not pouzity_nativny:
                _vykresli_geometricke_znamienko(
                    pen_ciel,
                    typ_akcentu,
                    stred_akc_x,
                    spodok_akc_y,
                    max(12, int(hrubka_tahu * mierka_velke)),
                    max(16, int(vyska_akcentu * mierka_velke)),
                )

        hotovy_g = pen_ciel.glyph()
        hotovy_g.recalcBounds(glyf_tabulka)
        lsb_novy = int(getattr(hotovy_g, "xMin", bx_min))
        pridaj_novy_glyf(adobe_meno, hotovy_g, nova_sirka_adv, lsb_novy, ciel_cp)
        pridane_pismena.append(ciel_znak)

    if not nove_mapovania_cmap:
        return ttf_bajty, VysledokDoplneniaFontu(meno_pre_log, "", 0, "")

    tt.setGlyphOrder(poradie_glyfov)

    # Zapíšeme nové znaky do všetkých Unicode cmap podtabuliek (Platform 0 aj Windows Platform 3)
    for podtabulka in tt["cmap"].tables:
        if podtabulka.platformID in (0, 3) and podtabulka.format in (4, 12):
            for cp_novy, meno_nove in nove_mapovania_cmap.items():
                if podtabulka.format == 4 and cp_novy > 0xFFFF:
                    continue
                podtabulka.cmap[cp_novy] = meno_nove

    # Zapneme bit 1 (Latin Extended-A: U+0100..U+017F) v OS/2 tabuľke, aby OS a Unity vedeli o SK/CZ podpore
    if "OS/2" in tt:
        tt["OS/2"].ulUnicodeRange1 |= 1 << 1
        # Aktualizujeme aj usMaxContext / yMax v head/hhea pre čisté vykreslenie vysokých veľkých písmen (Č, Ď, Ť, Ů)
    if "head" in tt and "hhea" in tt:
        vsetky_ymax = [
            int(getattr(glyf_tabulka[m], "yMax", 0))
            for m in nove_mapovania_cmap.values()
            if m in glyf_tabulka
        ]
        if vsetky_ymax:
            max_y = max(vsetky_ymax)
            tt["head"].yMax = max(int(tt["head"].yMax), max_y)
            tt["hhea"].ascender = max(int(tt["hhea"].ascender), min(max_y, int(upem * 1.15)))

    vystup_buf = io.BytesIO()
    tt.save(vystup_buf)
    upravene_bajty = vystup_buf.getvalue()

    overene_cps = precitaj_codepointy_ttf(upravene_bajty)
    chybajuce_po = "".join(ch for ch in SK_CZ_ZNAKY_SPOLU if ord(ch) not in overene_cps)
    return upravene_bajty, VysledokDoplneniaFontu(
        meno_suboru=meno_pre_log,
        pridane_pismena="".join(pridane_pismena),
        pridane_znamienka=pridane_znamienka,
        chybajuce_po_uprave=chybajuce_po,
    )


# ============================================================================
# Unity Font (ClassID 128) a TMP_FontAsset (ClassID 114) pomocné funkcie
# ============================================================================


def _rozober_unity_font_class128(surove: bytes) -> tuple[str, int, int, bytes] | None:
    if len(surove) < 64:
        return None
    meno, start_hladania = citaj_zarovnany_retazec(surove, 0)
    for off in range(start_hladania, len(surove) - 20, 4):
        (dlzka_ttf,) = struct.unpack_from("<i", surove, off)
        if 512 <= dlzka_ttf <= len(surove) - (off + 4):
            magia = surove[off + 4 : off + 8]
            if magia in _SFNT_MAGICS:
                kandidat = surove[off + 4 : off + 4 + dlzka_ttf]
                if _over_a_najdi_sfnt_tabulky(kandidat) is not None:
                    return meno, off, dlzka_ttf, kandidat
    return None


def _vymen_ttf_v_class128(povodne_surove: bytes, nove_ttf_bajty: bytes) -> bytes:
    if _over_a_najdi_sfnt_tabulky(nove_ttf_bajty) is None:
        raise ChybaPrekladaca("Zadaný súbor nie je platný TrueType (.ttf) ani OpenType (.otf) font.")

    rozbor = _rozober_unity_font_class128(povodne_surove)
    if rozbor is None:
        raise ChybaPrekladaca("Cieľový Unity Font (ClassID 128) neobsahuje vložené binárne TTF/OTF dáta (m_FontData).")

    _meno, off, stara_dlzka, _stare_ttf = rozbor
    koniec_stareho_zarovnany = off + 4 + zarovnaj(stara_dlzka, 4)
    prefix = povodne_surove[:off]
    suffix = povodne_surove[koniec_stareho_zarovnany:]

    vystup = bytearray(prefix)
    vystup.extend(struct.pack("<i", len(nove_ttf_bajty)))
    vystup.extend(nove_ttf_bajty)
    padding = (-len(nove_ttf_bajty)) & 3
    if padding:
        vystup.extend(b"\x00" * padding)
    vystup.extend(suffix)
    return bytes(vystup)


def _precitaj_codepointy_tmp_sdf(surove: bytes) -> set[int]:
    codepointy: set[int] = set()
    for off in range(32, len(surove) - 16, 4):
        etype, uni, gidx, scale_bits = struct.unpack_from("<IIII", surove, off)
        if etype == 1 and 0x20 <= uni <= 0xFFFF and gidx < 65535 and 0x3E800000 <= scale_bits <= 0x40800000:
            codepointy.add(uni)
    return codepointy


def _vyhodnot_sk_cz(codepointy: set[int]) -> tuple[str, str]:
    podporovane = "".join(ch for ch in SK_CZ_ZNAKY_SPOLU if ord(ch) in codepointy)
    chybajuce = "".join(ch for ch in SK_CZ_ZNAKY_SPOLU if ord(ch) not in codepointy)
    return podporovane, chybajuce


def _bezpecne_meno_suboru(meno: str) -> str:
    ciste = "".join(ch if (ch.isalnum() or ch in "-_.") else "_" for ch in meno.strip())
    return ciste.strip("_") or "font"


def _skenuj_serialized_pre_fonty(
    rel_cesta: str,
    typ_kontajnera: str,
    uzol_meno: str,
    citac_objektu,
    objekty,
) -> list[tuple[InfoHernyFont, set[int], bytes]]:
    vysledok: list[tuple[InfoHernyFont, set[int], bytes]] = []
    for obj in objekty:
        if obj.class_id == 128:
            surove = citac_objektu(obj)
            rozbor = _rozober_unity_font_class128(surove)
            if rozbor is None:
                continue
            meno, _off, dlzka_ttf, ttf_bajty = rozbor
            cps = precitaj_codepointy_ttf(ttf_bajty)
            podp, chyb = _vyhodnot_sk_cz(cps)
            pripona = ".otf" if ttf_bajty[:4] == b"OTTO" else ".ttf"
            vysledok.append(
                (
                    InfoHernyFont(
                        relativna_cesta=rel_cesta,
                        typ_kontajnera=typ_kontajnera,
                        uzol_v_bundle=uzol_meno,
                        path_id=obj.path_id,
                        meno_fontu=meno,
                        druh_fontu="ttf_otf_class128",
                        pripona_exportu=pripona,
                        velkost_bajtov=dlzka_ttf,
                        pocet_znakov=len(cps),
                        podporovane_sk_cz=podp,
                        chybajuce_sk_cz=chyb,
                    ),
                    cps,
                    ttf_bajty,
                )
            )
        elif obj.class_id == 114 and obj.byte_size >= 800:
            surove_m = citac_objektu(obj)
            meno_m = precitaj_meno_monobehaviour(surove_m)
            if not meno_m or "sdf" not in meno_m.lower():
                continue
            cps_m = _precitaj_codepointy_tmp_sdf(surove_m)
            if not cps_m:
                continue
            podp_m, chyb_m = _vyhodnot_sk_cz(cps_m)
            vysledok.append(
                (
                    InfoHernyFont(
                        relativna_cesta=rel_cesta,
                        typ_kontajnera=typ_kontajnera,
                        uzol_v_bundle=uzol_meno,
                        path_id=obj.path_id,
                        meno_fontu=meno_m,
                        druh_fontu="tmp_sdf_class114",
                        pripona_exportu=".tmp_fontasset.bin",
                        velkost_bajtov=len(surove_m),
                        pocet_znakov=len(cps_m),
                        podporovane_sk_cz=podp_m,
                        chybajuce_sk_cz=chyb_m,
                    ),
                    cps_m,
                    surove_m,
                )
            )
    return vysledok


def _zbieraj_fonty_detailne(
    koren_dat_hry: Path,
    filter_suboru: str | None = None,
) -> list[tuple[InfoHernyFont, set[int], bytes]]:
    koren = koren_dat_hry.resolve()
    najdene: list[tuple[InfoHernyFont, set[int], bytes]] = []

    _ignorovane_dir = {
        ZALOHA_PRIECINOK.lower(),
        "src_sk",
        "fonty_export",
        "fonty_nahrada",
        "__pycache__",
        ".venv",
        "venv",
        "tools",
        "dist",
    }

    for subor in sorted(koren.rglob("*")):
        if not subor.is_file():
            continue
        rel = subor.relative_to(koren)
        if any(p.lower() in _ignorovane_dir for p in rel.parts[:-1]):
            continue
        rel_str = rel.as_posix()
        if filter_suboru and filter_suboru.lower() not in rel_str.lower() and filter_suboru.lower() not in subor.name.lower():
            continue

        meno_male = subor.name.lower()
        if meno_male.endswith(".assets") or meno_male == "globalgamemanagers":
            try:
                hl = analyzuj_hlavicku_assets(subor)
            except ChybaPrekladaca:
                continue
            najdene.extend(
                _skenuj_serialized_pre_fonty(
                    rel_cesta=rel_str,
                    typ_kontajnera="unity_assets",
                    uzol_meno="",
                    citac_objektu=lambda o, s=subor, h=hl: precitaj_objekt_assets(s, h, o),
                    objekty=hl.objekty,
                )
            )
        elif subor.suffix.lower() in (".bundle", ".unity3d"):
            try:
                archiv = nacitaj_unityfs_bundle(subor)
            except ChybaPrekladaca:
                continue
            for uzol in archiv.uzly:
                if uzol.meno.lower().endswith((".ress", ".resource")):
                    continue
                try:
                    hl_u = analyzuj_hlavicku_assets_z_bajtov(uzol.data, uzol.meno)
                except ChybaPrekladaca:
                    continue
                najdene.extend(
                    _skenuj_serialized_pre_fonty(
                        rel_cesta=rel_str,
                        typ_kontajnera="unityfs_bundle",
                        uzol_meno=uzol.meno,
                        citac_objektu=lambda o, d=uzol.data, h=hl_u: d[
                            h.data_offset + o.relative_start : h.data_offset + o.relative_start + o.byte_size
                        ],
                        objekty=hl_u.objekty,
                    )
                )
    return najdene


def analyzuj_fonty_v_priecinku(
    koren_dat_hry: Path,
    filter_suboru: str | None = None,
) -> list[InfoHernyFont]:
    """Vráti prehľad všetkých TTF/OTF a TMP SDF fontov v dátach hry vrátane stavu SK/CZ diakritiky."""
    return [info for info, _cps, _raw in _zbieraj_fonty_detailne(koren_dat_hry, filter_suboru)]


def zjednot_codepointy_hlavnych_fontov(
    koren_dat_hry: Path,
    meno_fontu_filter: str | None = None,
) -> tuple[set[int], str]:
    polozky = _zbieraj_fonty_detailne(koren_dat_hry)
    if meno_fontu_filter:
        hladane = meno_fontu_filter.strip().lower()
        zhodne = [(info, cps) for info, cps, _ in polozky if hladane in info.meno_fontu.lower()]
        if not zhodne:
            raise ChybaPrekladaca(f"Font s názvom obsahujúcim '{meno_fontu_filter}' sa v dátach hry nenašiel.")
        zjednotene: set[int] = set()
        for _, cps in zhodne:
            zjednotene.update(cps)
        mena = ", ".join(info.meno_fontu for info, _ in zhodne)
        return zjednotene, mena

    if not polozky:
        return set(), ""
    zjednotene_vsetky: set[int] = set()
    for _, cps, _ in polozky:
        zjednotene_vsetky.update(cps)
    return zjednotene_vsetky, f"Všetky fonty hry ({len(polozky)} objektov)"


def extrahuj_fonty_hry(
    koren_dat_hry: Path,
    vystupny_priecinok: Path,
    iba_ttf_otf: bool = True,
    automaticky_dopln_sk_cz: bool = False,
    filter_suboru: str | None = None,
) -> list[InfoHernyFont]:
    """
    Vytiahne originálne fonty hry do `vystupny_priecinok` a uloží `manifest_fontov.json`.
    Ak je `automaticky_dopln_sk_cz=True`, hneď do každého extrahovaného TTF fontu pridá
    kompletnú slovenskú aj českú sadu znakov a diakritických znamienok súčasne!
    """
    vystup = vystupny_priecinok.resolve()
    vystup.mkdir(parents=True, exist_ok=True)

    polozky = _zbieraj_fonty_detailne(koren_dat_hry, filter_suboru)
    exportovane: list[InfoHernyFont] = []

    for info, _cps, payload_bajty in polozky:
        if iba_ttf_otf and info.druh_fontu != "ttf_otf_class128":
            continue
        nazov_suboru = f"{_bezpecne_meno_suboru(info.meno_fontu)}_PID{info.path_id}{info.pripona_exportu}"
        zapisovane_bajty = payload_bajty
        if automaticky_dopln_sk_cz and info.druh_fontu == "ttf_otf_class128":
            zapisovane_bajty, _stat = dopln_sk_cz_glyfy_do_ttf_bajtov(payload_bajty, info.meno_fontu)
            nove_cps = precitaj_codepointy_ttf(zapisovane_bajty)
            info.velkost_bajtov = len(zapisovane_bajty)
            info.pocet_znakov = len(nove_cps)
            info.podporovane_sk_cz, info.chybajuce_sk_cz = _vyhodnot_sk_cz(nove_cps)

        ciel = vystup / nazov_suboru
        ciel.write_bytes(zapisovane_bajty)
        info.exportovany_subor = nazov_suboru
        exportovane.append(info)

    manifest = {
        "verzia_manifestu": 1,
        "koren_dat_hry": str(koren_dat_hry.resolve()),
        "vzdy_sk_aj_cz_sucasne": True,
        "poznamka": (
            "Pri úprave a importe fontov sa vždy dopĺňajú slovenské aj české znaky a diakritické znamienka súčasne."
        ),
        "fonty": [asdict(f) for f in exportovane],
    }
    (vystup / FONTY_MANIFEST_SUBOR).write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return exportovane


def dopln_sk_cz_do_priecinka_fontov(priecinok_fontov: Path) -> list[VysledokDoplneniaFontu]:
    """
    Prejde všetky `.ttf`/`.otf` súbory v `priecinok_fontov` a do každého, ktorému chýba čo i len jeden
    slovenský alebo český znak či znamienko, súčasne doplní kompletnú SK + CZ sadu + diakritiku.
    """
    zdroj_dir = priecinok_fontov.resolve()
    if not zdroj_dir.is_dir():
        raise ChybaPrekladaca(f"Priečinok fontov neexistuje: {zdroj_dir}")

    vysledky: list[VysledokDoplneniaFontu] = []
    for subor in sorted(zdroj_dir.iterdir()):
        if not subor.is_file() or subor.suffix.lower() not in (".ttf", ".otf"):
            continue
        povodne = subor.read_bytes()
        upravene, stat = dopln_sk_cz_glyfy_do_ttf_bajtov(povodne, subor.name)
        if upravene != povodne:
            subor.write_bytes(upravene)
        vysledky.append(stat)
    return vysledky


def _potrebuje_doplnit_sk_cz(ttf_bajty: bytes) -> bool:
    cps = precitaj_codepointy_ttf(ttf_bajty)
    for ch in SK_CZ_ZNAKY_SPOLU:
        if ord(ch) not in cps:
            return True
    for ch_z in SAMOSTATNE_DIAKRITICKE_ZNAMIENKA:
        if ord(ch_z) not in cps:
            return True
    return False


def importuj_upravene_fonty(
    pracovny_priecinok: Path,
    priecinok_fontov: Path,
    iba_zmenene: bool = True,
    vzdy_doplnit_sk_cz: bool = True,
) -> list[tuple[str, Path, VysledokDoplneniaFontu | None]]:
    """
    Naimportuje upravené fonty z `priecinok_fontov` späť do herných súborov podľa `manifest_fontov.json`.
    Pri `vzdy_doplnit_sk_cz=True` (predvolené!) automaticky pred zápisom overí a súčasne doplní
    chýbajúce SLOVENSKÉ aj ČESKÉ znaky a diakritiku do každého upravovaného TTF fontu.
    """
    pracovny = pracovny_priecinok.resolve()
    zdroj_dir = priecinok_fontov.resolve()
    manifest_cesta = zdroj_dir / FONTY_MANIFEST_SUBOR
    if not manifest_cesta.is_file():
        raise ChybaPrekladaca(f"Chýba súbor manifestu fontov: {manifest_cesta}")

    manifest = json.loads(manifest_cesta.read_text(encoding="utf-8-sig"))
    koren_hry = Path(manifest["koren_dat_hry"]).resolve()
    zaznamy = [
        InfoHernyFont(**{k: v for k, v in z.items() if k in InfoHernyFont.__dataclass_fields__})
        for z in manifest.get("fonty", [])
    ]

    podla_suboru: dict[str, list[tuple[InfoHernyFont, bytes, VysledokDoplneniaFontu | None]]] = defaultdict(list)
    for info in zaznamy:
        if not info.exportovany_subor:
            continue
        cesta_f = zdroj_dir / info.exportovany_subor
        if not cesta_f.is_file():
            continue
        nove_bajty = cesta_f.read_bytes()
        stat_doplnenia: VysledokDoplneniaFontu | None = None

        if info.druh_fontu == "ttf_otf_class128":
            if _over_a_najdi_sfnt_tabulky(nove_bajty) is None:
                raise ChybaPrekladaca(f"Súbor '{cesta_f.name}' nie je platný TTF/OTF font – import bol zastavený.")
            if vzdy_doplnit_sk_cz and _potrebuje_doplnit_sk_cz(nove_bajty):
                nove_bajty, stat_doplnenia = dopln_sk_cz_glyfy_do_ttf_bajtov(nove_bajty, info.meno_fontu)
                cesta_f.write_bytes(nove_bajty)

        podla_suboru[info.relativna_cesta].append((info, nove_bajty, stat_doplnenia))

    naimportovane: list[tuple[str, Path, VysledokDoplneniaFontu | None]] = []

    for rel_cesta, kandidati_suboru in podla_suboru.items():
        ciel_herny = (koren_hry / rel_cesta).resolve()
        if not ciel_herny.is_file():
            raise ChybaPrekladaca(f"Cieľový herný súbor neexistuje: {ciel_herny}")

        zaloha_cesta = (pracovny / ZALOHA_PRIECINOK / rel_cesta).resolve()
        zaloha_cesta.parent.mkdir(parents=True, exist_ok=True)
        if not zaloha_cesta.is_file():
            shutil.copy2(ciel_herny, zaloha_cesta)

        typ_k = kandidati_suboru[0][0].typ_kontajnera

        if typ_k == "unity_assets":
            hl = analyzuj_hlavicku_assets(ciel_herny)
            nahrady: dict[int, bytes] = {}
            polozky_v_subore: list[tuple[str, VysledokDoplneniaFontu | None]] = []

            for info, nove_bajty, stat_d in kandidati_suboru:
                obj = hl.najdi_podla_pid(info.path_id)
                if obj is None:
                    raise ChybaPrekladaca(f"Font PathID={info.path_id} sa nenašiel v '{rel_cesta}'.")
                stare_obj_bajty = precitaj_objekt_assets(ciel_herny, hl, obj)
                if info.druh_fontu == "ttf_otf_class128":
                    rozbor = _rozober_unity_font_class128(stare_obj_bajty)
                    if rozbor and iba_zmenene and rozbor[3] == nove_bajty:
                        continue
                    nahrady[info.path_id] = _vymen_ttf_v_class128(stare_obj_bajty, nove_bajty)
                    polozky_v_subore.append((info.meno_fontu, stat_d))
                else:
                    if iba_zmenene and stare_obj_bajty == nove_bajty:
                        continue
                    nahrady[info.path_id] = nove_bajty
                    polozky_v_subore.append((info.meno_fontu, stat_d))

            if nahrady:
                prepis_assets_prudovo(ciel_herny, ciel_herny, nahrady)
                for m, st in polozky_v_subore:
                    naimportovane.append((m, ciel_herny, st))

        elif typ_k == "unityfs_bundle":
            archiv = nacitaj_unityfs_bundle(ciel_herny)
            zmeny_uzlov: dict[str, dict[int, bytes]] = defaultdict(dict)
            polozky_b: list[tuple[str, VysledokDoplneniaFontu | None]] = []

            for info, nove_bajty, stat_d in kandidati_suboru:
                uzol = next((u for u in archiv.uzly if u.meno == info.uzol_v_bundle), None)
                if uzol is None:
                    raise ChybaPrekladaca(f"Uzol '{info.uzol_v_bundle}' sa nenašiel v '{rel_cesta}'.")
                hl_u = analyzuj_hlavicku_assets_z_bajtov(uzol.data, uzol.meno)
                obj_u = hl_u.najdi_podla_pid(info.path_id)
                if obj_u is None:
                    raise ChybaPrekladaca(f"Font PathID={info.path_id} chýba v uzle '{uzol.meno}'.")
                stare_u = uzol.data[
                    hl_u.data_offset + obj_u.relative_start : hl_u.data_offset + obj_u.relative_start + obj_u.byte_size
                ]
                if info.druh_fontu == "ttf_otf_class128":
                    rozbor_u = _rozober_unity_font_class128(stare_u)
                    if rozbor_u and iba_zmenene and rozbor_u[3] == nove_bajty:
                        continue
                    zmeny_uzlov[uzol.meno][info.path_id] = _vymen_ttf_v_class128(stare_u, nove_bajty)
                    polozky_b.append((info.meno_fontu, stat_d))
                else:
                    if iba_zmenene and stare_u == nove_bajty:
                        continue
                    zmeny_uzlov[uzol.meno][info.path_id] = nove_bajty
                    polozky_b.append((info.meno_fontu, stat_d))

            if zmeny_uzlov:
                for uzol in archiv.uzly:
                    if uzol.meno in zmeny_uzlov:
                        uzol.data = prepis_assets_v_pamati(uzol.data, zmeny_uzlov[uzol.meno], uzol.meno)
                        uzol.velkost = len(uzol.data)
                prepis_unityfs_bundle(ciel_herny, archiv)
                for m, st in polozky_b:
                    naimportovane.append((m, ciel_herny, st))

    return naimportovane


def automaticky_uprav_a_importuj_fonty_sk_cz(
    pracovny_priecinok: Path,
    koren_dat_hry: Path,
    priecinok_fontov: Path,
    filter_suboru: str | None = None,
) -> tuple[list[VysledokDoplneniaFontu], list[tuple[str, Path, VysledokDoplneniaFontu | None]]]:
    """
    Jednokrokový režim pre komunitné použitie:
      1. Vyextrahuje všetky TTF/OTF fonty hry do `priecinok_fontov`,
      2. Súčasne do nich doplní kompletnú slovenskú AJ českú diakritiku + znamienka,
      3. Vytvorí zálohu herných súborov v `Backup/` a naimportuje vylepšené SK+CZ fonty späť do hry.
    """
    extrahuj_fonty_hry(
        koren_dat_hry=koren_dat_hry,
        vystupny_priecinok=priecinok_fontov,
        iba_ttf_otf=True,
        automaticky_dopln_sk_cz=False,
        filter_suboru=filter_suboru,
    )
    statistiky = dopln_sk_cz_do_priecinka_fontov(priecinok_fontov)
    naimportovane = importuj_upravene_fonty(
        pracovny_priecinok=pracovny_priecinok,
        priecinok_fontov=priecinok_fontov,
        iba_zmenene=True,
        vzdy_doplnit_sk_cz=True,
    )
    return statistiky, naimportovane


def naformatuj_prehlad_fontov(fonty: list[InfoHernyFont]) -> str:
    if not fonty:
        return "V zadanom priečinku sa nenašli žiadne fonty (ClassID 128 ani TMP_FontAsset)."
    celkom_sk_cz = len(SK_CZ_ZNAKY_SPOLU)
    riadky = [f"=== Prehľad herných fontov ({len(fonty)} nájdených) ==="]
    for idx, f in enumerate(fonty, start=1):
        druh_popis = "TTF/OTF (ClassID 128)" if f.druh_fontu == "ttf_otf_class128" else "TMP SDF (ClassID 114)"
        pocet_ok = len(f.podporovane_sk_cz)
        stav_sk = (
            f"100 % SK+CZ ({pocet_ok}/{celkom_sk_cz})"
            if not f.chybajuce_sk_cz
            else f"CHÝBA {len(f.chybajuce_sk_cz)}/{celkom_sk_cz}: {f.chybajuce_sk_cz}"
        )
        riadky.append(
            f"  [{idx:>2}] {f.relativna_cesta} :: '{f.meno_fontu}' [{druh_popis}, PathID={f.path_id}, "
            f"{f.velkost_bajtov} B, ~{f.pocet_znakov} znakov]\n"
            f"       SK+CZ diakritika: {stav_sk}"
        )
    return "\n".join(riadky)
