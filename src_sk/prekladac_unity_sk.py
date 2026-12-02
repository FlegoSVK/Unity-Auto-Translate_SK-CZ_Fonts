#!/usr/bin/env python3
"""
UnityAutoTranslateSlovak+Fonts – Hlavný spúšťač pre komunitné preklady Unity hier.

Základné režimy (bez vnucovania rozšírení):
  - auto (predvolený): 1. beh (extrakcia) / Re-export / 2. beh (kontrola + záloha + import)
  - analyzuj | extrahuj | skontroluj | importuj | obnov

Voliteľné prepínateľné rozšírenia:
  - Diakritika : --kontrola-diakritiky, --over-proti-fontu, --rezim-diakritiky
  - Fonty      : --rezim fonty-analyza | fonty-sk-cz | fonty-export | fonty-dopln | fonty-import
                 (Pri každej úprave fontov sa VŽDY pridávajú slovenské AJ české znaky a diakritika súčasne!)
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src_sk.extrakcia import (
    najdi_kandidatov_v_priecinku,
    reexportuj_podla_konfiguracie,
    spusti_extrakciu,
)
from src_sk.import_dat import TransformatorRiadku, obnov_zo_zalohy, spusti_import
from src_sk.modely_a_stav import (
    KONFIGURACIA_SUBOR,
    ORIGINAL_SUBOR,
    PREKLAD_SUBOR,
    TRANSLATED_SUBOR,
    ChybaPrekladaca,
    KonfiguraciaPrekladu,
    RezimBehu,
    nacitaj_textove_riadky,
    zisti_stav_priecinka,
)
from src_sk.validacia import naformatuj_spravu_validacie, porovnaj_subory_prekladu


def zostav_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="prekladac_unity_sk",
        description=(
            "UnityAutoTranslateSlovak+Fonts – bezpečná extrakcia, validácia a import prekladov "
            "s voliteľnou úpravou fontov (vždy SK + CZ znaky a diakritika súčasne)."
        ),
    )
    parser.add_argument(
        "--rezim",
        choices=(
            "auto",
            "analyzuj",
            "extrahuj",
            "skontroluj",
            "importuj",
            "obnov",
            "fonty-analyza",
            "fonty-sk-cz",
            "fonty-export",
            "fonty-dopln",
            "fonty-import",
            "fonty-nahrad",
            "fonty-nahrad-obnov",
            "sdf-fallback-analyza",
            "sdf-fallback-pridaj",
            "sdf-fallback-obnov",
            "sdf-prepnuti-dynamic",
            "sdf-prepnuti-obnov",
            "bitmap-analyza",
            "bitmap-nahrad",
            "bitmap-obnov",
        ),
        default="auto",
        help="Režim behu (predvolene 'auto' – základný stavový automat 1. beh / 2. beh).",
    )
    parser.add_argument(
        "--pracovny-priecinok",
        type=Path,
        default=Path.cwd(),
        help="Priečinok pre original.txt, preklad.txt, konfiguracia_prekladu.json a Backup/ (predvolene aktuálny adresár).",
    )
    parser.add_argument(
        "--priecinok-hry",
        type=Path,
        default=None,
        help="Priečinok dát hry (napr. Game alebo Game_Data). Ak nie je zadaný, použije sa --pracovny-priecinok.",
    )
    parser.add_argument(
        "--filter-suboru",
        type=str,
        default=None,
        help="Voliteľný filter názvu herného súboru pri extrakcii/analýze (napr. sharedassets0.assets).",
    )
    parser.add_argument(
        "--meno-objektu",
        action="append",
        default=None,
        help="Meno cieľového objektu na extrakciu (napr. --meno-objektu enUS). Možno zadať viackrát.",
    )
    parser.add_argument(
        "--path-id",
        type=int,
        action="append",
        default=None,
        help="Presné PathID cieľového objektu v Unity súbore (napr. --path-id 2725). Možno zadať viackrát.",
    )
    parser.add_argument(
        "--zahrn-monobehaviour",
        action="store_true",
        help="Pri vyhľadávaní preskúma aj reťazcové polia v objektoch MonoBehaviour.",
    )
    parser.add_argument(
        "--subor-prekladu",
        type=Path,
        default=None,
        help="Vlastná cesta k súboru s prekladom (napr. externý translated.txt namiesto preklad.txt).",
    )
    parser.add_argument(
        "--volne-znacky",
        action="store_true",
        help="Zníži kontrolu RichText značiek (<color>, <b>) z chyby na upozornenie (premenné {...} sa kontrolujú vždy).",
    )
    parser.add_argument(
        "--kodovanie-textu",
        type=str,
        default=None,
        help="Vynútené výstupné kódovanie pri samostatných textových súboroch (predvolene utf-8).",
    )
    parser.add_argument(
        "--neinteraktivne",
        action="store_true",
        help="Zakáže interaktívne dopytovanie v konzole (vhodné pre automatizované behy).",
    )

    # --- Voliteľné rozšírenie 1: Slovenská a česká diakritika (štandardne vypnuté) ---
    skupina_diak = parser.add_argument_group("Voliteľný modul SK/CZ diakritiky (štandardne neaktívny)")
    skupina_diak.add_argument(
        "--kontrola-diakritiky",
        action="store_true",
        help="Zapne kontrolu slovenskej a českej diakritiky a poškodeného kódovania (Mojibake) v preklade.",
    )
    skupina_diak.add_argument(
        "--over-proti-fontu",
        type=str,
        default=None,
        help="Názov herného fontu (napr. 'Brawler-Regular SDF'), voči ktorému sa overia použité SK/CZ znaky.",
    )
    skupina_diak.add_argument(
        "--rezim-diakritiky",
        choices=("ponechat", "odstranit_chybajuce", "bez_diakritiky"),
        default="ponechat",
        help=(
            "Voliteľná úprava diakritiky pri importe: 'ponechat' (predvolené, nič nemení), "
            "'odstranit_chybajuce' (odstráni diakritiku len pri znakoch chýbajúcich vo fonte), "
            "'bez_diakritiky' (úplný prevod SK/CZ diakritiky na ASCII)."
        ),
    )

    # --- Voliteľné rozšírenie 2: Herné fonty (vždy SK + CZ znaky a diakritika súčasne) ---
    skupina_fonty = parser.add_argument_group("Voliteľný modul herných fontov (iba pre --rezim fonty-*)")
    skupina_fonty.add_argument(
        "--priecinok-fontov",
        type=Path,
        default=None,
        help="Priečinok pre exportované / upravené fonty (predvolene <pracovny-priecinok>/fonty_export).",
    )
    skupina_fonty.add_argument(
        "--dopln-sk-cz-pri-exporte",
        action="store_true",
        help="Pri fonty-export rovno doplní kompletné SK aj CZ znaky a diakritiku do vyextrahovaných TTF fontov.",
    )
    skupina_fonty.add_argument(
        "--vsetky-druhy-fontov",
        action="store_true",
        help="Pri fonty-export uloží okrem surových .ttf/.otf fontov aj binárne .tmp_fontasset.bin objekty.",
    )
    skupina_nahrada = parser.add_argument_group(
        "Náhrada fontov štandardným Roboto / Roboto Mono (originály sa neupravujú)"
    )
    skupina_nahrada.add_argument(
        "--kniznica-fontov",
        type=Path,
        default=None,
        help="Priečinok s náhradnými fontmi (predvolene <pracovny-priecinok>/fonty_nahrada).",
    )
    skupina_nahrada.add_argument(
        "--nahrad-vsetky",
        action="store_true",
        help="Nahradí všetky TTF fonty hry (predvolene iba tie, ktorým chýba časť SK+CZ sady).",
    )
    skupina_nahrada.add_argument(
        "--len-analyza",
        action="store_true",
        help="Iba zobrazí plán náhrady a uloží mapovanie_fontov.json, nič nezapisuje do hry.",
    )
    skupina_sdf = parser.add_argument_group(
        "Záložný font pre statické TMP_FontAsset (TMP Settings m_fallbackFontAssets)"
    )
    skupina_sdf.add_argument(
        "--sdf-fallback-pid",
        type=int,
        default=None,
        help="Voliteľné PathID konkrétneho TMP_FontAsset kandidáta pre SK+CZ SDF fallback.",
    )
    skupina_sdf.add_argument(
        "--sdf-fallback-file-id",
        type=int,
        default=None,
        help="Voliteľné fileID pre --sdf-fallback-pid (0 = rovnaký súbor, napr. resources.assets).",
    )
    skupina_sdf.add_argument(
        "--sdf-rezim",
        choices=("auto", "dynamic", "dynamic_os"),
        default="auto",
        help="Cieľový režim pri prepnutí statického TMP_FontAsset (predvolene 'auto').",
    )
    skupina_sdf.add_argument(
        "--os-font",
        type=str,
        default="Arial",
        help="Názov systémového Windows fontu pre režim 'dynamic_os' (predvolene 'Arial').",
    )
    skupina_sdf.add_argument(
        "--os-styl",
        type=str,
        default=None,
        help="Voliteľný štýl pre 'dynamic_os' (Regular, Bold, Italic; predvolene sa odvodí).",
    )
    skupina_sdf.add_argument(
        "--pridat-do-tmp-settings",
        action="store_true",
        help="Po prepnutí statického TMP_FontAsset ho rovno pridá do globálneho fallbacku v TMP Settings.",
    )
    return parser


def _najdi_kniznicu_fontov(args: argparse.Namespace, pracovny: Path) -> Path:
    kniznica = args.kniznica_fontov or (pracovny / "fonty_nahrada")
    if not kniznica.is_dir():
        kniznica = Path(__file__).resolve().parent.parent / "fonty_nahrada"
    return kniznica


def _zabezpec_utf8_konzolu() -> None:
    for prud in (sys.stdout, sys.stderr):
        if hasattr(prud, "reconfigure"):
            try:
                prud.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _priprav_volitelnu_diakritiku(
    args: argparse.Namespace,
    koren_hry: Path,
    cesta_prekladu: Path,
) -> TransformatorRiadku | None:
    aktivne = bool(
        args.kontrola_diakritiky
        or args.over_proti_fontu
        or args.rezim_diakritiky != "ponechat"
    )
    if not aktivne:
        return None

    from src_sk.modul_diakritika import (
        RezimDiakritiky,
        analyzuj_diakritiku_riadkov,
        naformatuj_spravu_diakritiky,
        vytvor_transformator_diakritiky,
    )

    codepointy_fontu: set[int] | None = None
    popis_fontu = ""
    if args.over_proti_fontu or args.rezim_diakritiky == "odstranit_chybajuce":
        from src_sk.modul_fonty import zjednot_codepointy_hlavnych_fontov

        codepointy_fontu, popis_fontu = zjednot_codepointy_hlavnych_fontov(
            koren_dat_hry=koren_hry,
            meno_fontu_filter=args.over_proti_fontu,
        )

    if args.kontrola_diakritiky or args.over_proti_fontu:
        riadky = nacitaj_textove_riadky(cesta_prekladu)
        sprava_diak = analyzuj_diakritiku_riadkov(riadky, podporovane_codepointy_fontu=codepointy_fontu)
        print(naformatuj_spravu_diakritiky(sprava_diak, nazov_fontu=popis_fontu))
        if sprava_diak.ma_problemy_kodovania:
            raise ChybaPrekladaca(
                f"Súbor '{cesta_prekladu.name}' obsahuje poškodené znaky kódovania (Mojibake / U+FFFD). "
                "Opravte uloženie súboru v UTF-8 pred importom."
            )

    return vytvor_transformator_diakritiky(
        rezim=RezimDiakritiky(args.rezim_diakritiky),
        podporovane_codepointy_fontu=codepointy_fontu,
    )


def vykonaj_analyzu(koren_hry: Path, filter_suboru: str | None, zahrn_mono: bool) -> int:
    print(f"=== Analýza lokalizačných dát v: {koren_hry} ===")
    kandidati = najdi_kandidatov_v_priecinku(
        koren_dat_hry=koren_hry,
        zahrn_monobehaviour=zahrn_mono,
        filter_suboru=filter_suboru,
    )
    if not kandidati:
        print("Nenašli sa žiadne podporované lokalizačné objekty.")
        return 0
    for idx, k in enumerate(kandidati, start=1):
        pid_txt = f"PathID={k.path_id}, " if k.path_id else ""
        print(
            f"  [{idx:>2}] {k.relativna_cesta} :: '{k.meno_objektu}' "
            f"({k.typ_objektu}/{k.format_obsahu}, {pid_txt}kódovanie={k.kodovanie}, {k.pocet_riadkov} riadkov)"
        )
        print(f"       Ukážka: {k.ukazka}")
    print(f"\nCelkovo nájdených objektov: {len(kandidati)}")
    return 0


def vykonaj_kontrolu(
    args: argparse.Namespace,
    pracovny: Path,
    koren_hry: Path,
    prisne_znacky: bool,
) -> int:
    stav = zisti_stav_priecinka(pracovny, preferovany_preklad=args.subor_prekladu)
    cesta_orig = stav.cesta_original or (pracovny / ORIGINAL_SUBOR)
    cesta_prekl = args.subor_prekladu or stav.cesta_preklad
    if cesta_prekl is None:
        kandidat_tr = pracovny / TRANSLATED_SUBOR
        cesta_prekl = kandidat_tr if kandidat_tr.is_file() else (pracovny / PREKLAD_SUBOR)

    konfig = (
        KonfiguraciaPrekladu.nacitaj(stav.cesta_konfiguracia)
        if stav.cesta_konfiguracia and stav.cesta_konfiguracia.is_file()
        else None
    )
    efektivny_koren = Path(konfig.koren_dat_hry).resolve() if (konfig and konfig.koren_dat_hry) else koren_hry
    vysledok = porovnaj_subory_prekladu(
        cesta_original=cesta_orig,
        cesta_preklad=cesta_prekl,
        konfiguracia=konfig,
        prisna_kontrola_znackiek=prisne_znacky,
    )
    print(naformatuj_spravu_validacie(vysledok))
    _priprav_volitelnu_diakritiku(args, efektivny_koren, cesta_prekl)
    return 0 if vysledok.je_platny else 2


def hlavny_program(argv: list[str] | None = None) -> int:
    _zabezpec_utf8_konzolu()
    args = zostav_parser().parse_args(argv)

    pracovny = args.pracovny_priecinok.resolve()
    koren_hry = (args.priecinok_hry or pracovny).resolve()
    prisne_znacky = not args.volne_znacky
    interaktivne = not args.neinteraktivne
    priecinok_fontov = (args.priecinok_fontov or (pracovny / "fonty_export")).resolve()

    try:
        if args.rezim in ("sdf-fallback-analyza", "sdf-fallback-pridaj", "sdf-fallback-obnov"):
            from src_sk.modul_sdf_fallback import (
                analyzuj_sdf_fallback,
                aplikuj_sdf_fallback,
                naformatuj_spravu_sdf_fallback,
                obnov_sdf_fallback,
            )

            if args.rezim == "sdf-fallback-analyza":
                subor_s, pid_s, info_s, kand_s = analyzuj_sdf_fallback(koren_hry)
                print(naformatuj_spravu_sdf_fallback(subor_s, pid_s, info_s, kand_s))
                return 0

            if args.rezim == "sdf-fallback-obnov":
                obn_cesta = obnov_sdf_fallback(pracovny)
                print("=== Pôvodné TMP Settings vrátené zo zálohy (preklad textov aj TTF fonty ostali zachované) ===")
                print(f"  [OK] {obn_cesta}")
                return 0

            info_novy, vybrany, zapisalo_sa = aplikuj_sdf_fallback(
                pracovny_priecinok=pracovny,
                koren_dat_hry=koren_hry,
                ciel_file_id=args.sdf_fallback_file_id,
                ciel_path_id=args.sdf_fallback_pid,
                len_analyza=args.len_analyza,
            )
            if args.len_analyza:
                print(f"[Analýza] Odporúčaný SK+CZ SDF fallback: '{vybrany.meno_fontu}' (fileID={vybrany.file_id}, pathID={vybrany.path_id})")
                return 0
            if zapisalo_sa:
                print("=== Globálny SK+CZ SDF záložný font pridaný do TMP Settings ===")
                print(f"  [Pridaný]  '{vybrany.meno_fontu}' (fileID={vybrany.file_id}, pathID={vybrany.path_id})")
                print(f"  [Fallback] Aktuálny zoznam ({info_novy.pocet_fallbackov}): {info_novy.fallback_pptrs}")
            else:
                print(f"[INFO] Font '{vybrany.meno_fontu}' ({vybrany.file_id}, {vybrany.path_id}) už v TMP Settings je.")
            return 0

        if args.rezim in ("sdf-prepnuti-dynamic", "sdf-prepnuti-obnov"):
            from src_sk.modul_sdf_fallback import obnov_sdf_rezim, prepni_sdf_na_dynamic

            if args.rezim == "sdf-prepnuti-obnov":
                obnovene_s = obnov_sdf_rezim(pracovny)
                print("=== Pôvodné TMP_FontAsset režimy vrátené zo zálohy (preklad textov zostal zachovaný) ===")
                for pol in obnovene_s:
                    print(f"  [OK] {pol}")
                return 0

            vysl_s = prepni_sdf_na_dynamic(
                pracovny_priecinok=pracovny,
                koren_dat_hry=koren_hry,
                ciel_path_id=args.sdf_fallback_pid,
                filter_suboru=args.filter_suboru,
                rezim=args.sdf_rezim,
                os_rodina=args.os_font,
                os_styl=args.os_styl,
                pridat_do_tmp_settings=args.pridat_do_tmp_settings,
                len_analyza=args.len_analyza,
            )
            if args.len_analyza:
                print(
                    f"[Analýza] '{vysl_s.meno_fontu}' ({vysl_s.subor_zdroja}, PID={vysl_s.path_id}): "
                    f"{vysl_s.povodny_rezim} -> {vysl_s.novy_rezim} ({vysl_s.nova_os_rodina} {vysl_s.novy_os_styl})"
                )
                return 0
            print("=== Statický TMP_FontAsset prepnutý do dynamického SK+CZ režimu ===")
            print(f"  [Font]   '{vysl_s.meno_fontu}' ({vysl_s.relativna_cesta}, PID={vysl_s.path_id})")
            print(f"  [Režim]  {vysl_s.povodny_rezim} -> {vysl_s.novy_rezim} ({vysl_s.nova_os_rodina} / {vysl_s.novy_os_styl})")
            if vysl_s.pridane_do_tmp_settings:
                print("  [TMP Settings] Pridaný aj na začiatok globálnych fallbackov (m_fallbackFontAssets).")
            return 0

        if args.rezim in ("bitmap-analyza", "bitmap-nahrad", "bitmap-obnov"):
            from src_sk.modul_bitmap_fonty import (
                analyzuj_bitmapove_fonty,
                naformatuj_prehlad_bitmapovych_fontov,
                nahrad_bitmapove_fonty,
                obnov_bitmapove_fonty,
            )

            if args.rezim == "bitmap-analyza":
                bm_fonty = analyzuj_bitmapove_fonty(koren_hry, filter_suboru=args.filter_suboru)
                print(naformatuj_prehlad_bitmapovych_fontov(bm_fonty))
                return 0

            if args.rezim == "bitmap-obnov":
                obnovene_b = obnov_bitmapove_fonty(pracovny)
                print("=== Pôvodné bitmapové fonty a atlasy vrátené zo zálohy (preklad textov zostal zachovaný) ===")
                for pol in obnovene_b:
                    print(f"  [OK] {pol}")
                return 0

            kniznica = _najdi_kniznicu_fontov(args, pracovny)
            vysledky_b = nahrad_bitmapove_fonty(
                pracovny_priecinok=pracovny,
                koren_dat_hry=koren_hry,
                priecinok_kniznice=kniznica,
                nahradit_vsetky=args.nahrad_vsetky,
                len_analyza=args.len_analyza,
                filter_suboru=args.filter_suboru,
            )
            if not vysledky_b:
                print("V hre sa nenašli žiadne BMFont (.fnt) ani Unity Legacy bitmapové fonty.")
                return 0
            print("=== Náhrada bitmapových a BMFont atlasov (vždy vrátane 40/40 SK+CZ) ===")
            for v in vysledky_b:
                stav = "PRESKOČENÝ" if v.preskocit else f"{v.novy_rozmer_atlasu[0]}x{v.novy_rozmer_atlasu[1]} px, {v.pocet_znakov_po} zn."
                print(f"  [{v.typ:<12}] {v.meno_fontu:<24} | {stav} | {v.dovod}")
            return 0

        if args.rezim in ("fonty-nahrad", "fonty-nahrad-obnov"):
            from src_sk.modul_nahrada_fontov import (
                naformatuj_plan_nahrady,
                obnov_povodne_fonty,
                vykonaj_nahradu_fontov,
            )

            if args.rezim == "fonty-nahrad-obnov":
                obnovene_f = obnov_povodne_fonty(pracovny)
                print("=== Pôvodné fonty vrátené zo zálohy (preklad textov zostal zachovaný) ===")
                for m in obnovene_f:
                    print(f"  [OK] {m}")
                return 0

            kniznica = _najdi_kniznicu_fontov(args, pracovny)
            stav_pr = zisti_stav_priecinka(pracovny, preferovany_preklad=args.subor_prekladu)
            plan_n, upoz = vykonaj_nahradu_fontov(
                pracovny_priecinok=pracovny,
                koren_dat_hry=koren_hry,
                priecinok_kniznice=kniznica,
                nahradit_vsetky=args.nahrad_vsetky,
                len_analyza=args.len_analyza,
                filter_suboru=args.filter_suboru,
                cesta_prekladu=stav_pr.cesta_preklad,
            )
            print(naformatuj_plan_nahrady(plan_n))
            for u in upoz:
                print(f"  [UPOZORNENIE] {u}")
            if args.len_analyza:
                print("\n(Režim --len-analyza: do hry sa nič nezapísalo.)")
            else:
                pocet = sum(1 for p in plan_n if not p.preskocit)
                print(f"\n=== Náhrada fontov dokončená: vymenených {pocet}, originály sú v Backup\\ ===")
            return 0

        # --- Voliteľné režimy správy fontov (vždy SK + CZ znaky a diakritika súčasne!) ---
        if args.rezim in ("fonty-analyza", "fonty-sk-cz", "fonty-export", "fonty-dopln", "fonty-import"):
            from src_sk.modul_fonty import (
                FONTY_MANIFEST_SUBOR,
                analyzuj_fonty_v_priecinku,
                automaticky_uprav_a_importuj_fonty_sk_cz,
                dopln_sk_cz_do_priecinka_fontov,
                extrahuj_fonty_hry,
                importuj_upravene_fonty,
                naformatuj_prehlad_fontov,
            )

            if args.rezim == "fonty-analyza":
                fonty = analyzuj_fonty_v_priecinku(koren_hry, filter_suboru=args.filter_suboru)
                print(naformatuj_prehlad_fontov(fonty))
                return 0

            if args.rezim == "fonty-sk-cz":
                print("=== Automatická úprava fontov: pridávam SLOVENSKÉ aj ČESKÉ znaky a diakritiku súčasne ===")
                statistiky, naimportovane = automaticky_uprav_a_importuj_fonty_sk_cz(
                    pracovny_priecinok=pracovny,
                    koren_dat_hry=koren_hry,
                    priecinok_fontov=priecinok_fontov,
                    filter_suboru=args.filter_suboru,
                )
                for st in statistiky:
                    if st.pridane_pismena or st.pridane_znamienka:
                        print(
                            f"  [Doplnené SK+CZ] {st.meno_suboru}: +{len(st.pridane_pismena)} písmen "
                            f"({st.pridane_pismena}), +{st.pridane_znamienka} diakritických znamienok"
                        )
                    else:
                        print(f"  [Už kompletný]  {st.meno_suboru}: už obsahoval všetky SK+CZ znaky aj znamienka")
                print(f"\n=== Spätný import upravených SK+CZ fontov dokončený ({len(naimportovane)} zmenených) ===")
                for meno_f, subor_f, _st in naimportovane:
                    print(f"  [OK] Naimportovaný SK+CZ font '{meno_f}' -> {subor_f}")
                return 0

            if args.rezim == "fonty-export":
                exportovane = extrahuj_fonty_hry(
                    koren_dat_hry=koren_hry,
                    vystupny_priecinok=priecinok_fontov,
                    iba_ttf_otf=not args.vsetky_druhy_fontov,
                    automaticky_dopln_sk_cz=args.dopln_sk_cz_pri_exporte,
                    filter_suboru=args.filter_suboru,
                )
                print(f"=== Extrakcia fontov dokončená ({len(exportovane)} súborov) ===")
                print(f"  Výstupný priečinok : {priecinok_fontov}")
                print(f"  Manifest fontov    : {priecinok_fontov / FONTY_MANIFEST_SUBOR}")
                for f in exportovane:
                    print(f"  [Font] {f.exportovany_subor} ({f.velkost_bajtov} B, ~{f.pocet_znakov} znakov)")
                return 0

            if args.rezim == "fonty-dopln":
                statistiky_d = dopln_sk_cz_do_priecinka_fontov(priecinok_fontov)
                print(f"=== Súčasné doplnenie SK + CZ znakov a diakritiky v '{priecinok_fontov}' ===")
                for st in statistiky_d:
                    if st.pridane_pismena or st.pridane_znamienka:
                        print(
                            f"  [OK] {st.meno_suboru}: pridaných {len(st.pridane_pismena)} SK+CZ písmen "
                            f"({st.pridane_pismena}) a {st.pridane_znamienka} znamienok"
                        )
                    else:
                        print(f"  [OK] {st.meno_suboru}: kompletná SK+CZ sada už bola prítomná")
                return 0

            zmenene_fonty = importuj_upravene_fonty(
                pracovny_priecinok=pracovny,
                priecinok_fontov=priecinok_fontov,
                vzdy_doplnit_sk_cz=True,
            )
            print("=== Spätný import upravených fontov dokončený (vrátane kontroly SK+CZ sady) ===")
            if not zmenene_fonty:
                print("  Žiadny font nebol zmenený oproti originálu v hre.")
            for meno_f, subor_f, st_f in zmenene_fonty:
                extra = (
                    f" [automaticky doplnené SK+CZ: {st_f.pridane_pismena}]"
                    if (st_f and st_f.pridane_pismena)
                    else ""
                )
                print(f"  [OK] Naimportovaný font '{meno_f}' -> {subor_f}{extra}")
            return 0

        # --- Základné režimy ---
        if args.rezim == "analyzuj":
            return vykonaj_analyzu(koren_hry, args.filter_suboru, args.zahrn_monobehaviour)

        if args.rezim == "skontroluj":
            return vykonaj_kontrolu(args, pracovny, koren_hry, prisne_znacky)

        if args.rezim == "obnov":
            cesta_konfig = pracovny / KONFIGURACIA_SUBOR
            obnovene = obnov_zo_zalohy(pracovny, cesta_konfig)
            print("=== Obnova zo zálohy dokončená ===")
            for s in obnovene:
                print(f"  [OK] Obnovený pôvodný súbor: {s}")
            return 0

        if args.rezim == "extrahuj":
            konfig = spusti_extrakciu(
                pracovny_priecinok=pracovny,
                koren_dat_hry=koren_hry,
                filter_suboru=args.filter_suboru,
                vybrane_path_id=args.path_id,
                vybrane_mena=args.meno_objektu,
                zahrn_monobehaviour=args.zahrn_monobehaviour,
                externy_translated=args.subor_prekladu,
                interaktivne=interaktivne,
            )
            print("=== 1. beh (Extrakcia) úspešne dokončený ===")
            print(f"  Referenčný originál : {pracovny / ORIGINAL_SUBOR} ({konfig.celkovy_pocet_riadkov} riadkov)")
            print(f"  Súbor na preklad    : {pracovny / PREKLAD_SUBOR}")
            print(f"  Konfigurácia        : {pracovny / KONFIGURACIA_SUBOR}")
            return 0

        if args.rezim == "importuj":
            stav = zisti_stav_priecinka(pracovny, preferovany_preklad=args.subor_prekladu)
            if stav.rezim != RezimBehu.IMPORT_DRUHY_BEH or not (
                stav.cesta_original and stav.cesta_preklad and stav.cesta_konfiguracia
            ):
                raise ChybaPrekladaca(stav.sprava)
            konfig_imp = KonfiguraciaPrekladu.nacitaj(stav.cesta_konfiguracia)
            efekt_koren = Path(konfig_imp.koren_dat_hry).resolve() if konfig_imp.koren_dat_hry else koren_hry
            transformator = _priprav_volitelnu_diakritiku(args, efekt_koren, stav.cesta_preklad)
            vysledok_imp = spusti_import(
                pracovny_priecinok=pracovny,
                cesta_original=stav.cesta_original,
                cesta_preklad=stav.cesta_preklad,
                cesta_konfiguracia=stav.cesta_konfiguracia,
                prisna_kontrola_znackiek=prisne_znacky,
                kodovanie_textovych_suborov=args.kodovanie_textu,
                transformator_riadku=transformator,
            )
            print(naformatuj_spravu_validacie(vysledok_imp.validacia))
            print("\n=== 2. beh (Import do hry) úspešne dokončený ===")
            for zal in vysledok_imp.vytvorene_zalohy:
                print(f"  [Záloha]   {zal}")
            for upr in vysledok_imp.upravene_subory:
                print(f"  [Zapísané] {upr}")
            return 0

        # Automatický stavový režim (--rezim auto)
        stav = zisti_stav_priecinka(pracovny, preferovany_preklad=args.subor_prekladu)
        print(f"[Stavový automat] {stav.sprava}")

        if stav.rezim == RezimBehu.EXTRAKCIA_PRVY_BEH:
            konfig = spusti_extrakciu(
                pracovny_priecinok=pracovny,
                koren_dat_hry=koren_hry,
                filter_suboru=args.filter_suboru,
                vybrane_path_id=args.path_id,
                vybrane_mena=args.meno_objektu,
                zahrn_monobehaviour=args.zahrn_monobehaviour,
                externy_translated=stav.cesta_externy_translated or args.subor_prekladu,
                interaktivne=interaktivne,
            )
            print("=== 1. beh (Extrakcia) úspešne dokončený ===")
            print(f"  Referenčný originál : {pracovny / ORIGINAL_SUBOR} ({konfig.celkovy_pocet_riadkov} riadkov)")
            print(f"  Súbor na preklad    : {pracovny / PREKLAD_SUBOR}")
            print(f"  Konfigurácia        : {pracovny / KONFIGURACIA_SUBOR}")
            return 0

        if stav.rezim == RezimBehu.REEXPORT_Z_KONFIGURACIE and stav.cesta_konfiguracia:
            konfig = reexportuj_podla_konfiguracie(pracovny, stav.cesta_konfiguracia)
            print("=== Opätovná extrakcia z konfigurácie dokončená ===")
            print(f"  Obnovených riadkov: {konfig.celkovy_pocet_riadkov}")
            return 0

        if (
            stav.rezim == RezimBehu.IMPORT_DRUHY_BEH
            and stav.cesta_original
            and stav.cesta_preklad
            and stav.cesta_konfiguracia
        ):
            konfig_imp = KonfiguraciaPrekladu.nacitaj(stav.cesta_konfiguracia)
            efekt_koren = Path(konfig_imp.koren_dat_hry).resolve() if konfig_imp.koren_dat_hry else koren_hry
            transformator = _priprav_volitelnu_diakritiku(args, efekt_koren, stav.cesta_preklad)
            vysledok_imp = spusti_import(
                pracovny_priecinok=pracovny,
                cesta_original=stav.cesta_original,
                cesta_preklad=stav.cesta_preklad,
                cesta_konfiguracia=stav.cesta_konfiguracia,
                prisna_kontrola_znackiek=prisne_znacky,
                kodovanie_textovych_suborov=args.kodovanie_textu,
                transformator_riadku=transformator,
            )
            print(naformatuj_spravu_validacie(vysledok_imp.validacia))
            print("\n=== 2. beh (Import do hry) úspešne dokončený ===")
            for zal in vysledok_imp.vytvorene_zalohy:
                print(f"  [Záloha]   {zal}")
            for upr in vysledok_imp.upravene_subory:
                print(f"  [Zapísané] {upr}")
            return 0

        raise ChybaPrekladaca(stav.sprava)

    except ChybaPrekladaca as exc:
        print(f"\n[CHYBA] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(hlavny_program())
