"""
Voliteľný modul: NÁHRADA herných fontov štandardným fontom Roboto / Roboto Mono (SK + CZ diakritika).

Pôvodné fonty sa NEUPRAVUJÚ ani nepreupravujú. Nástroj:
  1. zaklasifikuje každý herný TTF font (bezpätkový / úzky / monospace, bold, italic),
  2. priradí mu zodpovedajúci štýl z priečinka `fonty_nahrada/` (Roboto, Roboto Condensed, Roboto Mono),
  3. prispôsobí iba KÓPIU náhradného fontu vertikálnymi metrikami originálu (riadkovanie sa nezmení),
  4. vymení bajty fontu v hre; originál zostáva v `Backup/` a dá sa vrátiť späť.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
import io
import json
from pathlib import Path
import shutil

from .modely_a_stav import ZALOHA_PRIECINOK, ChybaPrekladaca, nacitaj_textove_riadky
from .modul_fonty import (
    FONTY_MANIFEST_SUBOR,
    InfoHernyFont,
    _rozober_unity_font_class128,
    _vymen_ttf_v_class128,
    _zbieraj_fonty_detailne,
    precitaj_codepointy_ttf,
)
from .modul_diakritika import SK_CZ_ZNAKY_SPOLU
from .unity_formaty import (
    analyzuj_hlavicku_assets,
    analyzuj_hlavicku_assets_z_bajtov,
    nacitaj_unityfs_bundle,
    precitaj_objekt_assets,
    prepis_assets_prudovo,
    prepis_assets_v_pamati,
    prepis_unityfs_bundle,
)

__all__ = [
    "MAPOVANIE_SUBOR",
    "MANIFEST_NAHRADY_SUBOR",
    "NahradnyFont",
    "PlanNahrady",
    "klasifikuj_font",
    "nacitaj_kniznicu_nahrad",
    "naformatuj_plan_nahrady",
    "navrhni_plan_nahrady",
    "obnov_povodne_fonty",
    "vykonaj_nahradu_fontov",
]

MAPOVANIE_SUBOR = "mapovanie_fontov.json"
MANIFEST_NAHRADY_SUBOR = "nahrada_fontov_manifest.json"
_KNIZNICA_PODPRIECINOK = "fonty_nahrada"

_SLOVA_MONO = ("mono", "courier", "consolas", "terminal", "console", "typewriter", "dos", "vga", "fixed", "code")
_SLOVA_UZKY = ("condensed", "narrow", "compressed", "anton", "oswald", "bebas", "impact", "league gothic", "gothic")
_SLOVA_BOLD = ("bold", "black", "heavy", "extrabold", "semibold", "demi")
_SLOVA_ITALIC = ("italic", "oblique", "slanted")


@dataclass(slots=True)
class NahradnyFont:
    """Jeden štýl z knižnice náhradných fontov (napr. Roboto Bold Italic)."""

    subor: str
    rodina: str
    kategoria: str  # "sans" | "condensed" | "mono"
    bold: bool
    italic: bool


@dataclass(slots=True)
class PlanNahrady:
    """Navrhnutá výmena jedného herného fontu."""

    info: InfoHernyFont
    kategoria: str
    bold: bool
    italic: bool
    nahrada_subor: str
    dovod: str
    preskocit: bool = False


def _tt_z_bajtov(data: bytes):
    try:
        from fontTools.ttLib import TTFont  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ChybaPrekladaca(
            "Náhrada fontov vyžaduje knižnicu 'fonttools'. Spustite 0_INSTALACIA_KNIZNIC.bat."
        ) from exc
    return TTFont(io.BytesIO(data))


def _nazvy_fontu(tt) -> str:
    casti = []
    for rec in tt["name"].names:
        if rec.nameID in (1, 2, 4, 6, 16, 17):
            try:
                casti.append(rec.toUnicode())
            except Exception:
                pass
    return " ".join(casti).lower()


def klasifikuj_font(ttf_bajty: bytes, meno_hry: str = "") -> tuple[str, bool, bool]:
    """Vráti (kategoria, bold, italic) podľa vlastností fontu (OS/2, post, šírka písmen) a jeho názvu."""
    tt = _tt_z_bajtov(ttf_bajty)
    text = f"{meno_hry.lower()} {_nazvy_fontu(tt)}"

    bold = any(s in text for s in _SLOVA_BOLD)
    italic = any(s in text for s in _SLOVA_ITALIC)
    if "OS/2" in tt:
        os2 = tt["OS/2"]
        bold = bold or os2.usWeightClass >= 600 or bool(os2.fsSelection & 0x20)
        italic = italic or bool(os2.fsSelection & 0x01)
    if "post" in tt and getattr(tt["post"], "italicAngle", 0):
        italic = italic or abs(tt["post"].italicAngle) > 1.0

    je_mono = any(s in text for s in _SLOVA_MONO)
    if "post" in tt and getattr(tt["post"], "isFixedPitch", 0):
        je_mono = True

    je_uzky = any(s in text for s in _SLOVA_UZKY)
    if "OS/2" in tt and tt["OS/2"].usWidthClass <= 4:
        je_uzky = True

    if not je_mono and not je_uzky:
        # Priemerná šírka základných písmen voči em: úzke písma majú pomer pod ~0.45
        try:
            cm = tt.getBestCmap() or {}
            upem = tt["head"].unitsPerEm
            sirky = [tt["hmtx"][cm[ord(c)]][0] for c in "aeonstrilu" if ord(c) in cm]
            if sirky and (sum(sirky) / len(sirky)) / upem < 0.40:
                je_uzky = True
        except Exception:
            pass

    kategoria = "mono" if je_mono else ("condensed" if je_uzky else "sans")
    return kategoria, bold, italic


def nacitaj_kniznicu_nahrad(priecinok: Path) -> list[NahradnyFont]:
    """Prečíta knižnicu náhradných fontov a overí, že každý obsahuje všetkých 40 SK+CZ znakov."""
    if not priecinok.is_dir():
        raise ChybaPrekladaca(f"Priečinok s náhradnými fontami neexistuje: {priecinok}")
    kniznica: list[NahradnyFont] = []
    for subor in sorted(priecinok.glob("*.ttf")):
        data = subor.read_bytes()
        cps = precitaj_codepointy_ttf(data)
        if any(ord(c) not in cps for c in SK_CZ_ZNAKY_SPOLU):
            continue  # font bez kompletnej SK+CZ sady nie je vhodná náhrada
        kat, bold, italic = klasifikuj_font(data, subor.stem)
        tt = _tt_z_bajtov(data)
        rodina = ""
        for rec in tt["name"].names:
            if rec.nameID in (16, 1):
                rodina = rec.toUnicode()
                break
        kniznica.append(NahradnyFont(subor=subor.name, rodina=rodina or subor.stem, kategoria=kat, bold=bold, italic=italic))
    if not kniznica:
        raise ChybaPrekladaca(f"V '{priecinok}' nie je žiadny font s kompletnou SK+CZ sadou.")
    return kniznica


def _vyber_z_kniznice(kniznica: list[NahradnyFont], kategoria: str, bold: bool, italic: bool) -> NahradnyFont:
    def skore(f: NahradnyFont) -> tuple[int, int, int]:
        return (
            0 if f.kategoria == kategoria else 1,
            0 if f.bold == bold else 1,
            0 if f.italic == italic else 1,
        )

    kandidati = list(kniznica)
    # "condensed" bez bold/italic variantu → najbližší; mono vždy len z mono, ak existuje
    return sorted(kandidati, key=skore)[0]


def navrhni_plan_nahrady(
    koren_dat_hry: Path,
    priecinok_kniznice: Path,
    mapovanie_cesta: Path | None = None,
    nahradit_vsetky: bool = False,
    filter_suboru: str | None = None,
) -> list[PlanNahrady]:
    """
    Vytvorí plán výmeny. Štandardne sa menia IBA fonty, ktorým chýba časť SK+CZ sady
    (nahradit_vsetky=True zmení všetky TTF fonty). Ručné priradenia z mapovanie_fontov.json majú prednosť.
    """
    kniznica = nacitaj_kniznicu_nahrad(priecinok_kniznice)
    mena_kniznice = {f.subor for f in kniznica}

    rucne: dict[str, str] = {}
    if mapovanie_cesta is not None and mapovanie_cesta.is_file():
        try:
            rucne = json.loads(mapovanie_cesta.read_text(encoding="utf-8-sig")).get("mapovanie", {})
        except json.JSONDecodeError as exc:
            raise ChybaPrekladaca(f"Súbor '{mapovanie_cesta.name}' nie je platný JSON: {exc}") from exc

    plan: list[PlanNahrady] = []
    for info, _cps, ttf in _zbieraj_fonty_detailne(koren_dat_hry, filter_suboru):
        if info.druh_fontu != "ttf_otf_class128":
            continue
        kat, bold, italic = klasifikuj_font(ttf, info.meno_fontu)
        if info.meno_fontu in rucne:
            subor = rucne[info.meno_fontu]
            if subor not in mena_kniznice:
                raise ChybaPrekladaca(f"Mapovanie pre '{info.meno_fontu}' odkazuje na neznámy/nevhodný font '{subor}'.")
            dovod = "ručné mapovanie"
            preskocit = False
        else:
            vybrany = _vyber_z_kniznice(kniznica, kat, bold, italic)
            subor = vybrany.subor
            kompletny = not info.chybajuce_sk_cz
            preskocit = kompletny and not nahradit_vsetky
            dovod = (
                "už má všetky SK+CZ znaky – ponechaný"
                if preskocit
                else f"chýba {len(info.chybajuce_sk_cz)}/{len(SK_CZ_ZNAKY_SPOLU)} SK+CZ znakov"
            )
        plan.append(PlanNahrady(info=info, kategoria=kat, bold=bold, italic=italic, nahrada_subor=subor, dovod=dovod, preskocit=preskocit))
    return plan


def naformatuj_plan_nahrady(plan: list[PlanNahrady]) -> str:
    if not plan:
        return "V dátach hry sa nenašli žiadne TTF/OTF fonty (ClassID 128)."
    riadky = ["=== Plán náhrady fontov (originály sa nemenia, ostávajú v Backup\\) ==="]
    for p in plan:
        znacka = "PONECHAŤ" if p.preskocit else "NAHRADIŤ "
        styl = ("Bold " if p.bold else "") + ("Italic" if p.italic else "")
        riadky.append(
            f"  [{znacka}] {p.info.relativna_cesta} :: '{p.info.meno_fontu}' (PID {p.info.path_id}) "
            f"[{p.kategoria} {styl.strip() or 'Regular'}] -> {p.nahrada_subor}   ({p.dovod})"
        )
    return "\n".join(riadky)


def _prisposob_metriky(nahrada: bytes, original: bytes) -> bytes:
    """Do KÓPIE náhradného fontu prenesie vertikálne metriky originálu (prepočítané na unitsPerEm náhrady)."""
    try:
        t_n = _tt_z_bajtov(nahrada)
        t_o = _tt_z_bajtov(original)
        upem_n = t_n["head"].unitsPerEm
        upem_o = t_o["head"].unitsPerEm
        if not upem_o or "hhea" not in t_o or "hhea" not in t_n:
            return nahrada
        k = upem_n / upem_o
        asc, desc, gap = t_o["hhea"].ascent, t_o["hhea"].descent, t_o["hhea"].lineGap
        # Bezpečnostná kontrola: pri nezmyselných metrikách originálu ponecháme metriky Roboto
        if asc <= 0 or desc >= 0 or (asc - desc) < upem_o * 0.5 or (asc - desc) > upem_o * 2.5:
            return nahrada
        t_n["hhea"].ascent = int(round(asc * k))
        t_n["hhea"].descent = int(round(desc * k))
        t_n["hhea"].lineGap = int(round(gap * k))
        if "OS/2" in t_n:
            o2 = t_n["OS/2"]
            o2.sTypoAscender = t_n["hhea"].ascent
            o2.sTypoDescender = t_n["hhea"].descent
            o2.sTypoLineGap = t_n["hhea"].lineGap
            o2.usWinAscent = max(0, t_n["hhea"].ascent)
            o2.usWinDescent = max(0, -t_n["hhea"].descent)
            o2.fsSelection |= 1 << 7  # USE_TYPO_METRICS
        buf = io.BytesIO()
        t_n.save(buf)
        return buf.getvalue()
    except Exception:
        return nahrada


def _precitaj_font_z_cesty(info: InfoHernyFont, cesta: Path) -> bytes | None:
    if info.typ_kontajnera == "unity_assets":
        hl = analyzuj_hlavicku_assets(cesta)
        obj = hl.najdi_podla_pid(info.path_id)
        return precitaj_objekt_assets(cesta, hl, obj) if obj else None
    archiv = nacitaj_unityfs_bundle(cesta)
    uzol = next((u for u in archiv.uzly if u.meno == info.uzol_v_bundle), None)
    if uzol is None:
        return None
    hl_u = analyzuj_hlavicku_assets_z_bajtov(uzol.data, uzol.meno)
    o = hl_u.najdi_podla_pid(info.path_id)
    if o is None:
        return None
    return uzol.data[hl_u.data_offset + o.relative_start : hl_u.data_offset + o.relative_start + o.byte_size]


def _zapis_objekty(cesta: Path, typ: str, zmeny: dict[str, dict[int, bytes]]) -> None:
    if typ == "unity_assets":
        prepis_assets_prudovo(cesta, cesta, zmeny[""])
        return
    archiv = nacitaj_unityfs_bundle(cesta)
    for uzol in archiv.uzly:
        if uzol.meno in zmeny:
            uzol.data = prepis_assets_v_pamati(uzol.data, zmeny[uzol.meno], uzol.meno)
            uzol.velkost = len(uzol.data)
    prepis_unityfs_bundle(cesta, archiv)


def _zaloha(pracovny: Path, koren: Path, rel: str) -> None:
    cielova = (pracovny / ZALOHA_PRIECINOK / rel).resolve()
    cielova.parent.mkdir(parents=True, exist_ok=True)
    if not cielova.is_file():
        shutil.copy2((koren / rel).resolve(), cielova)


def vykonaj_nahradu_fontov(
    pracovny_priecinok: Path,
    koren_dat_hry: Path,
    priecinok_kniznice: Path,
    nahradit_vsetky: bool = False,
    len_analyza: bool = False,
    filter_suboru: str | None = None,
    cesta_prekladu: Path | None = None,
) -> tuple[list[PlanNahrady], list[str]]:
    """
    Vykoná výmenu fontov podľa plánu. Vráti (plán, zoznam upozornení).
    S len_analyza=True nič nezapisuje, iba uloží/zobrazí plán a mapovanie.
    """
    pracovny = pracovny_priecinok.resolve()
    koren = koren_dat_hry.resolve()
    mapovanie_cesta = pracovny / MAPOVANIE_SUBOR

    plan = navrhni_plan_nahrady(koren, priecinok_kniznice, mapovanie_cesta, nahradit_vsetky, filter_suboru)
    upozornenia: list[str] = []

    # Návrh mapovania na ručné úpravy (existujúce súbory sa neprepisujú)
    if not mapovanie_cesta.is_file():
        navrh = {
            "poznamka": "Upravte priradenie: 'Meno herného fontu': 'SuborZ_fonty_nahrada.ttf'. Súbor ponechajte v JSON formáte.",
            "mapovanie": {p.info.meno_fontu: p.nahrada_subor for p in plan if not p.preskocit},
        }
        mapovanie_cesta.write_text(json.dumps(navrh, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if len_analyza:
        return plan, upozornenia

    # Kontrola, či náhrada pokrýva všetky znaky použité v preklade
    if cesta_prekladu is not None and cesta_prekladu.is_file():
        pouzite = {ch for r in nacitaj_textove_riadky(cesta_prekladu) for ch in r if ord(ch) >= 0x80}
        for p in plan:
            if p.preskocit:
                continue
            cps = precitaj_codepointy_ttf((priecinok_kniznice / p.nahrada_subor).read_bytes())
            chyba = sorted(ch for ch in pouzite if ord(ch) not in cps)
            if chyba:
                upozornenia.append(f"Font '{p.nahrada_subor}' nepokrýva znaky z prekladu: {''.join(chyba)}")

    podla_suboru: dict[str, list[tuple[PlanNahrady, bytes]]] = defaultdict(list)
    for p in plan:
        if p.preskocit:
            continue
        original_obj = _precitaj_font_z_cesty(p.info, (koren / p.info.relativna_cesta).resolve())
        rozbor = _rozober_unity_font_class128(original_obj) if original_obj else None
        if rozbor is None:
            upozornenia.append(f"Font '{p.info.meno_fontu}' sa nepodarilo načítať, preskočený.")
            continue
        nahrada_surova = (priecinok_kniznice / p.nahrada_subor).read_bytes()
        nahrada_final = _prisposob_metriky(nahrada_surova, rozbor[3])
        podla_suboru[p.info.relativna_cesta].append((p, _vymen_ttf_v_class128(original_obj, nahrada_final)))

    manifest_zaznamy: list[dict] = []
    for rel, polozky in podla_suboru.items():
        _zaloha(pracovny, koren, rel)
        cesta = (koren / rel).resolve()
        typ = polozky[0][0].info.typ_kontajnera
        zmeny: dict[str, dict[int, bytes]] = defaultdict(dict)
        for p, nove in polozky:
            zmeny[p.info.uzol_v_bundle if typ == "unityfs_bundle" else ""][p.info.path_id] = nove
            manifest_zaznamy.append(
                {
                    "relativna_cesta": rel,
                    "typ_kontajnera": typ,
                    "uzol_v_bundle": p.info.uzol_v_bundle,
                    "path_id": p.info.path_id,
                    "meno_fontu": p.info.meno_fontu,
                    "nahrada": p.nahrada_subor,
                }
            )
        _zapis_objekty(cesta, typ, zmeny)

    if manifest_zaznamy:
        manifest_cesta = pracovny / MANIFEST_NAHRADY_SUBOR
        stary = []
        if manifest_cesta.is_file():
            stary = json.loads(manifest_cesta.read_text(encoding="utf-8")).get("nahradene", [])
        kluce = {(z["relativna_cesta"], z["path_id"], z["uzol_v_bundle"]) for z in manifest_zaznamy}
        stary = [z for z in stary if (z["relativna_cesta"], z["path_id"], z["uzol_v_bundle"]) not in kluce]
        manifest_cesta.write_text(
            json.dumps(
                {"koren_dat_hry": str(koren), "nahradene": stary + manifest_zaznamy},
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
    return plan, upozornenia


def obnov_povodne_fonty(pracovny_priecinok: Path) -> list[str]:
    """
    Vráti PÔVODNÉ fonty zo zálohy do hry bez toho, aby sa stratil už naimportovaný preklad textov
    (z `Backup/` sa prenesú iba objekty fontov, zvyšok súboru zostane).
    """
    pracovny = pracovny_priecinok.resolve()
    manifest_cesta = pracovny / MANIFEST_NAHRADY_SUBOR
    if not manifest_cesta.is_file():
        raise ChybaPrekladaca(f"Chýba '{MANIFEST_NAHRADY_SUBOR}' – nie je čo obnovovať.")
    manifest = json.loads(manifest_cesta.read_text(encoding="utf-8"))
    koren = Path(manifest["koren_dat_hry"]).resolve()

    podla: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for z in manifest["nahradene"]:
        podla[(z["relativna_cesta"], z["typ_kontajnera"])].append(z)

    obnovene: list[str] = []
    for (rel, typ), zaznamy in podla.items():
        zaloha = (pracovny / ZALOHA_PRIECINOK / rel).resolve()
        if not zaloha.is_file():
            raise ChybaPrekladaca(f"Chýba záloha: {zaloha}")
        zmeny: dict[str, dict[int, bytes]] = defaultdict(dict)
        for z in zaznamy:
            info = InfoHernyFont(
                relativna_cesta=rel, typ_kontajnera=typ, uzol_v_bundle=z["uzol_v_bundle"], path_id=z["path_id"],
                meno_fontu=z["meno_fontu"], druh_fontu="ttf_otf_class128", pripona_exportu=".ttf",
                velkost_bajtov=0, pocet_znakov=0, podporovane_sk_cz="", chybajuce_sk_cz="",
            )
            povodny = _precitaj_font_z_cesty(info, zaloha)
            if povodny is None:
                raise ChybaPrekladaca(f"Font '{z['meno_fontu']}' sa v zálohe nenašiel.")
            zmeny[z["uzol_v_bundle"] if typ == "unityfs_bundle" else ""][z["path_id"]] = povodny
            obnovene.append(z["meno_fontu"])
        _zapis_objekty((koren / rel).resolve(), typ, zmeny)
    manifest_cesta.unlink()
    return obnovene
