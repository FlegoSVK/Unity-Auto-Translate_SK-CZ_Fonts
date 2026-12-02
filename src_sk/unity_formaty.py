"""Binárny a textový engine pre Unity SerializedFile (v9–v22 / Unity 6), TextAsset, MonoBehaviour a UnityFS."""

from __future__ import annotations

import csv
from dataclasses import dataclass
import io
import json
import lzma
import os
from pathlib import Path
import re
import struct
import time
from typing import Any
import xml.etree.ElementTree as ET

from .modely_a_stav import ChybaPrekladaca

__all__ = [
    "HlavickaAssets",
    "MonoRetazec",
    "ObjektAssets",
    "RozobranyObsahTextu",
    "UnityFSArchiv",
    "analyzuj_hlavicku_assets",
    "escapuj_riadok",
    "nacitaj_unityfs_bundle",
    "najdi_retazce_monobehaviour",
    "odescapuj_riadok",
    "precitaj_meno_monobehaviour",
    "precitaj_objekt_assets",
    "prepis_assets_prudovo",
    "prepis_retazce_monobehaviour",
    "prepis_unityfs_bundle",
    "rozober_strukturovany_text",
    "rozober_textasset",
    "zarovnaj",
    "zostav_strukturovany_text",
    "zostav_textasset",
]

VELKOST_PRUDOVEHO_BLOKU = 4 * 1024 * 1024  # 4 MiB pre šetrné kopírovanie veľkých .assets súborov
VELKOST_UNITYFS_BLOKU = 128 * 1024  # 128 KiB bloky pri LZ4 kompresii UnityFS

_GUID_VZOR = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_IBA_CISLO_VZOR = re.compile(r"^[+-]?\d+(?:[.,]\d+)?%?$")
_META_KLUCE_JSON = frozenset(
    {
        "id",
        "guid",
        "uuid",
        "key",
        "code",
        "gt_code",
        "lang_code",
        "language_code",
        "locale",
        "iso",
        "version",
        "type",
        "icon",
        "sprite",
        "prefab",
        "sound",
        "audio",
    }
)
_TECHNICKE_XML_TAGY = frozenset(
    {"id", "guid", "key", "code", "style", "script", "config", "meta", "asset", "color"}
)


def zarovnaj(hodnota: int, hranica: int = 4) -> int:
    """Zarovná celočíselný offset nahor na zadanú mocninu dvojky (4 alebo 8 bajtov)."""
    maska = hranica - 1
    return (hodnota + maska) & ~maska


def escapuj_riadok(text: str) -> str:
    """Prevedie viacriadkový reťazec na bezpečný 1-riadkový zápis pre original.txt / preklad.txt."""
    vystup: list[str] = []
    for znak in text:
        if znak == "\\":
            vystup.append("\\\\")
        elif znak == "\n":
            vystup.append("\\n")
        elif znak == "\r":
            vystup.append("\\r")
        elif znak == "\t":
            vystup.append("\\t")
        else:
            vystup.append(znak)
    return "".join(vystup)


def odescapuj_riadok(riadok: str) -> str:
    """Obnoví pôvodné riadiace znaky z 1-riadkového zápisu bez zdvojenia existujúcich lomiek."""
    vystup: list[str] = []
    poz = 0
    dlzka = len(riadok)
    while poz < dlzka:
        znak = riadok[poz]
        if znak == "\\" and poz + 1 < dlzka:
            kod = riadok[poz + 1]
            if kod == "n":
                vystup.append("\n")
                poz += 2
                continue
            if kod == "r":
                vystup.append("\r")
                poz += 2
                continue
            if kod == "t":
                vystup.append("\t")
                poz += 2
                continue
            if kod == "\\":
                vystup.append("\\")
                poz += 2
                continue
        vystup.append(znak)
        poz += 1
    return "".join(vystup)


def citaj_zarovnany_retazec(data: bytes | bytearray, pozicia: int, limit: int | None = None) -> tuple[str, int]:
    """Prečíta Unity reťazec (<i bajtová dĺžka + UTF-8 bajty + 4-bajtové zarovnanie)."""
    koniec = len(data) if limit is None else min(len(data), limit)
    if pozicia + 4 > koniec:
        raise ChybaPrekladaca(f"Neočakávaný koniec dát pri čítaní dĺžky reťazca na pozícii {pozicia}.")
    (dlzka,) = struct.unpack_from("<i", data, pozicia)
    if dlzka < 0 or dlzka > 256 * 1024 * 1024 or pozicia + 4 + dlzka > koniec:
        raise ChybaPrekladaca(f"Neplatná dĺžka Unity reťazca ({dlzka} B) na pozícii {pozicia}.")
    surove = bytes(data[pozicia + 4 : pozicia + 4 + dlzka])
    try:
        hodnota = surove.decode("utf-8")
    except UnicodeDecodeError:
        hodnota = surove.decode("utf-8", errors="replace")
    nova_poz = zarovnaj(pozicia + 4 + dlzka, 4)
    if nova_poz > koniec:
        nova_poz = pozicia + 4 + dlzka
    return hodnota, nova_poz


def zapis_zarovnany_retazec(vystup: bytearray, hodnota: str) -> None:
    """Zapíše Unity reťazec v UTF-8 s presnou bajtovou dĺžkou (<i) a nulovým zarovnaním na 4 bajty."""
    zakodovane = hodnota.encode("utf-8")
    vystup.extend(struct.pack("<i", len(zakodovane)))
    vystup.extend(zakodovane)
    padding = (-len(zakodovane)) & 3
    if padding:
        vystup.extend(b"\x00" * padding)


def bezpecne_nahrad_subor(docasny: Path, cielovy: Path, pokusy: int = 5) -> None:
    """Atomicky nahradí cieľový súbor dočasným súborom (s krátkym opakovaním pri zámku antivírusu/OS)."""
    posledna_chyba: OSError | None = None
    for _ in range(pokusy):
        try:
            os.replace(docasny, cielovy)
            return
        except OSError as exc:
            posledna_chyba = exc
            time.sleep(0.25)
    raise ChybaPrekladaca(
        f"Súbor '{cielovy.name}' je uzamknutý iným procesom (zatvorte hru): {posledna_chyba}"
    )


# ============================================================================
# Unity SerializedFile (v9 až v22 / Unity 6)
# ============================================================================


@dataclass(slots=True)
class ObjektAssets:
    """Záznam jedného objektu v tabuľke objektov Unity SerializedFile."""

    poradie: int
    path_id: int
    relative_start: int
    byte_size: int
    type_id: int
    class_id: int
    pozicia_offsetu_v_meta: int
    pozicia_velkosti_v_meta: int


@dataclass(slots=True)
class HlavickaAssets:
    """Metadáta a tabuľka objektov Unity SerializedFile (.assets / globalgamemanagers / level)."""

    verzia: int
    velkost_hlavicky: int
    velkost_metadat: int
    velkost_suboru: int
    data_offset: int
    endian_znak: str
    unity_verzia: str
    surova_hlavicka: bytes
    surove_metadata: bytes
    objekty: list[ObjektAssets]

    def najdi_podla_pid(self, path_id: int) -> ObjektAssets | None:
        for obj in self.objekty:
            if obj.path_id == path_id:
                return obj
        return None


def _preskoc_typetree_blob(meta: bytes | bytearray, poz: int, endian: str, verzia: int) -> int:
    if poz + 8 > len(meta):
        raise ChybaPrekladaca("Neúplný TypeTree blok v Unity metadátach.")
    pocet_uzlov, velkost_retazcov = struct.unpack_from(endian + "ii", meta, poz)
    poz += 8
    velkost_uzla = 32 if verzia >= 19 else 24
    poz += pocet_uzlov * velkost_uzla + velkost_retazcov
    if verzia >= 21:
        if poz + 4 > len(meta):
            raise ChybaPrekladaca("Neúplný zoznam závislostí TypeTree v Unity metadátach.")
        (pocet_zav,) = struct.unpack_from(endian + "i", meta, poz)
        poz += 4 + pocet_zav * 4
    if poz > len(meta):
        raise ChybaPrekladaca("TypeTree presahuje hranicu Unity metadát.")
    return poz


def _parsuj_hlavicku_zo_streamu(stream: io.BufferedReader | io.BytesIO, celkova_velkost: int, meno: str) -> HlavickaAssets:
    if celkova_velkost < 20:
        raise ChybaPrekladaca(f"Súbor '{meno}' je príliš malý na Unity SerializedFile.")
    hdr20 = stream.read(20)
    meta_sz_stare, file_sz_stare, verzia, data_off_stare = struct.unpack_from(">IIII", hdr20, 0)
    if verzia < 9 or verzia > 30:
        raise ChybaPrekladaca(f"Nepodporovaná verzia Unity SerializedFile ({verzia}) v '{meno}'.")

    if verzia >= 22:
        if celkova_velkost < 48:
            raise ChybaPrekladaca(f"Súbor '{meno}' nemá kompletnú 48-bajtovú v22 hlavičku.")
        zvisok = stream.read(28)
        surova_hlavicka = hdr20 + zvisok
        (velkost_metadat,) = struct.unpack_from(">I", surova_hlavicka, 20)
        velkost_suboru, data_offset = struct.unpack_from(">qq", surova_hlavicka, 24)
        endian_flag = surova_hlavicka[40]
        velkost_hlavicky = 48
    else:
        surova_hlavicka = hdr20
        velkost_metadat = meta_sz_stare
        velkost_suboru = file_sz_stare
        data_offset = data_off_stare
        endian_flag = surova_hlavicka[16]
        velkost_hlavicky = 20

    if data_offset <= 0 or data_offset > celkova_velkost:
        raise ChybaPrekladaca(f"Neplatný data_offset ({data_offset}) v súbore '{meno}'.")
    if velkost_metadat <= 0 or velkost_hlavicky + velkost_metadat > celkova_velkost:
        raise ChybaPrekladaca(f"Neplatná veľkosť metadát ({velkost_metadat}) v súbore '{meno}'.")

    meta = stream.read(velkost_metadat)
    endian = "<" if endian_flag == 0 else ">"
    poz = 0

    nulovy_koniec = meta.find(b"\x00", poz)
    if nulovy_koniec < 0:
        raise ChybaPrekladaca(f"V metadátach súboru '{meno}' chýba reťazec verzie Unity.")
    unity_verzia = meta[poz:nulovy_koniec].decode("ascii", errors="replace")
    poz = nulovy_koniec + 1

    # target_platform (int32)
    poz += 4
    enable_type_tree = False
    if verzia >= 13:
        enable_type_tree = bool(meta[poz])
        poz += 1

    (pocet_typov,) = struct.unpack_from(endian + "i", meta, poz)
    poz += 4
    if pocet_typov < 0 or pocet_typov > 200_000:
        raise ChybaPrekladaca(f"Neplatný počet typov ({pocet_typov}) v '{meno}'.")

    class_ids: list[int] = []
    for _ in range(pocet_typov):
        (cid,) = struct.unpack_from(endian + "i", meta, poz)
        poz += 4
        if verzia >= 16:
            poz += 1  # is_stripped
        script_idx = -1
        if verzia >= 17:
            (script_idx,) = struct.unpack_from(endian + "h", meta, poz)
            poz += 2
        if verzia >= 13:
            ma_script_id = (verzia < 16 and cid < 0) or (verzia >= 16 and cid == 114) or (script_idx >= 0)
            if ma_script_id:
                poz += 16
            poz += 16
        if enable_type_tree and (verzia >= 12 or verzia == 10):
            poz = _preskoc_typetree_blob(meta, poz, endian, verzia)
        class_ids.append(cid)

    big_id_enabled = 0
    if 7 <= verzia < 14:
        (big_id_enabled,) = struct.unpack_from(endian + "i", meta, poz)
        poz += 4

    (pocet_objektov,) = struct.unpack_from(endian + "i", meta, poz)
    poz += 4
    if pocet_objektov < 0 or pocet_objektov > 10_000_000:
        raise ChybaPrekladaca(f"Neplatný počet objektov ({pocet_objektov}) v '{meno}'.")

    objekty: list[ObjektAssets] = []
    for idx in range(pocet_objektov):
        if verzia >= 14 or big_id_enabled:
            poz = zarovnaj(poz, 4)
            (path_id,) = struct.unpack_from(endian + "q", meta, poz)
            poz += 8
        else:
            (path_id,) = struct.unpack_from(endian + "i", meta, poz)
            poz += 4

        poz_off = poz
        if verzia >= 22:
            (rel_start,) = struct.unpack_from(endian + "Q", meta, poz)
            poz += 8
        else:
            (rel_start,) = struct.unpack_from(endian + "I", meta, poz)
            poz += 4

        poz_vel = poz
        byte_size, type_id = struct.unpack_from(endian + "Ii", meta, poz)
        poz += 8

        if verzia < 16:
            (cid_obj,) = struct.unpack_from(endian + "H", meta, poz)
            poz += 2
            if verzia < 11:
                poz += 2
            else:
                poz += 3
        else:
            if verzia in (15, 16):
                poz += 1
            if 0 <= type_id < len(class_ids):
                cid_obj = class_ids[type_id]
            else:
                raise ChybaPrekladaca(f"Neplatný type_id ({type_id}) v '{meno}'.")

        objekty.append(
            ObjektAssets(
                poradie=idx,
                path_id=path_id,
                relative_start=rel_start,
                byte_size=byte_size,
                type_id=type_id,
                class_id=cid_obj,
                pozicia_offsetu_v_meta=poz_off,
                pozicia_velkosti_v_meta=poz_vel,
            )
        )

    return HlavickaAssets(
        verzia=verzia,
        velkost_hlavicky=velkost_hlavicky,
        velkost_metadat=velkost_metadat,
        velkost_suboru=velkost_suboru,
        data_offset=data_offset,
        endian_znak=endian,
        unity_verzia=unity_verzia,
        surova_hlavicka=surova_hlavicka,
        surove_metadata=meta,
        objekty=objekty,
    )


def analyzuj_hlavicku_assets(cesta: Path) -> HlavickaAssets:
    """Rýchlo načíta hlavičku a tabuľku objektov zo súboru .assets bez načítania gigabajtov dát do RAM."""
    velkost = cesta.stat().st_size
    with cesta.open("rb") as f:
        return _parsuj_hlavicku_zo_streamu(f, velkost, cesta.name)


def analyzuj_hlavicku_assets_z_bajtov(data: bytes, meno: str = "memory_node") -> HlavickaAssets:
    """Načíta hlavičku a tabuľku objektov zo SerializedFile uloženého v pamäti (napr. z UnityFS bundle)."""
    with io.BytesIO(data) as bio:
        return _parsuj_hlavicku_zo_streamu(bio, len(data), meno)


def precitaj_objekt_assets(cesta: Path, hlavicka: HlavickaAssets, objekt: ObjektAssets) -> bytes:
    """Prečíta surové bajty vybraného objektu zo súboru .assets."""
    with cesta.open("rb") as f:
        f.seek(hlavicka.data_offset + objekt.relative_start)
        return f.read(objekt.byte_size)


def _kopiruj_rozsah_prudovo(zdroj: io.BufferedReader, ciel: io.BufferedWriter, pocet_bajtov: int) -> None:
    zostava = pocet_bajtov
    while zostava > 0:
        kus = zdroj.read(min(VELKOST_PRUDOVEHO_BLOKU, zostava))
        if not kus:
            raise ChybaPrekladaca("Predčasný koniec zdrojového súboru pri prúdovom kopírovaní.")
        ciel.write(kus)
        zostava -= len(kus)


def prepis_assets_prudovo(
    zdroj_cesta: Path,
    ciel_cesta: Path,
    nahrady_podla_pid: dict[int, bytes],
) -> int:
    """
    Prúdovo (streaming) prepíše vybrané PathID v SerializedFile (.assets) s presným prepočtom 8B offsetov
    a 64-bitovej veľkosti súboru. Nezmenené bloky kopíruje po 4 MiB bez zaťaženia RAM.
    Vráti novú veľkosť súboru v bajtoch.
    """
    hlavicka = analyzuj_hlavicku_assets(zdroj_cesta)
    zoradene = sorted(hlavicka.objekty, key=lambda o: (o.relative_start, o.poradie))
    nove_meta = bytearray(hlavicka.surove_metadata)
    endian = hlavicka.endian_znak
    je_v22 = hlavicka.verzia >= 22

    # 1. Prechod nanečisto: vypočítame presné cieľové relative_start a aktualizujeme metadáta v RAM
    aktualny_zdroj_rel = 0
    aktualny_ciel_rel = 0
    doslo_k_posunu = False
    plan_zapisu: list[tuple[ObjektAssets, int, bytes | None]] = []

    for obj in zoradene:
        nove_bajty = nahrady_podla_pid.get(obj.path_id)
        if nove_bajty is None and not doslo_k_posunu:
            # Až po prvý zmenený objekt je rozloženie 100 % identické s originálom
            novy_rel = obj.relative_start
            aktualny_zdroj_rel = obj.relative_start + obj.byte_size
            aktualny_ciel_rel = aktualny_zdroj_rel
            plan_zapisu.append((obj, novy_rel, None))
            continue

        # Ak bol objekt zmenený alebo už nastal posun, zachováme 8B (resp. 4B) triedu zarovnania
        hranica = 8 if (nove_bajty is not None or obj.relative_start % 8 == 0) else 4
        novy_rel = zarovnaj(aktualny_ciel_rel, hranica)
        nova_velkost = len(nove_bajty) if nove_bajty is not None else obj.byte_size

        if novy_rel != obj.relative_start or nova_velkost != obj.byte_size:
            doslo_k_posunu = True

        if je_v22:
            struct.pack_into(endian + "Q", nove_meta, obj.pozicia_offsetu_v_meta, novy_rel)
        else:
            struct.pack_into(endian + "I", nove_meta, obj.pozicia_offsetu_v_meta, novy_rel)
        struct.pack_into(endian + "I", nove_meta, obj.pozicia_velkosti_v_meta, nova_velkost)

        aktualny_ciel_rel = novy_rel + nova_velkost
        aktualny_zdroj_rel = obj.relative_start + obj.byte_size
        plan_zapisu.append((obj, novy_rel, nove_bajty))

    # Ak je za posledným objektom v origináli chvostový padding, pri nezmenenom súbore ho zachováme
    povodna_velkost_dat = zdroj_cesta.stat().st_size - hlavicka.data_offset
    chvost_za_poslednym = max(0, povodna_velkost_dat - aktualny_zdroj_rel) if not doslo_k_posunu else 0
    celkova_nova_velkost = hlavicka.data_offset + aktualny_ciel_rel + chvost_za_poslednym

    nova_hlavicka = bytearray(hlavicka.surova_hlavicka)
    if je_v22:
        struct.pack_into(">q", nova_hlavicka, 24, celkova_nova_velkost)
    else:
        struct.pack_into(">I", nova_hlavicka, 4, celkova_nova_velkost)

    docasny = ciel_cesta.with_name(ciel_cesta.name + ".tmp_sk")
    ciel_cesta.parent.mkdir(parents=True, exist_ok=True)

    try:
        with zdroj_cesta.open("rb") as src, docasny.open("wb") as dst:
            dst.write(nova_hlavicka)
            dst.write(nove_meta)
            # Skopírujeme pôvodný zarovnávací blok medzi koncom metadát a data_offset
            koniec_meta = hlavicka.velkost_hlavicky + hlavicka.velkost_metadat
            src.seek(koniec_meta)
            medzera_hlavicky = hlavicka.data_offset - koniec_meta
            if medzera_hlavicky > 0:
                dst.write(src.read(medzera_hlavicky))

            zapisany_ciel_rel = 0
            for obj, novy_rel, nove_bajty in plan_zapisu:
                if nove_bajty is None and novy_rel == obj.relative_start and zapisany_ciel_rel <= obj.relative_start:
                    # Môžeme skopírovať presnú medzeru aj telo priamo zo zdroja
                    src.seek(hlavicka.data_offset + zapisany_ciel_rel)
                    _kopiruj_rozsah_prudovo(src, dst, (obj.relative_start + obj.byte_size) - zapisany_ciel_rel)
                    zapisany_ciel_rel = obj.relative_start + obj.byte_size
                else:
                    pad = novy_rel - zapisany_ciel_rel
                    if pad > 0:
                        dst.write(b"\x00" * pad)
                    if nove_bajty is not None:
                        dst.write(nove_bajty)
                        zapisany_ciel_rel = novy_rel + len(nove_bajty)
                    else:
                        src.seek(hlavicka.data_offset + obj.relative_start)
                        _kopiruj_rozsah_prudovo(src, dst, obj.byte_size)
                        zapisany_ciel_rel = novy_rel + obj.byte_size

            if chvost_za_poslednym > 0:
                src.seek(hlavicka.data_offset + aktualny_zdroj_rel)
                _kopiruj_rozsah_prudovo(src, dst, chvost_za_poslednym)

        bezpecne_nahrad_subor(docasny, ciel_cesta)
    finally:
        if docasny.exists():
            try:
                docasny.unlink()
            except OSError:
                pass

    return celkova_nova_velkost


def prepis_assets_v_pamati(surove_data: bytes, nahrady_podla_pid: dict[int, bytes], meno: str = "node") -> bytes:
    """Prepíše vybrané PathID v SerializedFile v pamäti (pre uzly vnútri UnityFS .bundle)."""
    hlavicka = analyzuj_hlavicku_assets_z_bajtov(surove_data, meno)
    zoradene = sorted(hlavicka.objekty, key=lambda o: (o.relative_start, o.poradie))
    nove_meta = bytearray(hlavicka.surove_metadata)
    endian = hlavicka.endian_znak
    je_v22 = hlavicka.verzia >= 22

    telo = bytearray()
    doslo_k_posunu = False
    aktualny_zdroj_rel = 0

    for obj in zoradene:
        nove_bajty = nahrady_podla_pid.get(obj.path_id)
        if nove_bajty is None and not doslo_k_posunu:
            telo.extend(surove_data[hlavicka.data_offset + aktualny_zdroj_rel : hlavicka.data_offset + obj.relative_start + obj.byte_size])
            aktualny_zdroj_rel = obj.relative_start + obj.byte_size
            continue

        hranica = 8 if (nove_bajty is not None or obj.relative_start % 8 == 0) else 4
        novy_rel = zarovnaj(len(telo), hranica)
        if novy_rel > len(telo):
            telo.extend(b"\x00" * (novy_rel - len(telo)))

        obsah = nove_bajty if nove_bajty is not None else surove_data[hlavicka.data_offset + obj.relative_start : hlavicka.data_offset + obj.relative_start + obj.byte_size]
        telo.extend(obsah)
        doslo_k_posunu = True

        if je_v22:
            struct.pack_into(endian + "Q", nove_meta, obj.pozicia_offsetu_v_meta, novy_rel)
        else:
            struct.pack_into(endian + "I", nove_meta, obj.pozicia_offsetu_v_meta, novy_rel)
        struct.pack_into(endian + "I", nove_meta, obj.pozicia_velkosti_v_meta, len(obsah))
        aktualny_zdroj_rel = obj.relative_start + obj.byte_size

    koniec_meta = hlavicka.velkost_hlavicky + hlavicka.velkost_metadat
    medzera_hlavicky = surove_data[koniec_meta : hlavicka.data_offset]
    celkova_velkost = hlavicka.data_offset + len(telo)

    nova_hlavicka = bytearray(hlavicka.surova_hlavicka)
    if je_v22:
        struct.pack_into(">q", nova_hlavicka, 24, celkova_velkost)
    else:
        struct.pack_into(">I", nova_hlavicka, 4, celkova_velkost)

    return bytes(nova_hlavicka) + bytes(nove_meta) + medzera_hlavicky + bytes(telo)


# ============================================================================
# TextAsset (ClassID 49) a štruktúrované formáty (JSON / CSV / TSV / XML / Text)
# ============================================================================


def rozober_textasset(surove_bajty: bytes) -> tuple[str, str, str]:
    """
    Rozoberie binárny Unity TextAsset (ClassID 49).
    Vráti trojicu: (m_Name, dekodovany_text, detegovane_kodovanie).
    """
    if len(surove_bajty) < 8:
        raise ChybaPrekladaca("Objekt TextAsset je príliš malý.")
    meno, poz = citaj_zarovnany_retazec(surove_bajty, 0)
    if poz + 4 > len(surove_bajty):
        raise ChybaPrekladaca(f"Neúplné pole m_Script v TextAsset '{meno}'.")
    (dlzka_skriptu,) = struct.unpack_from("<i", surove_bajty, poz)
    if dlzka_skriptu < 0 or poz + 4 + dlzka_skriptu > len(surove_bajty):
        raise ChybaPrekladaca(f"Neplatná dĺžka m_Script ({dlzka_skriptu}) v TextAsset '{meno}'.")
    obsah_bajty = surove_bajty[poz + 4 : poz + 4 + dlzka_skriptu]

    if obsah_bajty.startswith(b"\xef\xbb\xbf"):
        return meno, obsah_bajty[3:].decode("utf-8", errors="replace"), "utf-8-sig"
    if obsah_bajty.startswith(b"\xff\xfe"):
        return meno, obsah_bajty[2:].decode("utf-16-le", errors="replace"), "utf-16-le"
    if obsah_bajty.startswith(b"\xfe\xff"):
        return meno, obsah_bajty[2:].decode("utf-16-be", errors="replace"), "utf-16-be"
    return meno, obsah_bajty.decode("utf-8", errors="replace"), "utf-8"


def zostav_textasset(meno: str, text: str, kodovanie: str = "utf-8") -> bytes:
    """Zostaví binárny Unity TextAsset s presnou bajtovou dĺžkou m_Script a 4B nulovým zarovnaním."""
    vystup = bytearray()
    zapis_zarovnany_retazec(vystup, meno)

    kod_norm = kodovanie.lower()
    if kod_norm == "utf-8-sig":
        zakodovane = b"\xef\xbb\xbf" + text.encode("utf-8")
    elif kod_norm == "utf-16-le":
        zakodovane = b"\xff\xfe" + text.encode("utf-16-le")
    elif kod_norm == "utf-16-be":
        zakodovane = b"\xfe\xff" + text.encode("utf-16-be")
    else:
        zakodovane = text.encode("utf-8")

    vystup.extend(struct.pack("<i", len(zakodovane)))
    vystup.extend(zakodovane)
    padding = (-len(zakodovane)) & 3
    if padding:
        vystup.extend(b"\x00" * padding)
    return bytes(vystup)


@dataclass(slots=True)
class RozobranyObsahTextu:
    """Výsledok inteligentného rozboru obsahu TextAsset alebo textového súboru."""

    format_obsahu: str  # "json" | "csv" | "tsv" | "xml" | "plain_lines"
    kluce: list[str]
    hodnoty: list[str]
    koniec_riadkov: str = "\n"
    oddelovac_tabulky: str = ""
    json_odsadenie: int | None = 2


def _je_prelozitelna_hodnota(kluc_posledny: str, hodnota: str) -> bool:
    cista = hodnota.strip()
    if not cista:
        return False
    kluc_maly = kluc_posledny.strip().lower()
    if kluc_maly.startswith("$") or kluc_maly in _META_KLUCE_JSON:
        return False
    if _GUID_VZOR.match(cista) or _IBA_CISLO_VZOR.match(cista):
        return False
    return True


def _deteguj_json_odsadenie(surovy_text: str) -> int | None:
    for riadok in surovy_text.splitlines()[1:25]:
        bez_medzier = riadok.lstrip(" ")
        if bez_medzier and bez_medzier != riadok:
            pocet = len(riadok) - len(bez_medzier)
            if 1 <= pocet <= 8:
                return pocet
        if riadok.startswith("\t"):
            return 2
    return None


def rozober_strukturovany_text(surovy_text: str, preferovany_format: str = "auto") -> RozobranyObsahTextu:
    """Rozpozná JSON, XML, CSV/TSV alebo čisté riadky a vráti deterministické páry (kľúč, hodnota)."""
    koniec_riadkov = "\r\n" if "\r\n" in surovy_text else "\n"
    orezany = surovy_text.strip()

    # 1. JSON objekt alebo pole
    if preferovany_format in ("auto", "json") and (
        (orezany.startswith("{") and orezany.endswith("}"))
        or (orezany.startswith("[") and orezany.endswith("]"))
    ):
        try:
            parsed = json.loads(orezany)
            kluce: list[str] = []
            hodnoty: list[str] = []

            def prechod(uzol: Any, cesta: list[str]) -> None:
                if isinstance(uzol, dict):
                    for k, v in uzol.items():
                        prechod(v, [*cesta, json.dumps(str(k), ensure_ascii=False)])
                elif isinstance(uzol, list):
                    for idx, v in enumerate(uzol):
                        prechod(v, [*cesta, f"[{idx}]"])
                elif isinstance(uzol, str):
                    posledny = json.loads(cesta[-1]) if cesta and cesta[-1].startswith('"') else ""
                    if _je_prelozitelna_hodnota(posledny, uzol):
                        kluce.append("/".join(cesta))
                        hodnoty.append(uzol)

            prechod(parsed, [])
            if hodnoty:
                return RozobranyObsahTextu(
                    format_obsahu="json",
                    kluce=kluce,
                    hodnoty=hodnoty,
                    koniec_riadkov=koniec_riadkov,
                    json_odsadenie=_deteguj_json_odsadenie(surovy_text),
                )
        except json.JSONDecodeError:
            if preferovany_format == "json":
                raise ChybaPrekladaca("Obsah nie je platný JSON.") from None

    # 2. XML obsah
    if preferovany_format in ("auto", "xml") and orezany.startswith("<") and orezany.endswith(">"):
        try:
            koren = ET.fromstring(orezany)
            kluce_xml: list[str] = []
            hodnoty_xml: list[str] = []
            for idx, elem in enumerate(koren.iter()):
                lokalne_meno = elem.tag.split("}")[-1].lower()
                if lokalne_meno in _TECHNICKE_XML_TAGY:
                    continue
                if elem.text and _je_prelozitelna_hodnota(lokalne_meno, elem.text):
                    kluce_xml.append(f"elem:{idx}")
                    hodnoty_xml.append(elem.text)
            if hodnoty_xml:
                return RozobranyObsahTextu(
                    format_obsahu="xml",
                    kluce=kluce_xml,
                    hodnoty=hodnoty_xml,
                    koniec_riadkov=koniec_riadkov,
                )
        except ET.ParseError:
            if preferovany_format == "xml":
                raise ChybaPrekladaca("Obsah nie je platný XML dokument.") from None

    # 3. TSV / CSV tabuľka (ak má konzistentný počet stĺpcov >= 2)
    if preferovany_format in ("auto", "tsv", "csv"):
        kandidati = ["\t"] if preferovany_format == "tsv" else ([",", ";"] if preferovany_format == "csv" else ["\t", ";", ","])
        for odd in kandidati:
            if odd not in surovy_text:
                continue
            try:
                riadky_tab = list(csv.reader(io.StringIO(surovy_text), delimiter=odd))
            except csv.Error:
                continue
            neprazdne = [r for r in riadky_tab if any(b.strip() for b in r)]
            if len(neprazdne) >= 2 and min(len(r) for r in neprazdne[:15]) >= 2:
                # Typický lokalizačný tvar: stĺpec 0 = kľúč/ID, stĺpec 1 = zdrojový jazyk (napr. English)
                kluce_tab: list[str] = []
                hodnoty_tab: list[str] = []
                start_riadok = 1 if neprazdne[0][0].strip().lower() in ("key", "id", "term") else 0
                for r_idx, riadok in enumerate(riadky_tab):
                    if r_idx < start_riadok or len(riadok) < 2:
                        continue
                    if riadok[1].strip():
                        kluce_tab.append(f"row:{r_idx}:col:1")
                        hodnoty_tab.append(riadok[1])
                if hodnoty_tab:
                    fmt = "tsv" if odd == "\t" else "csv"
                    return RozobranyObsahTextu(
                        format_obsahu=fmt,
                        kluce=kluce_tab,
                        hodnoty=hodnoty_tab,
                        koniec_riadkov=koniec_riadkov,
                        oddelovac_tabulky=odd,
                    )

    # 4. Čisté textové riadky (fallback)
    rozdelene = surovy_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    kluce_txt: list[str] = []
    hodnoty_txt: list[str] = []
    for idx, r in enumerate(rozdelene):
        if r.strip():
            kluce_txt.append(f"line:{idx}")
            hodnoty_txt.append(r)
    return RozobranyObsahTextu(
        format_obsahu="plain_lines",
        kluce=kluce_txt,
        hodnoty=hodnoty_txt,
        koniec_riadkov=koniec_riadkov,
    )


def _rozober_json_cestu(cesta_retazec: str) -> list[str | int]:
    kroky: list[str | int] = []
    for cast in cesta_retazec.split("/"):
        if cast.startswith("[") and cast.endswith("]"):
            kroky.append(int(cast[1:-1]))
        else:
            kroky.append(json.loads(cast))
    return kroky


def _nastav_v_json_strome(koren: Any, kroky: list[str | int], nova_hodnota: str) -> None:
    aktualny = koren
    for krok in kroky[:-1]:
        aktualny = aktualny[krok]
    aktualny[kroky[-1]] = nova_hodnota


def zostav_strukturovany_text(
    povodny_surovy_text: str,
    format_obsahu: str,
    kluce: list[str],
    prelozene_hodnoty: list[str],
    koniec_riadkov: str = "\n",
    oddelovac_tabulky: str = "",
    json_odsadenie: int | None = 2,
) -> str:
    """Vloží preložené hodnoty späť na presné pozície v JSON / XML / CSV / TSV / riadkovom texte."""
    if len(kluce) != len(prelozene_hodnoty):
        raise ChybaPrekladaca(
            f"Vnútorný nesúlad počtu kľúčov ({len(kluce)}) a preložených hodnôt ({len(prelozene_hodnoty)})."
        )

    if format_obsahu == "json":
        strom = json.loads(povodny_surovy_text.strip())
        for cesta_str, hodnota in zip(kluce, prelozene_hodnoty, strict=True):
            _nastav_v_json_strome(strom, _rozober_json_cestu(cesta_str), hodnota)
        vysledok = json.dumps(strom, indent=json_odsadenie, ensure_ascii=False)
        if povodny_surovy_text.endswith(("\r\n", "\n")):
            vysledok += "\n"
        if koniec_riadkov == "\r\n":
            vysledok = vysledok.replace("\r\n", "\n").replace("\n", "\r\n")
        return vysledok

    if format_obsahu == "xml":
        ma_deklaraciu = povodny_surovy_text.lstrip().startswith("<?xml")
        koren = ET.fromstring(povodny_surovy_text.strip())
        mapa_elem = {int(k.split(":")[1]): hod for k, hod in zip(kluce, prelozene_hodnoty, strict=True)}
        for idx, elem in enumerate(koren.iter()):
            if idx in mapa_elem:
                elem.text = mapa_elem[idx]
        xml_str = ET.tostring(koren, encoding="unicode", xml_declaration=ma_deklaraciu)
        if koniec_riadkov == "\r\n":
            xml_str = xml_str.replace("\r\n", "\n").replace("\n", "\r\n")
        return xml_str

    if format_obsahu in ("csv", "tsv"):
        odd = oddelovac_tabulky or ("\t" if format_obsahu == "tsv" else ",")
        riadky_tab = list(csv.reader(io.StringIO(povodny_surovy_text), delimiter=odd))
        for k, hod in zip(kluce, prelozene_hodnoty, strict=True):
            casti = k.split(":")
            r_idx, c_idx = int(casti[1]), int(casti[3])
            riadky_tab[r_idx][c_idx] = hod
        vystup_io = io.StringIO()
        zapisovac = csv.writer(vystup_io, delimiter=odd, lineterminator=koniec_riadkov)
        zapisovac.writerows(riadky_tab)
        return vystup_io.getvalue()

    # plain_lines
    ma_koncovy_nl = povodny_surovy_text.endswith(("\r\n", "\n"))
    rozdelene = povodny_surovy_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for k, hod in zip(kluce, prelozene_hodnoty, strict=True):
        l_idx = int(k.split(":")[1])
        rozdelene[l_idx] = hod
    spojene = koniec_riadkov.join(rozdelene)
    if ma_koncovy_nl and not spojene.endswith(koniec_riadkov):
        spojene += koniec_riadkov
    return spojene


# ============================================================================
# MonoBehaviour (ClassID 114) bezpečné skenovanie a prepis reťazcov
# ============================================================================


@dataclass(slots=True)
class MonoRetazec:
    """Pozícia a obsah jedného zarovnaného UTF-8 reťazca v MonoBehaviour objekte."""

    offset: int
    celkova_dlzka_bajtov: int
    text: str


def precitaj_meno_monobehaviour(surove_bajty: bytes) -> str:
    """Prečíta m_Name z MonoBehaviour (štandardne za 28-bajtovou hlavičkou PPtr + m_Enabled)."""
    if len(surove_bajty) < 32:
        return ""
    try:
        meno, _ = citaj_zarovnany_retazec(surove_bajty, 28)
        if 1 <= len(meno) <= 128 and all(32 <= ord(ch) < 127 for ch in meno):
            return meno
    except ChybaPrekladaca:
        pass
    return ""


def najdi_retazce_monobehaviour(surove_bajty: bytes) -> list[MonoRetazec]:
    """Vyhľadá platné 4-bajtovo zarovnané UTF-8 textové polia za hlavičkou MonoBehaviour."""
    if len(surove_bajty) < 36:
        return []
    meno = precitaj_meno_monobehaviour(surove_bajty)
    start_poz = zarovnaj(32 + len(meno.encode("utf-8")), 4) if meno else 28
    najdene: list[MonoRetazec] = []
    poz = start_poz
    limit = len(surove_bajty)

    while poz + 4 <= limit:
        (dlzka,) = struct.unpack_from("<i", surove_bajty, poz)
        koniec_str = poz + 4 + dlzka
        zarovnany_koniec = zarovnaj(koniec_str, 4)
        if 2 <= dlzka <= 65536 and zarovnany_koniec <= limit:
            padding_bajty = surove_bajty[koniec_str:zarovnany_koniec]
            if all(b == 0 for b in padding_bajty):
                try:
                    kandidat = surove_bajty[poz + 4 : koniec_str].decode("utf-8")
                    if (
                        any(ch.isalpha() for ch in kandidat)
                        and all(ch.isprintable() or ch in "\r\n\t" for ch in kandidat)
                        and not _GUID_VZOR.match(kandidat.strip())
                    ):
                        najdene.append(
                            MonoRetazec(
                                offset=poz,
                                celkova_dlzka_bajtov=zarovnany_koniec - poz,
                                text=kandidat,
                            )
                        )
                        poz = zarovnany_koniec
                        continue
                except UnicodeDecodeError:
                    pass
        poz += 4
    return najdene


def prepis_retazce_monobehaviour(
    surove_bajty: bytes,
    vybrane_offsety: list[int],
    nove_hodnoty: list[str],
) -> bytes:
    """Prepíše vybrané reťazcové polia v MonoBehaviour podľa presných bajtových offsetov s 4B zarovnaním."""
    if len(vybrane_offsety) != len(nove_hodnoty):
        raise ChybaPrekladaca("Počet offsetov MonoBehaviour nesedí s počtom preložených hodnôt.")
    existujuce = {pol.offset: pol for pol in najdi_retazce_monobehaviour(surove_bajty)}
    zoradene_pary = sorted(zip(vybrane_offsety, nove_hodnoty, strict=True), key=lambda x: x[0])

    vystup = bytearray()
    kurzor = 0
    for off, novy_text in zoradene_pary:
        polozka = existujuce.get(off)
        if polozka is None or off < kurzor:
            raise ChybaPrekladaca(f"Nepodarilo sa bezpečne namapovať pole MonoBehaviour na offsete {off}.")
        vystup.extend(surove_bajty[kurzor:off])
        zapis_zarovnany_retazec(vystup, novy_text)
        kurzor = off + polozka.celkova_dlzka_bajtov

    vystup.extend(surove_bajty[kurzor:])
    return bytes(vystup)


# ============================================================================
# UnityFS (.bundle / data.unity3d) čítanie a zápis s LZ4 (C modul alebo čistý Python fallback)
# ============================================================================


def _lz4_dekomprimuj_blok(data: bytes, nekomprimovana_velkost: int) -> bytes:
    try:
        import lz4.block  # type: ignore[import-not-found]

        return lz4.block.decompress(data, uncompressed_size=nekomprimovana_velkost)
    except ImportError:
        pass

    # Čistý Python LZ4 block dekompresor (bez potreby kompilátora alebo externých balíkov)
    vystup = bytearray()
    poz = 0
    koniec = len(data)
    while poz < koniec:
        token = data[poz]
        poz += 1
        dlzka_lit = token >> 4
        if dlzka_lit == 15:
            while poz < koniec:
                extra = data[poz]
                poz += 1
                dlzka_lit += extra
                if extra != 255:
                    break
        vystup.extend(data[poz : poz + dlzka_lit])
        poz += dlzka_lit
        if poz >= koniec:
            break
        offset = data[poz] | (data[poz + 1] << 8)
        poz += 2
        if offset == 0 or offset > len(vystup):
            raise ChybaPrekladaca("Poškodený LZ4 blok pri dekompresii UnityFS.")
        dlzka_zhody = (token & 0x0F) + 4
        if dlzka_zhody == 19:
            while poz < koniec:
                extra = data[poz]
                poz += 1
                dlzka_zhody += extra
                if extra != 255:
                    break
        start_zhody = len(vystup) - offset
        for i in range(dlzka_zhody):
            vystup.append(vystup[start_zhody + i])

    if len(vystup) != nekomprimovana_velkost:
        raise ChybaPrekladaca(
            f"Veľkosť po LZ4 dekompresii ({len(vystup)}) nesedí s očakávanou ({nekomprimovana_velkost})."
        )
    return bytes(vystup)


def _lz4_komprimuj_blok(data: bytes) -> tuple[bytes, int]:
    """Skomprimuje blok cez lz4.block (ak je nainštalovaný); inak vráti platný nekomprimovaný UnityFS blok (flag 0)."""
    try:
        import lz4.block  # type: ignore[import-not-found]

        skomprimovane = lz4.block.compress(data, store_size=False)
        if len(skomprimovane) < len(data):
            return skomprimovane, 3  # 3 = LZ4HC / LZ4 v UnityFS
    except ImportError:
        pass
    return data, 0  # 0 = nekomprimovaný blok (plne platný v štandarde UnityFS!)


def _dekomprimuj_podla_typu(data: bytes, nekomp_velkost: int, typ_kompresie: int) -> bytes:
    if typ_kompresie == 0:
        return data
    if typ_kompresie == 1:
        return lzma.decompress(data)
    if typ_kompresie in (2, 3):
        return _lz4_dekomprimuj_blok(data, nekomp_velkost)
    raise ChybaPrekladaca(f"Nepodporovaný typ kompresie UnityFS bloku: {typ_kompresie}")


@dataclass(slots=True)
class UzolUnityFS:
    """Jeden vnútorný súbor/uzol v archíve UnityFS (napr. CAB-xxx alebo sharedassets)."""

    offset: int
    velkost: int
    priznaky: int
    meno: str
    data: bytes


@dataclass(slots=True)
class UnityFSArchiv:
    """Rozbalená reprezentácia UnityFS .bundle archívu."""

    verzia_formatu: int
    unity_player_verzia: str
    unity_engine_revizia: str
    povodne_priznaky: int
    uzly: list[UzolUnityFS]


def _citaj_c_retazec(data: bytes, poz: int) -> tuple[str, int]:
    koniec = data.find(b"\x00", poz)
    if koniec < 0:
        raise ChybaPrekladaca("Neukončený C reťazec v hlavičke UnityFS.")
    return data[poz:koniec].decode("utf-8", errors="replace"), koniec + 1


def nacitaj_unityfs_bundle(cesta: Path) -> UnityFSArchiv:
    """Načíta a rozbalí UnityFS (.bundle / .unity3d) súbor."""
    surove = cesta.read_bytes()
    podpis, poz = _citaj_c_retazec(surove, 0)
    if podpis != "UnityFS":
        raise ChybaPrekladaca(f"Súbor '{cesta.name}' nemá podpis UnityFS (nájdené: {podpis!r}).")

    (verzia_formatu,) = struct.unpack_from(">i", surove, poz)
    poz += 4
    hrac_verzia, poz = _citaj_c_retazec(surove, poz)
    engine_revizia, poz = _citaj_c_retazec(surove, poz)
    velkost_suboru, komp_info_sz, nekomp_info_sz, priznaky = struct.unpack_from(">qIII", surove, poz)
    poz += 20

    if verzia_formatu >= 7:
        poz = zarovnaj(poz, 16)

    info_na_konci = bool(priznaky & 0x80)
    if info_na_konci:
        komp_info = surove[len(surove) - komp_info_sz :]
        data_poz = poz
    else:
        komp_info = surove[poz : poz + komp_info_sz]
        data_poz = poz + komp_info_sz

    if priznaky & 0x200:  # BlockInfoNeedPaddingAtStart
        data_poz = zarovnaj(data_poz, 16)

    info_bajty = _dekomprimuj_podla_typu(komp_info, nekomp_info_sz, priznaky & 0x3F)
    ipoz = 16  # 16 B uncompressedDataHash
    (pocet_blokov,) = struct.unpack_from(">i", info_bajty, ipoz)
    ipoz += 4

    spojeny_prud = bytearray()
    kurzor_dat = data_poz
    for _ in range(pocet_blokov):
        u_sz, c_sz, b_flags = struct.unpack_from(">IIH", info_bajty, ipoz)
        ipoz += 10
        kus = surove[kurzor_dat : kurzor_dat + c_sz]
        kurzor_dat += c_sz
        spojeny_prud.extend(_dekomprimuj_podla_typu(kus, u_sz, b_flags & 0x3F))

    (pocet_uzlov,) = struct.unpack_from(">i", info_bajty, ipoz)
    ipoz += 4
    uzly: list[UzolUnityFS] = []
    for _ in range(pocet_uzlov):
        n_off, n_sz, n_stat = struct.unpack_from(">qqI", info_bajty, ipoz)
        ipoz += 20
        n_meno, ipoz = _citaj_c_retazec(info_bajty, ipoz)
        uzly.append(
            UzolUnityFS(
                offset=n_off,
                velkost=n_sz,
                priznaky=n_stat,
                meno=n_meno,
                data=bytes(spojeny_prud[n_off : n_off + n_sz]),
            )
        )

    return UnityFSArchiv(
        verzia_formatu=verzia_formatu,
        unity_player_verzia=hrac_verzia,
        unity_engine_revizia=engine_revizia,
        povodne_priznaky=priznaky,
        uzly=uzly,
    )


def prepis_unityfs_bundle(cesta_ciel: Path, archiv: UnityFSArchiv) -> None:
    """Zabalí upravený UnityFSArchiv späť do súboru s prepočítanými offsetmi uzlov a 128 KiB blokmi."""
    spojeny_prud = bytearray()
    zaznamy_uzlov: list[tuple[int, int, int, str]] = []
    for uzol in archiv.uzly:
        novy_off = len(spojeny_prud)
        spojeny_prud.extend(uzol.data)
        zaznamy_uzlov.append((novy_off, len(uzol.data), uzol.priznaky, uzol.meno))

    komp_bloky: list[bytes] = []
    meta_blokov: list[tuple[int, int, int]] = []
    for start in range(0, len(spojeny_prud), VELKOST_UNITYFS_BLOKU):
        kus = bytes(spojeny_prud[start : start + VELKOST_UNITYFS_BLOKU])
        c_kus, typ_k = _lz4_komprimuj_blok(kus)
        komp_bloky.append(c_kus)
        meta_blokov.append((len(kus), len(c_kus), typ_k))

    info_prud = bytearray(b"\x00" * 16)
    info_prud.extend(struct.pack(">i", len(meta_blokov)))
    for u_sz, c_sz, b_flg in meta_blokov:
        info_prud.extend(struct.pack(">IIH", u_sz, c_sz, b_flg))
    info_prud.extend(struct.pack(">i", len(zaznamy_uzlov)))
    for n_off, n_sz, n_stat, n_meno in zaznamy_uzlov:
        info_prud.extend(struct.pack(">qqI", n_off, n_sz, n_stat))
        info_prud.extend(n_meno.encode("utf-8") + b"\x00")

    komp_info, info_typ_k = _lz4_komprimuj_blok(bytes(info_prud))
    nove_priznaky = (archiv.povodne_priznaky & ~0x3F & ~0x80) | info_typ_k | 0x40  # 0x40 = BlocksAndDirectoryInfoCombined

    hlavicka_prefix = bytearray(b"UnityFS\x00")
    hlavicka_prefix.extend(struct.pack(">i", archiv.verzia_formatu))
    hlavicka_prefix.extend(archiv.unity_player_verzia.encode("ascii") + b"\x00")
    hlavicka_prefix.extend(archiv.unity_engine_revizia.encode("ascii") + b"\x00")

    poz_po_hlavicke = len(hlavicka_prefix) + 20
    if archiv.verzia_formatu >= 7:
        zarovnana_hlavicka = zarovnaj(poz_po_hlavicke, 16)
    else:
        zarovnana_hlavicka = poz_po_hlavicke
    pad_hlavicky = zarovnana_hlavicka - poz_po_hlavicke

    poz_po_info = zarovnana_hlavicka + len(komp_info)
    pad_pred_datami = (zarovnaj(poz_po_info, 16) - poz_po_info) if (nove_priznaky & 0x200) else 0

    celkova_velkost = poz_po_info + pad_pred_datami + sum(len(b) for b in komp_bloky)
    hlavicka_prefix.extend(struct.pack(">qIII", celkova_velkost, len(komp_info), len(info_prud), nove_priznaky))

    docasny = cesta_ciel.with_name(cesta_ciel.name + ".tmp_sk")
    try:
        with docasny.open("wb") as f:
            f.write(hlavicka_prefix)
            if pad_hlavicky:
                f.write(b"\x00" * pad_hlavicky)
            f.write(komp_info)
            if pad_pred_datami:
                f.write(b"\x00" * pad_pred_datami)
            for b in komp_bloky:
                f.write(b)
        bezpecne_nahrad_subor(docasny, cesta_ciel)
    finally:
        if docasny.exists():
            try:
                docasny.unlink()
            except OSError:
                pass
