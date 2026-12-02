"""1. beh (Extrakcia): vyhľadanie lokalizačných dát v hre a generovanie original.txt, preklad.txt a konfigurácie."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import shutil

from .modely_a_stav import (
    KONFIGURACIA_SUBOR,
    ORIGINAL_SUBOR,
    PREKLAD_SUBOR,
    ZALOHA_PRIECINOK,
    ChybaPrekladaca,
    KonfiguraciaPrekladu,
    ZaznamObjektu,
    uloz_textove_riadky,
    vypocitaj_sha256_suboru,
)
from .unity_formaty import (
    analyzuj_hlavicku_assets,
    analyzuj_hlavicku_assets_z_bajtov,
    escapuj_riadok,
    nacitaj_unityfs_bundle,
    najdi_retazce_monobehaviour,
    precitaj_meno_monobehaviour,
    precitaj_objekt_assets,
    rozober_strukturovany_text,
    rozober_textasset,
)

__all__ = [
    "KandidatExtrakcie",
    "najdi_kandidatov_v_priecinku",
    "reexportuj_podla_konfiguracie",
    "spusti_extrakciu",
]

_IGNOROVANE_TEXT_SUBORY = frozenset(
    {
        "original.txt",
        "preklad.txt",
        "translated.txt",
        "konfiguracia_prekladu.json",
        "translation_config.json",
        "runtimeinitializeonloads.json",
        "scriptingassemblies.json",
        "unityservicesprojectconfiguration.json",
        "app.info",
        "boot.config",
        "steamworks.net.txt",
        "crash.txt",
    }
)

_IGNOROVANE_TEXTASSET_MENA = frozenset(
    {
        "performancetestrunsettings",
        "performancetestruninfo",
        "linebreaking leading characters",
        "linebreaking following characters",
    }
)


@dataclass(slots=True)
class KandidatExtrakcie:
    """Nájdený lokalizovateľný objekt v dátach hry pripravený na výber a extrakciu."""

    relativna_cesta: str
    absolutna_cesta: Path
    typ_kontajnera: str  # "unity_assets" | "unityfs_bundle" | "plain_text"
    typ_objektu: str  # "textasset" | "monobehaviour" | "plain_file"
    path_id: int
    meno_objektu: str
    format_obsahu: str
    kodovanie: str
    pocet_riadkov: int
    ukazka: str
    uzol_v_bundle: str = ""


_IGNOROVANE_PRIECINKY = frozenset(
    {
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
)


def _je_v_zalohe(cesta: Path, koren: Path) -> bool:
    try:
        rel = cesta.relative_to(koren)
        return any(cast.lower() in _IGNOROVANE_PRIECINKY for cast in rel.parts[:-1])
    except ValueError:
        return False


def _je_kandidat_assets_subor(cesta: Path) -> bool:
    meno = cesta.name.lower()
    if meno.endswith((".ress", ".resource", ".bak", ".tmp", ".tmp_sk", ".manifest", ".hash")):
        return False
    if meno.endswith(".assets") or meno == "globalgamemanagers":
        return True
    if meno.startswith("level") and meno[5:].isdigit():
        return True
    return False


def _formatuj_ukazku(hodnoty: list[str], max_poloziek: int = 3) -> str:
    ukazky = [escapuj_riadok(h)[:40] for h in hodnoty[:max_poloziek]]
    return " | ".join(ukazky)


def najdi_kandidatov_v_priecinku(
    koren_dat_hry: Path,
    zahrn_monobehaviour: bool = False,
    zahrn_textove_subory: bool = True,
    filter_suboru: str | None = None,
) -> list[KandidatExtrakcie]:
    """Prehľadá priečinok hry (*_Data alebo zadaný adresár) a vráti kandidátov na preklad."""
    koren = koren_dat_hry.resolve()
    if not koren.is_dir():
        raise ChybaPrekladaca(f"Priečinok dát hry neexistuje: {koren}")

    kandidati: list[KandidatExtrakcie] = []

    # 1. Unity SerializedFile (.assets)
    for subor in sorted(koren.rglob("*")):
        if not subor.is_file() or _je_v_zalohe(subor, koren):
            continue
        rel_cesta = subor.relative_to(koren).as_posix()
        if filter_suboru and filter_suboru.lower() not in rel_cesta.lower() and filter_suboru.lower() not in subor.name.lower():
            continue

        if _je_kandidat_assets_subor(subor):
            try:
                hlavicka = analyzuj_hlavicku_assets(subor)
            except ChybaPrekladaca:
                continue

            for obj in hlavicka.objekty:
                if obj.class_id == 49:  # TextAsset
                    try:
                        surove = precitaj_objekt_assets(subor, hlavicka, obj)
                        meno, text, kodovanie = rozober_textasset(surove)
                        if meno.strip().lower() in _IGNOROVANE_TEXTASSET_MENA:
                            continue
                        rozbor = rozober_strukturovany_text(text)
                        if rozbor.hodnoty:
                            kandidati.append(
                                KandidatExtrakcie(
                                    relativna_cesta=rel_cesta,
                                    absolutna_cesta=subor,
                                    typ_kontajnera="unity_assets",
                                    typ_objektu="textasset",
                                    path_id=obj.path_id,
                                    meno_objektu=meno or f"TextAsset_{obj.path_id}",
                                    format_obsahu=rozbor.format_obsahu,
                                    kodovanie=kodovanie,
                                    pocet_riadkov=len(rozbor.hodnoty),
                                    ukazka=_formatuj_ukazku(rozbor.hodnoty),
                                )
                            )
                    except ChybaPrekladaca:
                        continue

                elif zahrn_monobehaviour and obj.class_id == 114 and 36 <= obj.byte_size <= 4 * 1024 * 1024:
                    try:
                        surove_m = precitaj_objekt_assets(subor, hlavicka, obj)
                        meno_m = precitaj_meno_monobehaviour(surove_m)
                        if meno_m.lower().endswith(" sdf") or "font" in meno_m.lower():
                            continue
                        retazce = najdi_retazce_monobehaviour(surove_m)
                        if retazce:
                            kandidati.append(
                                KandidatExtrakcie(
                                    relativna_cesta=rel_cesta,
                                    absolutna_cesta=subor,
                                    typ_kontajnera="unity_assets",
                                    typ_objektu="monobehaviour",
                                    path_id=obj.path_id,
                                    meno_objektu=meno_m or f"MonoBehaviour_{obj.path_id}",
                                    format_obsahu="mono_strings",
                                    kodovanie="utf-8",
                                    pocet_riadkov=len(retazce),
                                    ukazka=_formatuj_ukazku([r.text for r in retazce]),
                                )
                            )
                    except ChybaPrekladaca:
                        continue

        # 2. UnityFS .bundle / .unity3d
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
                for obj in hl_u.objekty:
                    if obj.class_id == 49:
                        surove_u = uzol.data[hl_u.data_offset + obj.relative_start : hl_u.data_offset + obj.relative_start + obj.byte_size]
                        try:
                            meno_u, text_u, kod_u = rozober_textasset(surove_u)
                            rozbor_u = rozober_strukturovany_text(text_u)
                            if rozbor_u.hodnoty:
                                kandidati.append(
                                    KandidatExtrakcie(
                                        relativna_cesta=rel_cesta,
                                        absolutna_cesta=subor,
                                        typ_kontajnera="unityfs_bundle",
                                        typ_objektu="textasset",
                                        path_id=obj.path_id,
                                        meno_objektu=meno_u or f"TextAsset_{obj.path_id}",
                                        format_obsahu=rozbor_u.format_obsahu,
                                        kodovanie=kod_u,
                                        pocet_riadkov=len(rozbor_u.hodnoty),
                                        ukazka=_formatuj_ukazku(rozbor_u.hodnoty),
                                        uzol_v_bundle=uzol.meno,
                                    )
                                )
                        except ChybaPrekladaca:
                            continue

        # 3. Samostatné textové súbory (.json / .csv / .tsv / .xml)
        elif zahrn_textove_subory and subor.suffix.lower() in (".json", ".csv", ".tsv", ".xml"):
            if subor.name.lower() in _IGNOROVANE_TEXT_SUBORY:
                continue
            try:
                surove_b = subor.read_bytes()
                kod_sub = "utf-8-sig" if surove_b.startswith(b"\xef\xbb\xbf") else "utf-8"
                text_sub = surove_b.decode(kod_sub)
                rozbor_sub = rozober_strukturovany_text(text_sub)
                if rozbor_sub.hodnoty:
                    kandidati.append(
                        KandidatExtrakcie(
                            relativna_cesta=rel_cesta,
                            absolutna_cesta=subor,
                            typ_kontajnera="plain_text",
                            typ_objektu="plain_file",
                            path_id=0,
                            meno_objektu=subor.name,
                            format_obsahu=rozbor_sub.format_obsahu,
                            kodovanie=kod_sub,
                            pocet_riadkov=len(rozbor_sub.hodnoty),
                            ukazka=_formatuj_ukazku(rozbor_sub.hodnoty),
                        )
                    )
            except (OSError, UnicodeDecodeError, ChybaPrekladaca):
                continue

    return kandidati


def _extrahuj_jedneho_kandidata(kand: KandidatExtrakcie) -> tuple[ZaznamObjektu, list[str]]:
    """Vytiahne escapované 1-riadkové reťazce a vytvorí presný ZaznamObjektu pre konfiguráciu."""
    if kand.typ_kontajnera == "unity_assets":
        hl = analyzuj_hlavicku_assets(kand.absolutna_cesta)
        obj = hl.najdi_podla_pid(kand.path_id)
        if obj is None:
            raise ChybaPrekladaca(f"Objekt PathID={kand.path_id} sa nenašiel v '{kand.relativna_cesta}'.")
        surove = precitaj_objekt_assets(kand.absolutna_cesta, hl, obj)
        if kand.typ_objektu == "textasset":
            meno, text, kodovanie = rozober_textasset(surove)
            rozbor = rozober_strukturovany_text(text, kand.format_obsahu)
            riadky = [escapuj_riadok(h) for h in rozbor.hodnoty]
            return (
                ZaznamObjektu(
                    relativna_cesta=kand.relativna_cesta,
                    typ_kontajnera="unity_assets",
                    typ_objektu="textasset",
                    path_id=kand.path_id,
                    meno_objektu=meno,
                    format_obsahu=rozbor.format_obsahu,
                    kodovanie=kodovanie,
                    oddelovac_tabulky=rozbor.oddelovac_tabulky,
                    koniec_riadkov=rozbor.koniec_riadkov,
                    json_odsadenie=rozbor.json_odsadenie,
                    kluce_zaznamov=rozbor.kluce,
                    pocet_riadkov=len(riadky),
                ),
                riadky,
            )
        retazce = najdi_retazce_monobehaviour(surove)
        riadky_m = [escapuj_riadok(r.text) for r in retazce]
        return (
            ZaznamObjektu(
                relativna_cesta=kand.relativna_cesta,
                typ_kontajnera="unity_assets",
                typ_objektu="monobehaviour",
                path_id=kand.path_id,
                meno_objektu=kand.meno_objektu,
                format_obsahu="mono_strings",
                kodovanie="utf-8",
                kluce_zaznamov=[str(r.offset) for r in retazce],
                pocet_riadkov=len(riadky_m),
            ),
            riadky_m,
        )

    if kand.typ_kontajnera == "unityfs_bundle":
        archiv = nacitaj_unityfs_bundle(kand.absolutna_cesta)
        uzol = next((u for u in archiv.uzly if u.meno == kand.uzol_v_bundle), None)
        if uzol is None:
            raise ChybaPrekladaca(f"Uzol '{kand.uzol_v_bundle}' sa nenašiel v bundle '{kand.relativna_cesta}'.")
        hl_u = analyzuj_hlavicku_assets_z_bajtov(uzol.data, uzol.meno)
        obj_u = hl_u.najdi_podla_pid(kand.path_id)
        if obj_u is None:
            raise ChybaPrekladaca(f"Objekt PathID={kand.path_id} sa nenašiel v uzle '{uzol.meno}'.")
        surove_u = uzol.data[hl_u.data_offset + obj_u.relative_start : hl_u.data_offset + obj_u.relative_start + obj_u.byte_size]
        meno_u, text_u, kod_u = rozober_textasset(surove_u)
        rozbor_u = rozober_strukturovany_text(text_u, kand.format_obsahu)
        riadky_u = [escapuj_riadok(h) for h in rozbor_u.hodnoty]
        return (
            ZaznamObjektu(
                relativna_cesta=kand.relativna_cesta,
                typ_kontajnera="unityfs_bundle",
                typ_objektu="textasset",
                path_id=kand.path_id,
                meno_objektu=meno_u,
                format_obsahu=rozbor_u.format_obsahu,
                kodovanie=kod_u,
                uzol_v_bundle=uzol.meno,
                oddelovac_tabulky=rozbor_u.oddelovac_tabulky,
                koniec_riadkov=rozbor_u.koniec_riadkov,
                json_odsadenie=rozbor_u.json_odsadenie,
                kluce_zaznamov=rozbor_u.kluce,
                pocet_riadkov=len(riadky_u),
            ),
            riadky_u,
        )

    # plain_text
    surove_b = kand.absolutna_cesta.read_bytes()
    kod_p = "utf-8-sig" if surove_b.startswith(b"\xef\xbb\xbf") else "utf-8"
    text_p = surove_b.decode(kod_p)
    rozbor_p = rozober_strukturovany_text(text_p, kand.format_obsahu)
    riadky_p = [escapuj_riadok(h) for h in rozbor_p.hodnoty]
    return (
        ZaznamObjektu(
            relativna_cesta=kand.relativna_cesta,
            typ_kontajnera="plain_text",
            typ_objektu="plain_file",
            path_id=0,
            meno_objektu=kand.meno_objektu,
            format_obsahu=rozbor_p.format_obsahu,
            kodovanie=kod_p,
            oddelovac_tabulky=rozbor_p.oddelovac_tabulky,
            koniec_riadkov=rozbor_p.koniec_riadkov,
            json_odsadenie=rozbor_p.json_odsadenie,
            kluce_zaznamov=rozbor_p.kluce,
            pocet_riadkov=len(riadky_p),
        ),
        riadky_p,
    )


def _vyber_kandidatov_interaktivne(kandidati: list[KandidatExtrakcie]) -> list[KandidatExtrakcie]:
    print("\n=== Nájdené lokalizovateľné objekty v dátach hry ===")
    for idx, k in enumerate(kandidati, start=1):
        pid_info = f", PathID={k.path_id}" if k.path_id else ""
        print(
            f"  [{idx:>2}] {k.relativna_cesta} -> '{k.meno_objektu}' "
            f"({k.format_obsahu}{pid_info}, {k.pocet_riadkov} riadkov)"
        )
        print(f"       Ukážka: {k.ukazka}")
    vyber = input("\nZadajte čísla objektov na extrakciu (napr. 1 alebo 1,3; 'vsetko' pre všetky): ").strip()
    if not vyber:
        raise ChybaPrekladaca("Nebol vybraný žiadny objekt na extrakciu.")
    if vyber.lower() in ("vsetko", "all", "*"):
        return kandidati
    zvolene: list[KandidatExtrakcie] = []
    for cast in vyber.replace(";", ",").split(","):
        cast = cast.strip()
        if not cast.isdigit():
            raise ChybaPrekladaca(f"Neplatná voľba '{cast}'. Zadajte poradové číslo zo zoznamu.")
        poradie = int(cast)
        if not (1 <= poradie <= len(kandidati)):
            raise ChybaPrekladaca(f"Číslo {poradie} je mimo rozsahu 1..{len(kandidati)}.")
        zvolene.append(kandidati[poradie - 1])
    return zvolene


def spusti_extrakciu(
    pracovny_priecinok: Path,
    koren_dat_hry: Path,
    filter_suboru: str | None = None,
    vybrane_path_id: list[int] | None = None,
    vybrane_mena: list[str] | None = None,
    zahrn_monobehaviour: bool = False,
    externy_translated: Path | None = None,
    interaktivne: bool = True,
) -> KonfiguraciaPrekladu:
    """
    1. beh: Vyhľadá vybrané objekty, vygeneruje original.txt, preklad.txt (v UTF-8)
    a konfiguracia_prekladu.json. Ak je zadaný externý translated.txt, prekopíruje/zachová ho na kontrolu.
    """
    pracovny = pracovny_priecinok.resolve()
    koren = koren_dat_hry.resolve()
    pracovny.mkdir(parents=True, exist_ok=True)

    kandidati = najdi_kandidatov_v_priecinku(
        koren_dat_hry=koren,
        zahrn_monobehaviour=zahrn_monobehaviour,
        filter_suboru=filter_suboru,
    )
    if not kandidati:
        raise ChybaPrekladaca(f"V priečinku '{koren}' sa nenašli žiadne preložiteľné objekty.")

    vybrani: list[KandidatExtrakcie] = []
    if vybrane_path_id:
        množina_pid = set(vybrane_path_id)
        vybrani = [k for k in kandidati if k.path_id in množina_pid]
    elif vybrane_mena:
        mena_male = {m.strip().lower() for m in vybrane_mena}
        vybrani = [k for k in kandidati if k.meno_objektu.strip().lower() in mena_male]
    elif not interaktivne and len(kandidati) == 1:
        vybrani = kandidati
    elif interaktivne:
        vybrani = _vyber_kandidatov_interaktivne(kandidati)
    else:
        raise ChybaPrekladaca(
            f"Nájdených viacero objektov ({len(kandidati)}). V neinteraktívnom režime zadajte --meno-objektu alebo --path-id."
        )

    if not vybrani:
        raise ChybaPrekladaca("Žiadny objekt nezodpovedá zadanému filtru (--meno-objektu / --path-id).")

    zaznamy_objektov: list[ZaznamObjektu] = []
    vsetky_riadky: list[str] = []

    for kand in vybrani:
        zaznam, riadky = _extrahuj_jedneho_kandidata(kand)
        zaznamy_objektov.append(zaznam)
        vsetky_riadky.extend(riadky)

    if not vsetky_riadky:
        raise ChybaPrekladaca("Extrahovaný výber neobsahuje žiadne preložiteľné riadky.")

    cesta_orig = pracovny / ORIGINAL_SUBOR
    cesta_preklad = pracovny / PREKLAD_SUBOR
    cesta_konfig = pracovny / KONFIGURACIA_SUBOR

    uloz_textove_riadky(cesta_orig, vsetky_riadky, kodovanie="utf-8")

    if externy_translated is not None and externy_translated.is_file():
        if externy_translated.resolve() != cesta_preklad.resolve():
            shutil.copy2(externy_translated, cesta_preklad)
    elif not cesta_preklad.is_file():
        uloz_textove_riadky(cesta_preklad, vsetky_riadky, kodovanie="utf-8")

    orig_sha = vypocitaj_sha256_suboru(cesta_orig)
    konfig = KonfiguraciaPrekladu(
        verzia_formatu=1,
        koren_dat_hry=str(koren),
        kodovanie_pracovnych_suborov="utf-8",
        original_sha256=orig_sha,
        celkovy_pocet_riadkov=len(vsetky_riadky),
        objekty=zaznamy_objektov,
    )
    konfig.uloz(cesta_konfig)
    return konfig


def reexportuj_podla_konfiguracie(pracovny_priecinok: Path, cesta_konfiguracie: Path) -> KonfiguraciaPrekladu:
    """Znova vygeneruje original.txt a preklad.txt podľa existujúcej konfiguracia_prekladu.json."""
    stara_konfig = KonfiguraciaPrekladu.nacitaj(cesta_konfiguracie)
    koren = Path(stara_konfig.koren_dat_hry) if stara_konfig.koren_dat_hry else pracovny_priecinok.resolve()
    pracovny = pracovny_priecinok.resolve()

    nove_objekty: list[ZaznamObjektu] = []
    vsetky_riadky: list[str] = []

    for obj in stara_konfig.objekty:
        abs_cesta = (koren / obj.relativna_cesta).resolve()
        # Ak už existuje záloha v Backup/, čítame čistý anglický originál zo zálohy!
        zaloha = pracovny / ZALOHA_PRIECINOK / obj.relativna_cesta
        zdroj = zaloha if zaloha.is_file() else abs_cesta
        if not zdroj.is_file():
            raise ChybaPrekladaca(f"Zdrojový herný súbor neexistuje: {abs_cesta}")

        kand = KandidatExtrakcie(
            relativna_cesta=obj.relativna_cesta,
            absolutna_cesta=zdroj,
            typ_kontajnera=obj.typ_kontajnera,
            typ_objektu=obj.typ_objektu,
            path_id=obj.path_id,
            meno_objektu=obj.meno_objektu,
            format_obsahu=obj.format_obsahu,
            kodovanie=obj.kodovanie,
            pocet_riadkov=obj.pocet_riadkov,
            ukazka="",
            uzol_v_bundle=obj.uzol_v_bundle,
        )
        novy_zaznam, riadky = _extrahuj_jedneho_kandidata(kand)
        nove_objekty.append(novy_zaznam)
        vsetky_riadky.extend(riadky)

    cesta_orig = pracovny / ORIGINAL_SUBOR
    cesta_preklad = pracovny / PREKLAD_SUBOR
    uloz_textove_riadky(cesta_orig, vsetky_riadky, kodovanie="utf-8")
    if not cesta_preklad.is_file():
        uloz_textove_riadky(cesta_preklad, vsetky_riadky, kodovanie="utf-8")

    nova_konfig = KonfiguraciaPrekladu(
        verzia_formatu=stara_konfig.verzia_formatu,
        koren_dat_hry=str(koren),
        kodovanie_pracovnych_suborov="utf-8",
        original_sha256=vypocitaj_sha256_suboru(cesta_orig),
        celkovy_pocet_riadkov=len(vsetky_riadky),
        objekty=nove_objekty,
    )
    nova_konfig.uloz(cesta_konfiguracie)
    return nova_konfig
