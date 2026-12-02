"""2. beh (Import do hry): validácia, zálohovanie originálu a bezpečný spätný zápis preložených textov."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
import shutil

from .modely_a_stav import (
    ZALOHA_PRIECINOK,
    ChybaPrekladaca,
    KonfiguraciaPrekladu,
    ZaznamObjektu,
    nacitaj_textove_riadky,
)
from .unity_formaty import (
    analyzuj_hlavicku_assets,
    analyzuj_hlavicku_assets_z_bajtov,
    bezpecne_nahrad_subor,
    nacitaj_unityfs_bundle,
    odescapuj_riadok,
    precitaj_objekt_assets,
    prepis_assets_prudovo,
    prepis_assets_v_pamati,
    prepis_retazce_monobehaviour,
    prepis_unityfs_bundle,
    rozober_textasset,
    zostav_strukturovany_text,
    zostav_textasset,
)
from .validacia import VysledokValidacie, over_pred_importom

__all__ = [
    "TransformatorRiadku",
    "VysledokImportu",
    "obnov_zo_zalohy",
    "spusti_import",
]

# Voliteľný háčik pre rozširujúce moduly v Kroku 4 (v základnom behu None = žiadna vynútená úprava)
TransformatorRiadku = Callable[[str, ZaznamObjektu, str], str]


@dataclass(slots=True)
class VysledokImportu:
    """Výsledok 2. behu (importu prekladu do súborov hry)."""

    validacia: VysledokValidacie
    upravene_subory: list[Path]
    vytvorene_zalohy: list[Path]
    celkovo_zmenenych_riadkov: int


def _zabezpec_zalohu_originalu(pracovny_priecinok: Path, relativna_cesta: str, cielovy_subor: Path) -> Path:
    """
    Zabezpečí nemennú zálohu pôvodného herného súboru v Backup/<relativna_cesta>.
    Ak záloha ešte neexistuje, skopíruje aktuálny cieľový súbor.
    Ak už existuje, zachová pôvodný originál a vráti cestu k zálohe ako čistú šablónu pre rebuild!
    """
    zaloha_cesta = (pracovny_priecinok / ZALOHA_PRIECINOK / relativna_cesta).resolve()
    zaloha_cesta.parent.mkdir(parents=True, exist_ok=True)
    if not zaloha_cesta.is_file():
        if not cielovy_subor.is_file():
            raise ChybaPrekladaca(f"Cieľový herný súbor neexistuje: {cielovy_subor}")
        shutil.copy2(cielovy_subor, zaloha_cesta)
    return zaloha_cesta


def spusti_import(
    pracovny_priecinok: Path,
    cesta_original: Path,
    cesta_preklad: Path,
    cesta_konfiguracia: Path,
    prisna_kontrola_znackiek: bool = True,
    kodovanie_textovych_suborov: str | None = None,
    transformator_riadku: TransformatorRiadku | None = None,
) -> VysledokImportu:
    """
    2. beh:
    1. Overí 1:1 počet riadkov, SHA-256 original.txt a integritu premenných a značiek.
    2. Vytvorí zálohu cieľových súborov v Backup/.
    3. Zapíše preklad s prepočítaním UTF-8 bajtových dĺžok a 4B/8B offsetov.
    """
    pracovny = pracovny_priecinok.resolve()
    konfig, vysledok_val = over_pred_importom(
        cesta_original=cesta_original,
        cesta_preklad=cesta_preklad,
        cesta_konfiguracia=cesta_konfiguracia,
        prisna_kontrola_znackiek=prisna_kontrola_znackiek,
    )

    koren = Path(konfig.koren_dat_hry).resolve() if konfig.koren_dat_hry else pracovny
    riadky_orig = nacitaj_textove_riadky(cesta_original)
    riadky_prekl = nacitaj_textove_riadky(cesta_preklad)

    # Rozdelenie riadkov podľa presných hraníc objektov z konfigurácie
    rozdelene_bloky: dict[str, list[tuple[ZaznamObjektu, list[str], list[str]]]] = defaultdict(list)
    kurzor = 0
    for obj in konfig.objekty:
        koniec = kurzor + obj.pocet_riadkov
        cast_orig = [odescapuj_riadok(r) for r in riadky_orig[kurzor:koniec]]
        cast_prekl = [odescapuj_riadok(r) for r in riadky_prekl[kurzor:koniec]]

        if transformator_riadku is not None:
            cast_prekl = [
                transformator_riadku(hodnota, obj, kluc)
                for hodnota, kluc in zip(cast_prekl, obj.kluce_zaznamov, strict=True)
            ]

        rozdelene_bloky[obj.relativna_cesta].append((obj, cast_orig, cast_prekl))
        kurzor = koniec

    upravene_subory: list[Path] = []
    zalohy: list[Path] = []

    for rel_cesta, polozky_suboru in rozdelene_bloky.items():
        cielovy_subor = (koren / rel_cesta).resolve()
        if not cielovy_subor.is_file():
            raise ChybaPrekladaca(f"Cieľový súbor hry sa nenašiel: {cielovy_subor}")

        typ_kontajnera = polozky_suboru[0][0].typ_kontajnera
        sablona_zaloha = _zabezpec_zalohu_originalu(pracovny, rel_cesta, cielovy_subor)
        zalohy.append(sablona_zaloha)

        if typ_kontajnera == "unity_assets":
            hlavicka = analyzuj_hlavicku_assets(sablona_zaloha)
            nahrady_pid: dict[int, bytes] = {}
            for obj_cfg, _, prekl_hodnoty in polozky_suboru:
                obj_meta = hlavicka.najdi_podla_pid(obj_cfg.path_id)
                if obj_meta is None:
                    raise ChybaPrekladaca(
                        f"Objekt '{obj_cfg.meno_objektu}' (PathID={obj_cfg.path_id}) chýba v '{rel_cesta}'."
                    )
                surove_orig = precitaj_objekt_assets(sablona_zaloha, hlavicka, obj_meta)
                if obj_cfg.typ_objektu == "textasset":
                    meno_ta, surovy_text_ta, kodovanie_ta = rozober_textasset(surove_orig)
                    novy_text_ta = zostav_strukturovany_text(
                        povodny_surovy_text=surovy_text_ta,
                        format_obsahu=obj_cfg.format_obsahu,
                        kluce=obj_cfg.kluce_zaznamov,
                        prelozene_hodnoty=prekl_hodnoty,
                        koniec_riadkov=obj_cfg.koniec_riadkov,
                        oddelovac_tabulky=obj_cfg.oddelovac_tabulky,
                        json_odsadenie=obj_cfg.json_odsadenie,
                    )
                    nahrady_pid[obj_cfg.path_id] = zostav_textasset(
                        meno=meno_ta,
                        text=novy_text_ta,
                        kodovanie=obj_cfg.kodovanie or kodovanie_ta,
                    )
                else:
                    offsety = [int(k) for k in obj_cfg.kluce_zaznamov]
                    nahrady_pid[obj_cfg.path_id] = prepis_retazce_monobehaviour(
                        surove_bajty=surove_orig,
                        vybrane_offsety=offsety,
                        nove_hodnoty=prekl_hodnoty,
                    )

            prepis_assets_prudovo(
                zdroj_cesta=sablona_zaloha,
                ciel_cesta=cielovy_subor,
                nahrady_podla_pid=nahrady_pid,
            )
            upravene_subory.append(cielovy_subor)

        elif typ_kontajnera == "unityfs_bundle":
            archiv = nacitaj_unityfs_bundle(sablona_zaloha)
            podla_uzla: dict[str, dict[int, bytes]] = defaultdict(dict)

            for obj_cfg, _, prekl_hodnoty in polozky_suboru:
                uzol = next((u for u in archiv.uzly if u.meno == obj_cfg.uzol_v_bundle), None)
                if uzol is None:
                    raise ChybaPrekladaca(f"Uzol '{obj_cfg.uzol_v_bundle}' sa nenašiel v '{rel_cesta}'.")
                hl_u = analyzuj_hlavicku_assets_z_bajtov(uzol.data, uzol.meno)
                obj_u = hl_u.najdi_podla_pid(obj_cfg.path_id)
                if obj_u is None:
                    raise ChybaPrekladaca(f"Objekt PathID={obj_cfg.path_id} chýba v uzle '{uzol.meno}'.")
                surove_u = uzol.data[
                    hl_u.data_offset + obj_u.relative_start : hl_u.data_offset + obj_u.relative_start + obj_u.byte_size
                ]
                meno_u, surovy_text_u, kod_u = rozober_textasset(surove_u)
                novy_text_u = zostav_strukturovany_text(
                    povodny_surovy_text=surovy_text_u,
                    format_obsahu=obj_cfg.format_obsahu,
                    kluce=obj_cfg.kluce_zaznamov,
                    prelozene_hodnoty=prekl_hodnoty,
                    koniec_riadkov=obj_cfg.koniec_riadkov,
                    oddelovac_tabulky=obj_cfg.oddelovac_tabulky,
                    json_odsadenie=obj_cfg.json_odsadenie,
                )
                podla_uzla[uzol.meno][obj_cfg.path_id] = zostav_textasset(
                    meno=meno_u,
                    text=novy_text_u,
                    kodovanie=obj_cfg.kodovanie or kod_u,
                )

            for uzol in archiv.uzly:
                if uzol.meno in podla_uzla:
                    uzol.data = prepis_assets_v_pamati(uzol.data, podla_uzla[uzol.meno], uzol.meno)
                    uzol.velkost = len(uzol.data)

            prepis_unityfs_bundle(cielovy_subor, archiv)
            upravene_subory.append(cielovy_subor)

        else:  # plain_text
            obj_cfg, _, prekl_hodnoty = polozky_suboru[0]
            surove_b = sablona_zaloha.read_bytes()
            zdroj_kod = "utf-8-sig" if surove_b.startswith(b"\xef\xbb\xbf") else "utf-8"
            povodny_txt = surove_b.decode(zdroj_kod)
            novy_txt = zostav_strukturovany_text(
                povodny_surovy_text=povodny_txt,
                format_obsahu=obj_cfg.format_obsahu,
                kluce=obj_cfg.kluce_zaznamov,
                prelozene_hodnoty=prekl_hodnoty,
                koniec_riadkov=obj_cfg.koniec_riadkov,
                oddelovac_tabulky=obj_cfg.oddelovac_tabulky,
                json_odsadenie=obj_cfg.json_odsadenie,
            )
            ciel_kod = kodovanie_textovych_suborov or obj_cfg.kodovanie or "utf-8"
            docasny = cielovy_subor.with_name(cielovy_subor.name + ".tmp_sk")
            docasny.write_bytes(novy_txt.encode(ciel_kod))
            bezpecne_nahrad_subor(docasny, cielovy_subor)
            upravene_subory.append(cielovy_subor)

    return VysledokImportu(
        validacia=vysledok_val,
        upravene_subory=upravene_subory,
        vytvorene_zalohy=zalohy,
        celkovo_zmenenych_riadkov=vysledok_val.prelozenych_riadkov,
    )


def obnov_zo_zalohy(pracovny_priecinok: Path, cesta_konfiguracia: Path) -> list[Path]:
    """Bezpečne vráti pôvodné anglické súbory zo zálohy Backup/ späť do priečinka hry."""
    pracovny = pracovny_priecinok.resolve()
    konfig = KonfiguraciaPrekladu.nacitaj(cesta_konfiguracia)
    koren = Path(konfig.koren_dat_hry).resolve() if konfig.koren_dat_hry else pracovny

    obnovene: list[Path] = []
    spracovane: set[str] = set()
    for obj in konfig.objekty:
        if obj.relativna_cesta in spracovane:
            continue
        spracovane.add(obj.relativna_cesta)
        zaloha = (pracovny / ZALOHA_PRIECINOK / obj.relativna_cesta).resolve()
        ciel = (koren / obj.relativna_cesta).resolve()
        if not zaloha.is_file():
            raise ChybaPrekladaca(f"Záložný súbor neexistuje: {zaloha}")
        docasny = ciel.with_name(ciel.name + ".tmp_restore")
        shutil.copy2(zaloha, docasny)
        bezpecne_nahrad_subor(docasny, ciel)
        obnovene.append(ciel)
    return obnovene
