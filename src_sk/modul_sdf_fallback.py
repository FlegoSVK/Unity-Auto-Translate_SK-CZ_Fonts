"""
Voliteľný modul pre statické `TMP_FontAsset` fonty (napr. `Brawler-Regular SDF   GOLDEN_BEAM`).

Pridáva bezpečný SK+CZ záložný (fallback) font priamo do globálneho `TMP Settings` (`m_fallbackFontAssets`)
v súbore `resources.assets` (bez nutnosti prepisovať 400+ MB `sharedassets0.assets`), s plnou zálohou
a možnosťou okamžitej obnovy bez straty preložených textov alebo nahradených TTF fontov.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import shutil
import struct

from .modely_a_stav import ZALOHA_PRIECINOK, ChybaPrekladaca
from .modul_diakritika import SK_CZ_ZNAKY_SPOLU
from .modul_fonty import (
    _precitaj_codepointy_tmp_sdf,
    _rozober_unity_font_class128,
    _vyhodnot_sk_cz,
    precitaj_codepointy_ttf,
)
from .unity_formaty import (
    HlavickaAssets,
    analyzuj_hlavicku_assets,
    citaj_zarovnany_retazec,
    precitaj_meno_monobehaviour,
    precitaj_objekt_assets,
    prepis_assets_prudovo,
    zarovnaj,
)

__all__ = [
    "SDF_MANIFEST_SUBOR",
    "SDF_REZIM_MANIFEST_SUBOR",
    "InfoTmpFontAsset",
    "InfoTmpSettings",
    "KandidatSdfFallback",
    "VysledokPrepnutiaSdf",
    "analyzuj_sdf_fallback",
    "aplikuj_sdf_fallback",
    "naformatuj_spravu_sdf_fallback",
    "obnov_sdf_fallback",
    "obnov_sdf_rezim",
    "prepni_sdf_na_dynamic",
    "rozober_tmp_font_asset",
    "rozober_tmp_settings",
]

SDF_MANIFEST_SUBOR = "sdf_fallback_manifest.json"
SDF_REZIM_MANIFEST_SUBOR = "sdf_rezim_manifest.json"


@dataclass(slots=True)
class InfoTmpFontAsset:
    """Rozobraná hlavička objektu `TMP_FontAsset` (`m_Version == 1.1.0`)."""

    meno: str
    verzia: str
    family_name: str
    style_name: str
    offset_family: int
    offset_style: int
    atlas_population_mode: int  # 0 = Static, 1 = Dynamic, 2 = DynamicOS
    offset_pop_mode: int
    source_ttf_file_id: int
    source_ttf_path_id: int
    pocet_glyfov: int

    @property
    def nazov_rezimu(self) -> str:
        return {0: "Static", 1: "Dynamic", 2: "DynamicOS"}.get(
            self.atlas_population_mode, f"Neznámy({self.atlas_population_mode})"
        )


@dataclass(slots=True)
class VysledokPrepnutiaSdf:
    """Výsledok prepnutia statického `TMP_FontAsset` na režim `Dynamic` alebo `DynamicOS`."""

    subor_zdroja: str
    relativna_cesta: str
    path_id: int
    meno_fontu: str
    povodny_rezim: str
    novy_rezim: str
    nova_os_rodina: str
    novy_os_styl: str
    pridane_do_tmp_settings: bool = False


@dataclass(slots=True)
class InfoTmpSettings:
    """Rozobrané kľúčové offsety a PPtr odkazy v objekte `TMP Settings`."""

    meno: str
    default_font_pptr: tuple[int, int]
    default_font_path: str
    default_sprite_path: str
    offset_count: int
    pocet_fallbackov: int
    fallback_pptrs: list[tuple[int, int]]


@dataclass(slots=True)
class KandidatSdfFallback:
    """Kandidát na SK+CZ záložný `TMP_FontAsset` font v hre."""

    file_id: int
    path_id: int
    meno_fontu: str
    subor_zdroja: str
    rezim_atlasu: str  # "Dynamic" | "Static" | "DynamicOS" | "Neznámy"
    source_ttf_pid: int
    source_ttf_meno: str
    podporovane_sk_cz_pocet: int
    chybajuce_sk_cz: str
    je_doporuceny: bool = False
    dovod: str = ""


def _najdi_zarovnany_retazec_v_datach(raw: bytes, text: str, start: int = 0) -> int:
    """Nájde offset poľa dĺžky (<i) pre zadaný zarovnaný UTF-8 reťazec v surových bajtoch MonoBehaviour."""
    zakodovany = text.encode("utf-8")
    hladany = struct.pack("<i", len(zakodovany)) + zakodovany
    poz = start
    while True:
        idx = raw.find(hladany, poz)
        if idx < 0:
            return -1
        if idx % 4 == 0:
            koniec = idx + 4 + len(zakodovany)
            zar_koniec = zarovnaj(koniec, 4)
            if zar_koniec <= len(raw) and all(b == 0 for b in raw[koniec:zar_koniec]):
                return idx
        poz = idx + 1


def rozober_tmp_settings(raw: bytes) -> InfoTmpSettings:
    """Rozoberie štruktúru `TMP Settings` a krížovo overí presnú polohu `m_fallbackFontAssets`."""
    if len(raw) < 160:
        raise ChybaPrekladaca("Objekt 'TMP Settings' je príliš malý.")
    meno = precitaj_meno_monobehaviour(raw)
    if meno != "TMP Settings":
        raise ChybaPrekladaca(f"Objekt nie je 'TMP Settings' (nájdené meno: {meno!r}).")

    off_font_path = _najdi_zarovnany_retazec_v_datach(raw, "Fonts & Materials/", 32)
    if off_font_path < 16:
        raise ChybaPrekladaca("V 'TMP Settings' sa nenašla kotva m_defaultFontAssetPath ('Fonts & Materials/').")

    off_sprite_path = _najdi_zarovnany_retazec_v_datach(raw, "Sprite Assets/", off_font_path + 24)
    if off_sprite_path < off_font_path + 24:
        raise ChybaPrekladaca("V 'TMP Settings' sa nenašla kotva m_defaultSpriteAssetPath ('Sprite Assets/').")

    font_path, koniec_font_path = citaj_zarovnany_retazec(raw, off_font_path)
    sprite_path, _ = citaj_zarovnany_retazec(raw, off_sprite_path)

    # m_defaultFontAsset (PPtr: fileID i32, pathID i64 = 12 B) leží bezprostredne pred m_defaultFontAssetPath
    def_fid, def_pid = struct.unpack_from("<iq", raw, off_font_path - 12)

    # Medzi koniec_font_path a off_sprite_path sú nastavenia (36..44 B), potom int32 count,
    # potom count * 12 B PPtr, potom 20 B (m_matchMaterialPreset/bools + m_defaultSpriteAsset PPtr) pred sprite_path.
    najdeny_offset_count = -1
    najdeny_count = -1
    for posun in (40, 36, 44, 32, 48):
        cand_off = koniec_font_path + posun
        if cand_off + 4 + 20 > off_sprite_path:
            continue
        (cand_count,) = struct.unpack_from("<i", raw, cand_off)
        if 0 <= cand_count <= 256 and cand_off + 4 + cand_count * 12 + 20 == off_sprite_path:
            najdeny_offset_count = cand_off
            najdeny_count = cand_count
            break

    if najdeny_offset_count < 0:
        raise ChybaPrekladaca(
            "Nepodarilo sa jednoznačne overiť hranice poľa m_fallbackFontAssets v 'TMP Settings'."
        )

    fallback_pptrs: list[tuple[int, int]] = []
    p_kurzor = najdeny_offset_count + 4
    for _ in range(najdeny_count):
        fid, pid = struct.unpack_from("<iq", raw, p_kurzor)
        fallback_pptrs.append((fid, pid))
        p_kurzor += 12

    return InfoTmpSettings(
        meno=meno,
        default_font_pptr=(def_fid, def_pid),
        default_font_path=font_path,
        default_sprite_path=sprite_path,
        offset_count=najdeny_offset_count,
        pocet_fallbackov=najdeny_count,
        fallback_pptrs=fallback_pptrs,
    )


def _najdi_assets_subory(koren: Path, filter_suboru: str | None = None) -> list[Path]:
    """Vráti zoznam `.assets` súborov (prioritne `resources.assets`), vynechá zálohy a pracovné priečinky."""
    ignorovat = {
        ZALOHA_PRIECINOK.lower(),
        "src_sk",
        "fonty_export",
        "fonty_nahrada",
        "fonty_bitmap_export",
    }
    vsetky = sorted(koren.rglob("*.assets"))
    kandidati_subory: list[Path] = []
    res_hlavny = koren / "resources.assets"
    if res_hlavny.is_file():
        kandidati_subory.append(res_hlavny)
    for subor in vsetky:
        if subor == res_hlavny:
            continue
        rel = subor.relative_to(koren)
        if any(p.lower() in ignorovat for p in rel.parts[:-1]):
            continue
        kandidati_subory.append(subor)
    if filter_suboru:
        f = filter_suboru.lower()
        kandidati_subory = [s for s in kandidati_subory if f in s.name.lower() or f in s.relative_to(koren).as_posix().lower()]
    return kandidati_subory


def _zapis_zarovnany_retazec_bytes(text: str) -> bytes:
    """Zakóduje UTF-8 reťazec vo formáte Unity (<i len + bajty + 4B zarovnanie nulami)."""
    b = text.encode("utf-8")
    pad = (4 - (len(b) % 4)) % 4
    return struct.pack("<i", len(b)) + b + (b"\x00" * pad)


def _uprav_zarovnany_retazec(raw: bytes, offset_retazca: int, novy_text: str) -> tuple[bytes, int]:
    """Nahradí zarovnaný reťazec na zadanom offsete a vráti (nové bajty, posun dĺžky)."""
    stary_text, koniec = citaj_zarovnany_retazec(raw, offset_retazca)
    _ = stary_text
    stara_dlzka = koniec - offset_retazca
    novy_blok = _zapis_zarovnany_retazec_bytes(novy_text)
    delta = len(novy_blok) - stara_dlzka
    return raw[:offset_retazca] + novy_blok + raw[koniec:], delta


def rozober_tmp_font_asset(raw: bytes) -> InfoTmpFontAsset | None:
    """
    Rozoberie presnú štruktúru `TMP_FontAsset` (`m_Version == '1.1.0'`) vrátane
    `m_FaceInfo.familyName`, `styleName`, `m_SourceFontFile` a `m_AtlasPopulationMode`.
    Vráti `None`, ak objekt nezodpovedá overenému rozloženiu.
    """
    if len(raw) < 420:
        return None
    try:
        meno, p = citaj_zarovnany_retazec(raw, 28)
        if not meno:
            return None
        verzia, p = citaj_zarovnany_retazec(raw, p)
        if verzia != "1.1.0":
            return None
        p += 4  # m_FaceInfo.faceIndex
        offset_family = p
        family_name, p = citaj_zarovnany_retazec(raw, p)
        offset_style = p
        style_name, p = citaj_zarovnany_retazec(raw, p)

        guids: list[int] = []
        scan = p
        while scan < min(len(raw) - 40, p + 420):
            (slen,) = struct.unpack_from("<i", raw, scan)
            if slen == 32 and all(chr(b) in "0123456789abcdef" for b in raw[scan + 4 : scan + 36]):
                guids.append(scan)
                scan += 36
            else:
                scan += 4
        if len(guids) < 3:
            return None

        q = guids[2] + 36
        _ref_font_guid, q = citaj_zarovnany_retazec(raw, q)
        _ref_text_guid, q = citaj_zarovnany_retazec(raw, q)
        q += 12  # fontStyle (i32), renderMode (i32), includeFontFeatures (i32)
        if q + 12 > len(raw):
            return None
        src_fid, src_pid = struct.unpack_from("<iq", raw, q)
        q += 12
        _src_path, q = citaj_zarovnany_retazec(raw, q)
        if q + 12 > len(raw):
            return None

        offset_pop_mode = q
        pop_mode, internal_dyn_os, glyph_cnt = struct.unpack_from("<3i", raw, q)
        if pop_mode not in (0, 1, 2) or internal_dyn_os not in (0, 1) or not (0 <= glyph_cnt <= 200_000):
            return None

        return InfoTmpFontAsset(
            meno=meno,
            verzia=verzia,
            family_name=family_name,
            style_name=style_name,
            offset_family=offset_family,
            offset_style=offset_style,
            atlas_population_mode=pop_mode,
            offset_pop_mode=offset_pop_mode,
            source_ttf_file_id=src_fid,
            source_ttf_path_id=src_pid,
            pocet_glyfov=glyph_cnt,
        )
    except Exception:
        return None


def _zisti_rezim_a_ttf_tmp_fontu(
    raw: bytes,
    ttf_mapa: dict[int, tuple[str, set[int]]],
) -> tuple[str, int, str, set[int]]:
    """Zistí (rezim_atlasu, source_ttf_pid, source_ttf_meno, codepointy) jedného `TMP_FontAsset`."""
    info = rozober_tmp_font_asset(raw)
    if info is not None:
        rezim = info.nazov_rezimu
        if info.atlas_population_mode == 2:
            # DynamicOS používa systémový OS font priamo za behu hry (kompletná SK+CZ podpora pre Arial/Segoe UI/Roboto)
            os_cps = {ord(z) for z in SK_CZ_ZNAKY_SPOLU} | _precitaj_codepointy_tmp_sdf(raw)
            return rezim, 0, f"OS:{info.family_name}", os_cps
        if info.source_ttf_file_id == 0 and info.source_ttf_path_id in ttf_mapa:
            ttf_nm, ttf_cps = ttf_mapa[info.source_ttf_path_id]
            return rezim, info.source_ttf_path_id, ttf_nm, ttf_cps
        return rezim, info.source_ttf_path_id, "", _precitaj_codepointy_tmp_sdf(raw)
    return "Static", 0, "", _precitaj_codepointy_tmp_sdf(raw)


def _najdi_tmp_settings_subor(koren_dat_hry: Path) -> tuple[Path, HlavickaAssets, int, bytes]:
    koren = koren_dat_hry.resolve()
    kandidati_subory = _najdi_assets_subory(koren)

    for subor in kandidati_subory:
        try:
            hl = analyzuj_hlavicku_assets(subor)
        except ChybaPrekladaca:
            continue
        for obj in hl.objekty:
            if obj.class_id == 114 and 160 <= obj.byte_size <= 4096:
                raw = precitaj_objekt_assets(subor, hl, obj)
                if precitaj_meno_monobehaviour(raw) == "TMP Settings":
                    return subor, hl, obj.path_id, raw

    raise ChybaPrekladaca(f"V priečinku '{koren}' sa nenašiel objekt 'TMP Settings' (ClassID 114).")


def _vyries_externy_tmp_font(
    koren: Path,
    hl_zdroja: Path,
    file_id: int,
    path_id: int,
    ttf_mapa: dict[int, tuple[str, set[int]]],
) -> KandidatSdfFallback | None:
    if path_id == 0:
        return None
    prehladavane = [hl_zdroja] + [
        p for p in sorted(koren.glob("*.assets")) if p != hl_zdroja
    ]
    for subor in prehladavane:
        try:
            hl = analyzuj_hlavicku_assets(subor)
        except ChybaPrekladaca:
            continue
        obj = hl.najdi_podla_pid(path_id)
        if obj is None or obj.class_id != 114 or obj.byte_size < 400:
            continue
        raw = precitaj_objekt_assets(subor, hl, obj)
        meno = precitaj_meno_monobehaviour(raw)
        if not meno:
            continue
        rezim, ttf_pid, ttf_meno, cps = _zisti_rezim_a_ttf_tmp_fontu(raw, ttf_mapa if subor == hl_zdroja else {})
        podp, chyb = _vyhodnot_sk_cz(cps)
        if not podp and not chyb:
            continue
        return KandidatSdfFallback(
            file_id=file_id,
            path_id=path_id,
            meno_fontu=meno,
            subor_zdroja=subor.name,
            rezim_atlasu=rezim,
            source_ttf_pid=ttf_pid,
            source_ttf_meno=ttf_meno,
            podporovane_sk_cz_pocet=len(podp),
            chybajuce_sk_cz=chyb,
        )
    return None


def analyzuj_sdf_fallback(
    koren_dat_hry: Path,
) -> tuple[Path, int, InfoTmpSettings, list[KandidatSdfFallback]]:
    """
    Nájde `TMP Settings`, rozoberie aktuálne `m_fallbackFontAssets` a zostaví rebríček
    vhodných SK+CZ kandidátov (lokálne `Dynamic` fonty v `resources.assets` aj `m_defaultFontAsset`).
    """
    koren = koren_dat_hry.resolve()
    subor_set, hl_set, pid_set, raw_set = _najdi_tmp_settings_subor(koren)
    info_set = rozober_tmp_settings(raw_set)

    # Nazbierame všetky lokálne TTF fonty (ClassID 128) v tom istom súbore ako TMP Settings
    ttf_mapa: dict[int, tuple[str, set[int]]] = {}
    for o in hl_set.objekty:
        if o.class_id == 128:
            raw_ttf = precitaj_objekt_assets(subor_set, hl_set, o)
            rozbor = _rozober_unity_font_class128(raw_ttf)
            if rozbor:
                ttf_mapa[o.path_id] = (rozbor[0], precitaj_codepointy_ttf(rozbor[3]))

    kandidati: list[KandidatSdfFallback] = []
    videne: set[tuple[int, int]] = set()

    # 1. Lokálne TMP_FontAsset objekty v tom istom súbore (fileID=0)
    for o in hl_set.objekty:
        if o.class_id == 114 and o.byte_size >= 800:
            raw_m = precitaj_objekt_assets(subor_set, hl_set, o)
            meno_m = precitaj_meno_monobehaviour(raw_m)
            if not meno_m or ("sdf" not in meno_m.lower() and "font" not in meno_m.lower()):
                continue
            rezim, ttf_pid, ttf_meno, cps = _zisti_rezim_a_ttf_tmp_fontu(raw_m, ttf_mapa)
            podp, chyb = _vyhodnot_sk_cz(cps)
            if not cps:
                continue
            videne.add((0, o.path_id))
            kandidati.append(
                KandidatSdfFallback(
                    file_id=0,
                    path_id=o.path_id,
                    meno_fontu=meno_m,
                    subor_zdroja=subor_set.name,
                    rezim_atlasu=rezim,
                    source_ttf_pid=ttf_pid,
                    source_ttf_meno=ttf_meno,
                    podporovane_sk_cz_pocet=len(podp),
                    chybajuce_sk_cz=chyb,
                )
            )

    # 2. Default Font Asset z TMP Settings (môže byť v inom súbore, napr. sharedassets0.assets -> NotoSerif)
    def_fid, def_pid = info_set.default_font_pptr
    if (def_fid, def_pid) not in videne and def_pid != 0:
        ext = _vyries_externy_tmp_font(koren, subor_set, def_fid, def_pid, ttf_mapa)
        if ext is not None:
            kandidati.append(ext)
            videne.add((def_fid, def_pid))

    # Ohodnotíme najlepšieho kandidáta so 40/40 SK+CZ (priorita: Dynamic s 40/40 SK+CZ TTF, potom DynamicOS, potom 40/40 Static)
    plne_sk_cz = [k for k in kandidati if not k.chybajuce_sk_cz]
    if plne_sk_cz:
        def skore(k: KandidatSdfFallback) -> tuple[int, int, int, int, int]:
            je_dyn_alebo_os = 0 if k.rezim_atlasu in ("Dynamic", "DynamicOS") else 1
            je_cisty_dyn = 0 if k.rezim_atlasu == "Dynamic" else 1
            je_bezny = 0 if ("roboto" in k.meno_fontu.lower() or "sans" in k.meno_fontu.lower() or "serif" in k.meno_fontu.lower()) else 1
            nie_condensed = 0 if ("highway" not in k.meno_fontu.lower() and "bangers" not in k.meno_fontu.lower()) else 1
            return (je_dyn_alebo_os, je_cisty_dyn, je_bezny, nie_condensed, k.path_id)

        najlepsi = sorted(plne_sk_cz, key=skore)[0]
        najlepsi.je_doporuceny = True
        najlepsi.dovod = (
            f"odporúčaný ({najlepsi.rezim_atlasu}, 40/40 SK+CZ"
            + (f" cez '{najlepsi.source_ttf_meno}'" if najlepsi.source_ttf_meno else "")
            + ")"
        )

    return subor_set, pid_set, info_set, kandidati


def naformatuj_spravu_sdf_fallback(
    subor_set: Path,
    pid_set: int,
    info_set: InfoTmpSettings,
    kandidati: list[KandidatSdfFallback],
) -> str:
    """Prehľadný slovenský výpis stavu `TMP Settings` a dostupných SK+CZ fallback kandidátov."""
    riadky = [
        f"=== Analýza statických TMP SDF fontov a TMP Settings ({subor_set.name}, PID={pid_set}) ===",
        f"  Predvolený TMP font (m_defaultFontAsset): fileID={info_set.default_font_pptr[0]}, pathID={info_set.default_font_pptr[1]}",
        f"  Aktuálne fallbacky ({info_set.pocet_fallbackov}): {info_set.fallback_pptrs}",
        "",
        "  Dostupní kandidáti pre globálny SK+CZ SDF fallback:",
    ]
    for k in kandidati:
        hv = "* " if k.je_doporuceny else "  "
        stav = (
            f"100 % SK+CZ ({k.podporovane_sk_cz_pocet}/{len(SK_CZ_ZNAKY_SPOLU)})"
            if not k.chybajuce_sk_cz
            else f"chýba {len(k.chybajuce_sk_cz)}/{len(SK_CZ_ZNAKY_SPOLU)}: {k.chybajuce_sk_cz}"
        )
        zdroj_ttf = f", TTF='{k.source_ttf_meno}' (PID {k.source_ttf_pid})" if k.source_ttf_pid else ""
        dovod_txt = f"  <-- {k.dovod}" if k.dovod else ""
        riadky.append(
            f"  {hv}(fileID={k.file_id}, pathID={k.path_id:<5}) {k.meno_fontu:<32} "
            f"[{k.rezim_atlasu}{zdroj_ttf}] | {stav}{dovod_txt}"
        )
    return "\n".join(riadky)


def aplikuj_sdf_fallback(
    pracovny_priecinok: Path,
    koren_dat_hry: Path,
    ciel_file_id: int | None = None,
    ciel_path_id: int | None = None,
    len_analyza: bool = False,
) -> tuple[InfoTmpSettings, KandidatSdfFallback, bool]:
    """
    Pridá SK+CZ-kompletný `TMP_FontAsset` na prvú pozíciu `m_fallbackFontAssets` v `TMP Settings`.
    Nezasahuje do `sharedassets0.assets` a vytvára zálohu `resources.assets` v `Backup/`.
    Vráti trojicu: (aktualizované InfoTmpSettings, zvolený KandidatSdfFallback, ci_sa_zapisalo).
    """
    pracovny = pracovny_priecinok.resolve()
    koren = koren_dat_hry.resolve()
    subor_set, pid_set, info_set, kandidati = analyzuj_sdf_fallback(koren)

    if ciel_path_id is not None:
        zhody = [
            k
            for k in kandidati
            if k.path_id == ciel_path_id and (ciel_file_id is None or k.file_id == ciel_file_id)
        ]
        if not zhody:
            raise ChybaPrekladaca(
                f"Zvolený SDF kandidát (fileID={ciel_file_id}, pathID={ciel_path_id}) sa v hre nenašiel."
            )
        vybrany = zhody[0]
    else:
        doporuceni = [k for k in kandidati if k.je_doporuceny]
        if not doporuceni:
            raise ChybaPrekladaca(
                "V hre sa nenašiel žiadny Dynamic ani Static TMP_FontAsset so 100 % SK+CZ pokrytím. "
                "Najprv nahraďte alebo doplňte TTF fonty (voľba 1 v 5_NAHRADIT_FONTY.bat)."
            )
        vybrany = doporuceni[0]

    if vybrany.chybajuce_sk_cz:
        raise ChybaPrekladaca(
            f"Zvolený SDF fallback '{vybrany.meno_fontu}' nemá kompletnú SK+CZ sadu "
            f"(chýba: {vybrany.chybajuce_sk_cz}). Najprv nahraďte zdrojový TTF font za Roboto."
        )

    if len_analyza:
        return info_set, vybrany, False

    hl_aktualna = analyzuj_hlavicku_assets(subor_set)
    obj_set = hl_aktualna.najdi_podla_pid(pid_set)
    if obj_set is None:
        raise ChybaPrekladaca(f"Objekt 'TMP Settings' (PID={pid_set}) sa stratil zo súboru '{subor_set.name}'.")
    raw_set = precitaj_objekt_assets(subor_set, hl_aktualna, obj_set)
    aktualne_info = rozober_tmp_settings(raw_set)

    novy_pptr = (vybrany.file_id, vybrany.path_id)
    if novy_pptr in aktualne_info.fallback_pptrs:
        return aktualne_info, vybrany, False

    rel_cesta = subor_set.relative_to(koren).as_posix()
    zaloha_cesta = (pracovny / ZALOHA_PRIECINOK / rel_cesta).resolve()
    zaloha_cesta.parent.mkdir(parents=True, exist_ok=True)
    if not zaloha_cesta.is_file():
        shutil.copy2(subor_set, zaloha_cesta)

    # Vložíme nový PPtr na začiatok m_fallbackFontAssets, aby mal najvyššiu prioritu pre všetky statické SDF fonty
    off_cnt = aktualne_info.offset_count
    novy_pocet = aktualne_info.pocet_fallbackov + 1
    novy_raw = bytearray()
    novy_raw.extend(raw_set[:off_cnt])
    novy_raw.extend(struct.pack("<i", novy_pocet))
    novy_raw.extend(struct.pack("<iq", vybrany.file_id, vybrany.path_id))
    novy_raw.extend(raw_set[off_cnt + 4 :])

    prepis_assets_prudovo(subor_set, subor_set, {pid_set: bytes(novy_raw)})

    manifest_cesta = pracovny / SDF_MANIFEST_SUBOR
    manifest_data = {
        "koren_dat_hry": str(koren),
        "relativna_cesta": rel_cesta,
        "tmp_settings_pid": pid_set,
        "pridany_fallback": asdict(vybrany),
    }
    manifest_cesta.write_text(json.dumps(manifest_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    overene_info = rozober_tmp_settings(bytes(novy_raw))
    return overene_info, vybrany, True


def obnov_sdf_fallback(pracovny_priecinok: Path) -> Path:
    """Obnoví pôvodný objekt `TMP Settings` zo zálohy `Backup/` bez straty preložených textov alebo TTF fontov."""
    pracovny = pracovny_priecinok.resolve()
    manifest_cesta = pracovny / SDF_MANIFEST_SUBOR
    if not manifest_cesta.is_file():
        raise ChybaPrekladaca(f"Chýba '{SDF_MANIFEST_SUBOR}' – nie je čo obnovovať.")

    manifest = json.loads(manifest_cesta.read_text(encoding="utf-8"))
    koren = Path(manifest["koren_dat_hry"]).resolve()
    rel = manifest["relativna_cesta"]
    pid_set = int(manifest["tmp_settings_pid"])

    zaloha = (pracovny / ZALOHA_PRIECINOK / rel).resolve()
    ciel = (koren / rel).resolve()
    if not zaloha.is_file():
        raise ChybaPrekladaca(f"Chýba záložný súbor: {zaloha}")
    if not ciel.is_file():
        raise ChybaPrekladaca(f"Chýba cieľový herný súbor: {ciel}")

    hl_z = analyzuj_hlavicku_assets(zaloha)
    obj_z = hl_z.najdi_podla_pid(pid_set)
    if obj_z is None:
        raise ChybaPrekladaca(f"Objekt 'TMP Settings' (PID={pid_set}) sa nenašiel v zálohe '{zaloha.name}'.")
    povodny_raw = precitaj_objekt_assets(zaloha, hl_z, obj_z)

    prepis_assets_prudovo(ciel, ciel, {pid_set: povodny_raw})
    manifest_cesta.unlink()
    return ciel


def _inferuj_os_styl(meno_fontu: str, povodny_styl: str) -> str:
    n = meno_fontu.lower()
    s = povodny_styl.lower()
    if "bold" in n and "italic" in n:
        return "Bold Italic"
    if "bold" in n or "bold" in s:
        return "Bold"
    if "italic" in n or "italic" in s:
        return "Italic"
    return "Regular"


def prepni_sdf_na_dynamic(
    pracovny_priecinok: Path,
    koren_dat_hry: Path,
    ciel_path_id: int | None = None,
    filter_suboru: str | None = None,
    rezim: str = "auto",
    os_rodina: str = "Arial",
    os_styl: str | None = None,
    pridat_do_tmp_settings: bool = False,
    len_analyza: bool = False,
) -> VysledokPrepnutiaSdf:
    """
    Prepne vybraný statický `TMP_FontAsset` (`Static`, 0) na `Dynamic` (1) alebo `DynamicOS` (2),
    čím odblokuje SK+CZ diakritiku aj v hrách bez existujúceho dynamického SK+CZ fallback fontu.
    Všetky pôvodné bajty zálohuje do `Backup/` a ukladá manifest `sdf_rezim_manifest.json`.
    """
    if rezim not in ("auto", "dynamic", "dynamic_os"):
        raise ChybaPrekladaca(f"Neznámy cieľový režim SDF: '{rezim}' (podporované: auto, dynamic, dynamic_os).")

    pracovny = pracovny_priecinok.resolve()
    koren = koren_dat_hry.resolve()
    subory = _najdi_assets_subory(koren, filter_suboru=filter_suboru)
    if not subory:
        raise ChybaPrekladaca(f"V '{koren}' sa nenašli žiadne .assets súbory.")

    kandidati: list[tuple[tuple[int, int, int, int], Path, int, bytes, InfoTmpFontAsset]] = []
    for subor in subory:
        try:
            hl = analyzuj_hlavicku_assets(subor)
        except ChybaPrekladaca:
            continue
        for obj in hl.objekty:
            if obj.class_id != 114 or obj.byte_size < 420:
                continue
            if ciel_path_id is not None and obj.path_id != ciel_path_id:
                continue
            raw = precitaj_objekt_assets(subor, hl, obj)
            info = rozober_tmp_font_asset(raw)
            if info is None:
                continue
            if ciel_path_id is None and info.atlas_population_mode != 0:
                continue
            cps = _precitaj_codepointy_tmp_sdf(raw)
            _podp, chyb = _vyhodnot_sk_cz(cps)
            je_res = 0 if subor.name.lower() == "resources.assets" else 1
            ma_chyb = 0 if chyb else 1
            ma_ttf = 0 if info.source_ttf_path_id != 0 else 1
            je_bezny = 0 if any(k in info.meno.lower() for k in ("sans", "roboto", "serif", "fallback")) else 1
            kandidati.append(((je_res, ma_chyb, ma_ttf, je_bezny), subor, obj.path_id, raw, info))

    if not kandidati:
        if ciel_path_id is not None:
            raise ChybaPrekladaca(
                f"Objekt TMP_FontAsset (pathID={ciel_path_id}) sa nenašiel alebo nemá rozpoznanú verziu 1.1.0."
            )
        raise ChybaPrekladaca("Nenašiel sa žiadny statický TMP_FontAsset (v1.1.0) vhodný na prepnutie.")

    kandidati.sort(key=lambda pol: pol[0])
    _, subor_ciel, pid_ciel, raw_ciel, info_ciel = kandidati[0]

    if rezim == "dynamic":
        if info_ciel.source_ttf_path_id == 0:
            raise ChybaPrekladaca(
                f"Font '{info_ciel.meno}' (PID={pid_ciel}) nemá pripojený m_SourceFontFile TTF. "
                "Prepnite ho do režimu 'dynamic_os' (alebo použite 'auto')."
            )
        ciel_pop_mode = 1
    elif rezim == "dynamic_os":
        ciel_pop_mode = 2
    else:
        ciel_pop_mode = 1 if info_ciel.source_ttf_path_id != 0 else 2

    ciel_styl = os_styl or _inferuj_os_styl(info_ciel.meno, info_ciel.style_name)
    rel_cesta = subor_ciel.relative_to(koren).as_posix()

    vysledok = VysledokPrepnutiaSdf(
        subor_zdroja=subor_ciel.name,
        relativna_cesta=rel_cesta,
        path_id=pid_ciel,
        meno_fontu=info_ciel.meno,
        povodny_rezim=info_ciel.nazov_rezimu,
        novy_rezim="Dynamic" if ciel_pop_mode == 1 else "DynamicOS",
        nova_os_rodina=os_rodina if ciel_pop_mode == 2 else info_ciel.family_name,
        novy_os_styl=ciel_styl if ciel_pop_mode == 2 else info_ciel.style_name,
        pridane_do_tmp_settings=False,
    )
    if len_analyza:
        return vysledok

    novy_raw = raw_ciel
    offset_pop = info_ciel.offset_pop_mode
    if ciel_pop_mode == 2:
        novy_raw, d1 = _uprav_zarovnany_retazec(novy_raw, info_ciel.offset_family, os_rodina)
        novy_raw, d2 = _uprav_zarovnany_retazec(novy_raw, info_ciel.offset_style + d1, ciel_styl)
        offset_pop += d1 + d2

    buf = bytearray(novy_raw)
    struct.pack_into("<i", buf, offset_pop, ciel_pop_mode)

    # Rýchla krížová kontrola prepísaného TMP_FontAsset pred zápisom na disk
    overenie = rozober_tmp_font_asset(bytes(buf))
    if overenie is None or overenie.atlas_population_mode != ciel_pop_mode:
        raise ChybaPrekladaca(f"Interná kontrola prepnutia SDF fontu '{info_ciel.meno}' zlyhala.")

    zaloha_cesta = (pracovny / ZALOHA_PRIECINOK / rel_cesta).resolve()
    zaloha_cesta.parent.mkdir(parents=True, exist_ok=True)
    if not zaloha_cesta.is_file():
        shutil.copy2(subor_ciel, zaloha_cesta)

    prepis_assets_prudovo(subor_ciel, subor_ciel, {pid_ciel: bytes(buf)})

    manifest_cesta = pracovny / SDF_REZIM_MANIFEST_SUBOR
    zaznamy: list[dict[str, object]] = []
    if manifest_cesta.is_file():
        try:
            stary = json.loads(manifest_cesta.read_text(encoding="utf-8"))
            if stary.get("koren_dat_hry") == str(koren):
                zaznamy = list(stary.get("upravene_sdf", []))
        except Exception:
            zaznamy = []
    zaznamy = [z for z in zaznamy if not (z.get("relativna_cesta") == rel_cesta and z.get("path_id") == pid_ciel)]
    zaznamy.append(asdict(vysledok))
    manifest_cesta.write_text(
        json.dumps({"koren_dat_hry": str(koren), "upravene_sdf": zaznamy}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    if pridat_do_tmp_settings:
        try:
            subor_set, _pid_set, _info_set, _kand = analyzuj_sdf_fallback(koren)
            if subor_set.resolve() == subor_ciel.resolve():
                _info_n, _vyb, zap = aplikuj_sdf_fallback(
                    pracovny_priecinok=pracovny,
                    koren_dat_hry=koren,
                    ciel_file_id=0,
                    ciel_path_id=pid_ciel,
                )
                vysledok.pridane_do_tmp_settings = zap or True
        except ChybaPrekladaca:
            pass

    return vysledok


def obnov_sdf_rezim(pracovny_priecinok: Path) -> list[str]:
    """Obnoví všetky zmenené `TMP_FontAsset` objekty zo zálohy `Backup/` bez straty prekladov."""
    pracovny = pracovny_priecinok.resolve()
    manifest_cesta = pracovny / SDF_REZIM_MANIFEST_SUBOR
    if not manifest_cesta.is_file():
        raise ChybaPrekladaca(f"Chýba '{SDF_REZIM_MANIFEST_SUBOR}' – nie je čo obnovovať.")

    manifest = json.loads(manifest_cesta.read_text(encoding="utf-8"))
    koren = Path(manifest["koren_dat_hry"]).resolve()
    zaznamy = list(manifest.get("upravene_sdf", []))
    if not zaznamy:
        manifest_cesta.unlink()
        return []

    podla_suboru: dict[str, list[dict[str, object]]] = {}
    for z in zaznamy:
        podla_suboru.setdefault(str(z["relativna_cesta"]), []).append(z)

    obnovene: list[str] = []
    for rel, polozky in podla_suboru.items():
        zaloha = (pracovny / ZALOHA_PRIECINOK / rel).resolve()
        ciel = (koren / rel).resolve()
        if not zaloha.is_file():
            raise ChybaPrekladaca(f"Chýba záložný súbor: {zaloha}")
        if not ciel.is_file():
            raise ChybaPrekladaca(f"Chýba cieľový súbor: {ciel}")
        hl_z = analyzuj_hlavicku_assets(zaloha)
        nahrady: dict[int, bytes] = {}
        for pol in polozky:
            pid = int(pol["path_id"])
            obj_z = hl_z.najdi_podla_pid(pid)
            if obj_z is None:
                raise ChybaPrekladaca(f"Objekt TMP_FontAsset (PID={pid}) chýba v zálohe '{zaloha.name}'.")
            nahrady[pid] = precitaj_objekt_assets(zaloha, hl_z, obj_z)
            obnovene.append(f"{rel} :: {pol.get('meno_fontu', pid)} (PID={pid})")
        prepis_assets_prudovo(ciel, ciel, nahrady)

    manifest_cesta.unlink()
    return obnovene
