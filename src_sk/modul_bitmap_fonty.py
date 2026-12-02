"""
Voliteľný modul pre bitmapové a predbakené atlasové fonty v Unity hrách:
  1) `BMFont` (.fnt v textovom alebo XML formáte + obrázok .png / Unity TextAsset + Texture2D)
  2) Klasický Unity bitmapový `Font` (`ClassID 128` bez TTF `m_FontData`, s `m_CharacterRects` + `Texture2D`)

Pre oba typy vygeneruje nový ostrý atlas (RGBA32 alebo Alpha8) z knižnice `Roboto` / `Roboto Mono`
pomocou knižnice `Pillow`, pričom vždy pridá kompletnú sadu slovenských AJ českých znakov súčasne.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
import re
import shutil
import struct
import xml.etree.ElementTree as ET

from .modely_a_stav import ZALOHA_PRIECINOK, ChybaPrekladaca
from .modul_diakritika import SK_CZ_ZNAKY_SPOLU
from .modul_fonty import _over_a_najdi_sfnt_tabulky, _vyhodnot_sk_cz
from .modul_nahrada_fontov import nacitaj_kniznicu_nahrad
from .modul_sdf_fallback import _najdi_assets_subory
from .unity_formaty import (
    HlavickaAssets,
    analyzuj_hlavicku_assets,
    citaj_zarovnany_retazec,
    precitaj_objekt_assets,
    prepis_assets_prudovo,
    zarovnaj,
)

__all__ = [
    "BITMAP_MANIFEST_SUBOR",
    "InfoBmFont",
    "InfoTexture2D",
    "InfoUnityBitmapFont",
    "MetrikaGlyfu",
    "VysledokBitmapNahrady",
    "ZaznamBitmapFontu",
    "analyzuj_bitmapove_fonty",
    "naformatuj_prehlad_bitmapovych_fontov",
    "nahrad_bitmapove_fonty",
    "obnov_bitmapove_fonty",
    "parsuj_bmfont_text",
    "prepis_texture2d_inline",
    "prepis_unity_bitmap_font",
    "rozober_texture2d",
    "rozober_unity_bitmap_font",
    "vygeneruj_bitmapovy_atlas",
    "vygeneruj_bmfont_text",
]

BITMAP_MANIFEST_SUBOR = "bitmap_fonty_manifest.json"
DOPLNKOVA_INTERPUNKCIA = '„“”‚‘’–—…€°×§©®™±•'
ZAKLADNA_SADA_ZNAKOV = (
    "".join(chr(cp) for cp in range(32, 127))
    + SK_CZ_ZNAKY_SPOLU
    + DOPLNKOVA_INTERPUNKCIA
)


def _importuj_pil():
    try:
        from PIL import Image, ImageDraw, ImageFont  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ChybaPrekladaca(
            "Bitmapové a atlasové fonty vyžadujú knižnicu 'pillow'. "
            "Spustite 0_INSTALACIA_KNIZNIC.bat (alebo: pip install pillow)."
        ) from exc
    return Image, ImageDraw, ImageFont


@dataclass(slots=True)
class MetrikaGlyfu:
    """Pozícia a metrika jedného znaku v novom bitmapovom atlase."""

    codepoint: int
    x: int
    y: int
    width: int
    height: int
    xoffset: int
    yoffset: int
    xadvance: int


@dataclass(slots=True)
class InfoTexture2D:
    """Rozobraná hlavička a umiestnenie obrazových dát objektu Unity `Texture2D` (`ClassID 28`)."""

    meno: str
    offset_sirka: int
    sirka: int
    vyska: int
    complete_image_size: int
    mips_stripped: int
    texture_format: int
    mip_count: int
    offset_image_data_len: int
    image_data_len: int
    offset_stream_data: int
    stream_offset_je_u64: bool


@dataclass(slots=True)
class InfoBmFont:
    """Rozobraný `BMFont` súbor (textový alebo XML formát)."""

    format_suboru: str  # "text" | "xml"
    face: str
    velkost_px: int
    line_height: int
    base: int
    scale_w: int
    scale_h: int
    subory_stran: list[str]
    znakove_id: list[int]
    surovy_xml_koren: str = ""


@dataclass(slots=True)
class InfoUnityBitmapFont:
    """Rozobraný Unity bitmapový `Font` (`ClassID 128` bez `m_FontData`, s `m_CharacterRects`)."""

    meno: str
    line_spacing: float
    font_size: float
    tex_file_id: int
    tex_path_id: int
    offset_rects: int
    koniec_rects: int
    codepointy: list[int]
    priemerna_vyska_px: int


@dataclass(slots=True)
class ZaznamBitmapFontu:
    """Nájdený bitmapový alebo BMFont atlas v hre."""

    typ: str  # "bmfont_subor" | "bmfont_asset" | "unity_bitmap"
    meno_fontu: str
    relativna_cesta: str
    subor_textury: str
    path_id_fontu: int
    path_id_textury: int
    velkost_px: int
    rozmer_atlasu: tuple[int, int]
    celkovy_pocet_znakov: int
    podporovane_sk_cz_pocet: int
    chybajuce_sk_cz: str
    poznamka: str = ""


@dataclass(slots=True)
class VysledokBitmapNahrady:
    """Výsledok nahradenia jedného bitmapového fontu novým SK+CZ atlasom."""

    typ: str
    meno_fontu: str
    relativna_cesta: str
    nahrada_ttf: str
    novy_rozmer_atlasu: tuple[int, int]
    pocet_znakov_pred: int
    pocet_znakov_po: int
    chybajuce_sk_cz_pred: str
    preskocit: bool = False
    dovod: str = ""


# ============================================================================
# Výber Roboto TTF & generovanie bitmapového atlasu (Pillow)
# ============================================================================


def _vyber_roboto_ttf(meno_fontu: str, priecinok_kniznice: Path) -> Path:
    kniznica = nacitaj_kniznicu_nahrad(priecinok_kniznice)
    txt = meno_fontu.lower()
    je_mono = any(k in txt for k in ("mono", "dos", "vga", "console", "terminal", "code", "courier", "pixel", "8bit"))
    je_uzky = any(k in txt for k in ("condensed", "narrow", "highway"))
    je_bold = "bold" in txt or "black" in txt or "heavy" in txt
    je_italic = "italic" in txt or "oblique" in txt
    kat = "mono" if je_mono else ("condensed" if je_uzky else "sans")

    def skore(f):
        return (
            0 if f.kategoria == kat else (1 if f.kategoria == "sans" else 2),
            0 if f.bold == je_bold else 1,
            0 if f.italic == je_italic else 1,
        )

    najlepsi = sorted(kniznica, key=skore)[0]
    return priecinok_kniznice / najlepsi.subor


def vygeneruj_bitmapovy_atlas(
    cesta_ttf: Path,
    velkost_px: int,
    codepointy: set[int],
    padding: int = 2,
    max_rozmer: int = 2048,
):
    """
    Vykreslí biely RGBA bitmapový atlas na priehľadnom pozadí zo zvoleného `.ttf` fontu
    pre všetky požadované codepointy (+ základný ASCII + všetkých 40 SK+CZ znakov).
    """
    Image, ImageDraw, ImageFont = _importuj_pil()
    velkost = max(12, min(128, int(velkost_px)))
    font = ImageFont.truetype(str(cesta_ttf), size=velkost)
    ascent, descent = font.getmetrics()
    line_height = max(velkost, ascent + descent)
    baseline = ascent

    vsetky_cp = sorted({ord(z) for z in ZAKLADNA_SADA_ZNAKOV} | set(codepointy))
    merania: list[tuple[int, int, int, int, int, int, object]] = []
    # (cp, x0, y0, w, h, xadvance, glyph_mask_or_None)
    for cp in vsetky_cp:
        znak = chr(cp)
        try:
            adv = max(1, int(round(font.getlength(znak))))
        except Exception:
            adv = max(1, velkost // 2)
        bbox = font.getbbox(znak, anchor="ls")
        if bbox is None:
            merania.append((cp, 0, 0, 0, 0, adv, None))
            continue
        x0, y0_ls, x1, y1_ls = bbox
        w = max(0, x1 - x0)
        h = max(0, y1_ls - y0_ls)
        yoffset = baseline + y0_ls  # y0_ls je záporné nad základňou
        merania.append((cp, x0, yoffset, w, h, adv, znak))

    # Nájdeme najmenší mocninový štvorec, do ktorého sa všetky glyfy pohodlne zmestia
    vybrany_rozmer = 256
    rozlozenie: dict[int, MetrikaGlyfu] | None = None
    for rozmer in (256, 512, 1024, 2048):
        if rozmer > max_rozmer:
            break
        cur_x = padding
        cur_y = padding
        riadok_v = 0
        docasne: dict[int, MetrikaGlyfu] = {}
        zmestilo_sa = True
        for cp, xoff, yoff, w, h, adv, znak in merania:
            if w == 0 or h == 0 or znak is None:
                docasne[cp] = MetrikaGlyfu(cp, 0, 0, 0, 0, xoff, yoff, adv)
                continue
            if cur_x + w + padding > rozmer:
                cur_x = padding
                cur_y += riadok_v + padding
                riadok_v = 0
            if cur_y + h + padding > rozmer:
                zmestilo_sa = False
                break
            docasne[cp] = MetrikaGlyfu(cp, cur_x, cur_y, w, h, xoff, yoff, adv)
            cur_x += w + padding
            if h > riadok_v:
                riadok_v = h
        if zmestilo_sa:
            vybrany_rozmer = rozmer
            rozlozenie = docasne
            break

    if rozlozenie is None:
        raise ChybaPrekladaca(
            f"Nepodarilo sa zbaliť bitmapový atlas ({velkost} px, {len(vsetky_cp)} znakov) do {max_rozmer}x{max_rozmer}."
        )

    platno = Image.new("RGBA", (vybrany_rozmer, vybrany_rozmer), (0, 0, 0, 0))
    alfa_platno = Image.new("L", (vybrany_rozmer, vybrany_rozmer), 0)
    kreslic = ImageDraw.Draw(alfa_platno)
    for cp, xoff, _yoff, w, h, _adv, znak in merania:
        if w == 0 or h == 0 or znak is None:
            continue
        m = rozlozenie[cp]
        # anchor="ls": (m.x - xoff, m.y + baseline - m.yoffset) umiestni horný ľavý roh glyfu presne na (m.x, m.y)
        base_x = m.x - xoff
        base_y = m.y + baseline - m.yoffset
        kreslic.text((base_x, base_y), znak, fill=255, font=font, anchor="ls")

    biela = Image.new("RGBA", (vybrany_rozmer, vybrany_rozmer), (255, 255, 255, 255))
    platno.paste(biela, (0, 0), alfa_platno)
    return platno, rozlozenie, line_height, baseline


# ============================================================================
# Unity Texture2D (ClassID 28) – rozbor a bezpečný inline zápis RGBA32 / Alpha8
# ============================================================================


def rozober_texture2d(raw: bytes, assets_verzia: int) -> InfoTexture2D | None:
    """Rozoberie kľúčové rozmery, formát a hranice `image data` / `m_StreamData` v `Texture2D`."""
    if len(raw) < 72:
        return None
    try:
        meno, p_name = citaj_zarovnany_retazec(raw, 0)
    except Exception:
        return None

    # Nájdeme m_Width..m_MipCount po m_Name (bežne +0, +4 alebo +8 podľa verzie Unity)
    najdeny_hlav = None
    for off in range(p_name, min(len(raw) - 24, p_name + 16), 4):
        w, h, img_sz, mips_str, fmt, mip_cnt = struct.unpack_from("<iiIiii", raw, off)
        if (
            0 <= w <= 8192
            and 0 <= h <= 8192
            and 0 <= mips_str <= 16
            and 1 <= fmt <= 90
            and 1 <= mip_cnt <= 16
            and img_sz <= 128 * 1024 * 1024
        ):
            # Pri 0x0 prázdnej dynamickej textúre musí byť aj image_size == 0
            if (w == 0 and h == 0 and img_sz == 0) or (w > 0 and h > 0):
                najdeny_hlav = (off, w, h, img_sz, mips_str, fmt, mip_cnt)
                break
    if najdeny_hlav is None:
        return None

    off_w, w, h, comp_sz, mips_str, fmt, mip_cnt = najdeny_hlav

    # Nájdeme m_StreamData na samom konci Texture2D a pred ňou pole `image data` (<i len + bytes + pad4)
    u64_mode = assets_verzia >= 20
    kandidati_stream: list[tuple[int, int, int, bool]] = []
    # (off_img_len, img_len, off_stream, je_u64)
    start_path = max(off_w + 28, len(raw) - 320)
    for path_off in range(len(raw) - 4, start_path - 1, -4):
        (plen,) = struct.unpack_from("<i", raw, path_off)
        if plen < 0 or plen > 256:
            continue
        koniec_path = path_off + 4 + zarovnaj(plen, 4)
        if koniec_path != len(raw):
            continue
        if plen > 0:
            path_bytes = raw[path_off + 4 : path_off + 4 + plen]
            if not all(32 <= b < 127 for b in path_bytes):
                continue
        for je_u64 in ((True, False) if u64_mode else (False, True)):
            meta_vel = 12 if je_u64 else 8
            off_stream = path_off - meta_vel
            if off_stream < off_w + 28:
                continue
            if je_u64:
                s_off, s_sz = struct.unpack_from("<QI", raw, off_stream)
            else:
                s_off, s_sz = struct.unpack_from("<II", raw, off_stream)

            # Prípad B (overíme ako prvý!): inline dáta dĺžky `comp_sz` tesne pred `m_StreamData`
            # (posledné 4 bajty priehľadných pixelov môžu byť 0x00000000, takže ich nesmieme pomýliť s prázdnym poľom)
            if comp_sz > 0 and s_off == 0 and s_sz == 0 and plen == 0:
                pot_len_off = off_stream - 4 - zarovnaj(comp_sz, 4)
                if pot_len_off >= off_w + 28:
                    (dlen_c,) = struct.unpack_from("<i", raw, pot_len_off)
                    if dlen_c == comp_sz:
                        kandidati_stream.append((pot_len_off, dlen_c, off_stream, je_u64))
                        break

            # Prípad A: externý stream (.resS) alebo prázdna 0x0 textúra -> inline image_data_len == 0 hneď pred off_stream
            if off_stream - 4 >= off_w + 28:
                (dlen0,) = struct.unpack_from("<i", raw, off_stream - 4)
                if dlen0 == 0 and (plen > 0 or (s_off == 0 and s_sz == 0)):
                    kandidati_stream.append((off_stream - 4, 0, off_stream, je_u64))
                    break
        if kandidati_stream:
            break

    if not kandidati_stream:
        return None

    off_img_len, img_len, off_stream, je_u64 = kandidati_stream[0]
    return InfoTexture2D(
        meno=meno,
        offset_sirka=off_w,
        sirka=w,
        vyska=h,
        complete_image_size=comp_sz,
        mips_stripped=mips_str,
        texture_format=fmt,
        mip_count=mip_cnt,
        offset_image_data_len=off_img_len,
        image_data_len=img_len,
        offset_stream_data=off_stream,
        stream_offset_je_u64=je_u64,
    )


def prepis_texture2d_inline(
    raw: bytes,
    assets_verzia: int,
    pil_rgba,
    ciel_format: int = 4,  # 4 = RGBA32, 1 = Alpha8
) -> bytes:
    """
    Prepíše `Texture2D` na priamo vložený (inline) nekomprimovaný atlas `RGBA32` (4) alebo `Alpha8` (1)
    a vynuluje `m_StreamData`, takže nikdy nepoškodí externý `.resS` archív.
    """
    Image, _, _ = _importuj_pil()
    info = rozober_texture2d(raw, assets_verzia)
    if info is None:
        raise ChybaPrekladaca("Nepodarilo sa rozobrať štruktúru objektu Texture2D.")

    rgba = pil_rgba.convert("RGBA")
    # Unity Texture2D ukladá pixely od spodného riadku k hornému
    preklopene = rgba.transpose(Image.FLIP_TOP_BOTTOM)
    if ciel_format == 1:
        pixely = preklopene.getchannel("A").tobytes()
    elif ciel_format == 4:
        pixely = preklopene.tobytes("raw", "RGBA")
    else:
        raise ChybaPrekladaca(f"Nepodporovaný cieľový formát Texture2D: {ciel_format}")

    buf = bytearray(raw[: info.offset_image_data_len])
    struct.pack_into(
        "<iiIiii",
        buf,
        info.offset_sirka,
        rgba.width,
        rgba.height,
        len(pixely),
        0,
        ciel_format,
        1,
    )
    buf.extend(struct.pack("<i", len(pixely)))
    buf.extend(pixely)
    pad_len = zarovnaj(len(pixely), 4) - len(pixely)
    if pad_len:
        buf.extend(b"\x00" * pad_len)

    # Vynulujeme m_StreamData (offset=0, size=0, path="")
    if info.stream_offset_je_u64:
        buf.extend(struct.pack("<QIi", 0, 0, 0))
    else:
        buf.extend(struct.pack("<IIi", 0, 0, 0))
    return bytes(buf)


# ============================================================================
# Sub-engine 1: BMFont (AngelCode .fnt textový alebo XML + obrázok / TextAsset)
# ============================================================================


def _parsuj_kv_riadok(riadok: str) -> dict[str, str]:
    vysl: dict[str, str] = {}
    for m in re.finditer(r'([A-Za-z0-9_]+)=("([^"]*)"|([^\s]+))', riadok):
        kluc = m.group(1)
        hodnota = m.group(3) if m.group(3) is not None else m.group(4)
        vysl[kluc] = hodnota
    return vysl


def parsuj_bmfont_text(obsah: str) -> InfoBmFont | None:
    """Rozpozná a rozoberie BMFont v textovom alebo XML formáte; pre iné texty vráti `None`."""
    orez = obsah.lstrip("\ufeff \t\r\n")
    if orez.startswith("<"):
        try:
            koren = ET.fromstring(orez)
        except ET.ParseError:
            return None
        if koren.tag != "font":
            return None
        info_el = koren.find("info")
        common_el = koren.find("common")
        pages_el = koren.find("pages")
        chars_el = koren.find("chars")
        if info_el is None or common_el is None or pages_el is None or chars_el is None:
            return None
        subory = [p.attrib.get("file", "") for p in pages_el.findall("page") if p.attrib.get("file")]
        idcka = [int(c.attrib["id"]) for c in chars_el.findall("char") if "id" in c.attrib]
        if not idcka:
            return None
        return InfoBmFont(
            format_suboru="xml",
            face=info_el.attrib.get("face", "Font"),
            velkost_px=abs(int(float(info_el.attrib.get("size", "32")))),
            line_height=int(float(common_el.attrib.get("lineHeight", "32"))),
            base=int(float(common_el.attrib.get("base", "26"))),
            scale_w=int(float(common_el.attrib.get("scaleW", "256"))),
            scale_h=int(float(common_el.attrib.get("scaleH", "256"))),
            subory_stran=subory,
            znakove_id=idcka,
            surovy_xml_koren=obsah,
        )

    riadky = obsah.splitlines()
    hlav_info: dict[str, str] = {}
    hlav_common: dict[str, str] = {}
    strany: list[str] = []
    idcka: list[int] = []
    for r in riadky[:4000]:
        s = r.strip()
        if not s:
            continue
        if s.startswith("info "):
            hlav_info = _parsuj_kv_riadok(s[5:])
        elif s.startswith("common "):
            hlav_common = _parsuj_kv_riadok(s[7:])
        elif s.startswith("page "):
            kv = _parsuj_kv_riadok(s[5:])
            if "file" in kv:
                strany.append(kv["file"])
        elif s.startswith("char "):
            kv = _parsuj_kv_riadok(s[5:])
            if "id" in kv:
                try:
                    idcka.append(int(kv["id"]))
                except ValueError:
                    pass

    if not hlav_info or not hlav_common or not idcka:
        return None
    return InfoBmFont(
        format_suboru="text",
        face=hlav_info.get("face", "Font"),
        velkost_px=abs(int(float(hlav_info.get("size", "32")))),
        line_height=int(float(hlav_common.get("lineHeight", "32"))),
        base=int(float(hlav_common.get("base", "26"))),
        scale_w=int(float(hlav_common.get("scaleW", "256"))),
        scale_h=int(float(hlav_common.get("scaleH", "256"))),
        subory_stran=strany,
        znakove_id=idcka,
    )


def vygeneruj_bmfont_text(
    info: InfoBmFont,
    atlas_w: int,
    atlas_h: int,
    line_h: int,
    base: int,
    metriky: dict[int, MetrikaGlyfu],
) -> str:
    """Vygeneruje aktualizovaný `.fnt` popis (textový alebo XML) pre nový SK+CZ atlas."""
    strana_subor = info.subory_stran[0] if info.subory_stran else f"{info.face}.png"
    zoradene_cp = sorted(metriky.keys())

    if info.format_suboru == "xml":
        koren = ET.Element("font")
        ET.SubElement(
            koren,
            "info",
            {
                "face": "Roboto",
                "size": str(info.velkost_px),
                "bold": "0",
                "italic": "0",
                "charset": "",
                "unicode": "1",
                "stretchH": "100",
                "smooth": "1",
                "aa": "1",
                "padding": "2,2,2,2",
                "spacing": "2,2",
                "outline": "0",
            },
        )
        ET.SubElement(
            koren,
            "common",
            {
                "lineHeight": str(line_h),
                "base": str(base),
                "scaleW": str(atlas_w),
                "scaleH": str(atlas_h),
                "pages": "1",
                "packed": "0",
            },
        )
        pages = ET.SubElement(koren, "pages")
        ET.SubElement(pages, "page", {"id": "0", "file": strana_subor})
        chars = ET.SubElement(koren, "chars", {"count": str(len(zoradene_cp))})
        for cp in zoradene_cp:
            m = metriky[cp]
            ET.SubElement(
                chars,
                "char",
                {
                    "id": str(m.codepoint),
                    "x": str(m.x),
                    "y": str(m.y),
                    "width": str(m.width),
                    "height": str(m.height),
                    "xoffset": str(m.xoffset),
                    "yoffset": str(m.yoffset),
                    "xadvance": str(m.xadvance),
                    "page": "0",
                    "chnl": "15",
                },
            )
        ET.indent(koren, space="  ")
        return '<?xml version="1.0"?>\n' + ET.tostring(koren, encoding="unicode") + "\n"

    riadky = [
        f'info face="Roboto" size={info.velkost_px} bold=0 italic=0 charset="" unicode=1 stretchH=100 smooth=1 aa=1 padding=2,2,2,2 spacing=2,2 outline=0',
        f"common lineHeight={line_h} base={base} scaleW={atlas_w} scaleH={atlas_h} pages=1 packed=0",
        f'page id=0 file="{strana_subor}"',
        f"chars count={len(zoradene_cp)}",
    ]
    for cp in zoradene_cp:
        m = metriky[cp]
        riadky.append(
            f"char id={m.codepoint:<5} x={m.x:<5} y={m.y:<5} width={m.width:<4} height={m.height:<4} "
            f"xoffset={m.xoffset:<4} yoffset={m.yoffset:<4} xadvance={m.xadvance:<4} page=0 chnl=15"
        )
    return "\n".join(riadky) + "\n"


def _rozober_text_asset(raw: bytes) -> tuple[str, str, int] | None:
    """Vráti (meno, text, offset_m_Script) pre Unity `TextAsset` (`ClassID 49`)."""
    try:
        meno, p = citaj_zarovnany_retazec(raw, 0)
        text, _ = citaj_zarovnany_retazec(raw, p)
        return meno, text, p
    except Exception:
        return None


def _prepis_text_asset(raw: bytes, novy_text: str) -> bytes:
    meno, off_script = citaj_zarovnany_retazec(raw, 0)
    _, koniec_script = citaj_zarovnany_retazec(raw, off_script)
    b_meno = meno.encode("utf-8")
    pad_m = (4 - (len(b_meno) % 4)) % 4
    b_text = novy_text.encode("utf-8")
    pad_t = (4 - (len(b_text) % 4)) % 4
    return (
        struct.pack("<i", len(b_meno))
        + b_meno
        + (b"\x00" * pad_m)
        + struct.pack("<i", len(b_text))
        + b_text
        + (b"\x00" * pad_t)
        + raw[koniec_script:]
    )


# ============================================================================
# Sub-engine 2: Unity Legacy Bitmap Font (ClassID 128 bez TTF, s m_CharacterRects)
# ============================================================================


_CHAR_INFO_STRUCT = struct.Struct("<i4f4ffi")


def rozober_unity_bitmap_font(raw: bytes) -> InfoUnityBitmapFont | None:
    """
    Rozoberie klasický Unity bitmapový `Font` (`ClassID 128` bez TTF `m_FontData`,
    s `m_CharacterRects` a odkazom `m_Texture` na `Texture2D`).
    """
    if len(raw) < 96:
        return None
    try:
        meno, fp = citaj_zarovnany_retazec(raw, 0)
    except Exception:
        return None
    if not meno or fp + 72 > len(raw):
        return None

    # Rýchlo skontrolujeme, či objekt náhodou neobsahuje vektorový TTF/OTF blok
    if b"OTTO" in raw[fp : fp + 256] or b"\x00\x01\x00\x00" in raw[fp : fp + 256]:
        # Stále môže ísť o falošnú zhodu, ale overíme m_CharacterRects ďalej presne štrukturálne
        pass

    for off_mat_shift in (0, -8):
        # Štandardná Unity 5..6 veľkosť PPtr je 12 B (off_mat_shift=0):
        # m_LineSpacing(4), m_DefaultMaterial(12), m_FontSize(4), m_Texture(12), 5x i32/f32 (20) => rects na fp + 52
        off_tex = fp + 20 + (0 if off_mat_shift == 0 else -4)
        off_rects = fp + 52 + off_mat_shift
        if off_rects + 4 > len(raw):
            continue
        (pocet_rects,) = struct.unpack_from("<i", raw, off_rects)
        if not (1 <= pocet_rects <= 20000):
            continue
        koniec_rects = off_rects + 4 + pocet_rects * _CHAR_INFO_STRUCT.size
        if koniec_rects + 12 > len(raw):
            continue

        # Krížovo overíme záznamy CharacterInfo (44 B: i32 index, 4f uv, 4f vert, f advance, i32 flipped)
        vzorka = min(pocet_rects, 32)
        platnych_uv = 0
        ascii_znakov = 0
        codepointy: list[int] = []
        vysky: list[float] = []
        chyba_formatu = False
        for i in range(pocet_rects):
            pos = off_rects + 4 + i * _CHAR_INFO_STRUCT.size
            idx, ux, uy, uw, uh, vx, vy, vw, vh, adv, flipped = _CHAR_INFO_STRUCT.unpack_from(raw, pos)
            if i < vzorka:
                if flipped not in (0, 1) or not (-0.05 <= ux <= 1.05 and -0.05 <= uy <= 1.05):
                    chyba_formatu = True
                    break
                platnych_uv += 1
                if 32 <= idx <= 126:
                    ascii_znakov += 1
            if 0 <= idx <= 0x10FFFF:
                codepointy.append(idx)
            if abs(vh) > 1.0:
                vysky.append(abs(vh))
        if chyba_formatu or platnych_uv < vzorka or ascii_znakov < max(1, vzorka // 4):
            continue

        # Overíme, že m_FontData za kerningom je prázdne (== 0), t. j. nejde o hybrid s TTF
        (kerning_cnt,) = struct.unpack_from("<i", raw, koniec_rects)
        if not (0 <= kerning_cnt <= 50000):
            continue
        off_font_data = koniec_rects + 4 + kerning_cnt * 12 + 4
        if off_font_data + 4 <= len(raw):
            (fd_len,) = struct.unpack_from("<i", raw, off_font_data)
            if fd_len > 256 and off_font_data + 4 + fd_len <= len(raw):
                if _over_a_najdi_sfnt_tabulky(raw[off_font_data + 4 : off_font_data + 4 + fd_len]) is not None:
                    return None

        line_sp = struct.unpack_from("<f", raw, fp)[0]
        font_sz = struct.unpack_from("<f", raw, fp + 16)[0]
        tex_fid, tex_pid = struct.unpack_from("<iq", raw, off_tex) if off_mat_shift == 0 else struct.unpack_from("<ii", raw, off_tex)
        if tex_pid == 0:
            continue

        odhad_vysky = int(round(font_sz)) if 8.0 <= font_sz <= 128.0 else 0
        if odhad_vysky <= 0 and vysky:
            odhad_vysky = max(14, int(round(max(vysky))))
        if odhad_vysky <= 0:
            odhad_vysky = max(16, int(round(line_sp * 0.85)) if 10.0 <= line_sp <= 150.0 else 24)

        return InfoUnityBitmapFont(
            meno=meno,
            line_spacing=float(line_sp),
            font_size=float(font_sz),
            tex_file_id=int(tex_fid),
            tex_path_id=int(tex_pid),
            offset_rects=off_rects,
            koniec_rects=koniec_rects,
            codepointy=codepointy,
            priemerna_vyska_px=odhad_vysky,
        )
    return None


def prepis_unity_bitmap_font(
    raw: bytes,
    info: InfoUnityBitmapFont,
    atlas_w: int,
    atlas_h: int,
    line_h: int,
    base: int,
    metriky: dict[int, MetrikaGlyfu],
) -> bytes:
    """Prepíše `m_CharacterRects` a `m_LineSpacing` v objekte Unity bitmapového fontu (`ClassID 128`)."""
    zoradene_cp = sorted(metriky.keys())
    nove_rects = bytearray(struct.pack("<i", len(zoradene_cp)))
    for cp in zoradene_cp:
        m = metriky[cp]
        # Unity UV súradnice majú (0,0) vľavo dole (atlas bol preklopený pri zápise do Texture2D)
        uv_x = m.x / atlas_w
        uv_y = 1.0 - ((m.y + m.height) / atlas_h)
        uv_w = m.width / atlas_w
        uv_h = m.height / atlas_h
        vx = float(m.xoffset)
        vy = float(base - m.yoffset)
        vw = float(m.width)
        vh = float(-m.height)
        nove_rects.extend(
            struct.pack(
                "<i4f4ffi",
                m.codepoint,
                uv_x,
                uv_y,
                uv_w,
                uv_h,
                vx,
                vy,
                vw,
                vh,
                float(m.xadvance),
                0,
            )
        )

    vysl = bytearray()
    vysl.extend(raw[: info.offset_rects])
    vysl.extend(nove_rects)
    vysl.extend(raw[info.koniec_rects :])
    _, fp = citaj_zarovnany_retazec(vysl, 0)
    struct.pack_into("<f", vysl, fp, float(line_h))
    return bytes(vysl)


# ============================================================================
# Analýza, náhrada a obnova všetkých bitmapových / BMFont fontov v hre
# ============================================================================


def _paruj_texturu_pre_bmfont(
    subor_assets: Path,
    hl: HlavickaAssets,
    meno_assetu: str,
    info_bm: InfoBmFont,
) -> tuple[int, InfoTexture2D] | None:
    stemy = [meno_assetu.lower()]
    for str_sub in info_bm.subory_stran:
        stemy.append(Path(str_sub).stem.lower())

    kandidati: list[tuple[int, int, InfoTexture2D]] = []
    for o in hl.objekty:
        if o.class_id != 28:
            continue
        raw_t = precitaj_objekt_assets(subor_assets, hl, o)
        info_t = rozober_texture2d(raw_t, hl.verzia)
        if info_t is None:
            continue
        t_low = info_t.meno.lower()
        if t_low in stemy:
            kandidati.append((0, o.path_id, info_t))
        elif info_t.sirka == info_bm.scale_w and info_t.vyska == info_bm.scale_h and any(s in t_low or t_low in s for s in stemy if len(s) >= 3):
            kandidati.append((1, o.path_id, info_t))
    if not kandidati:
        return None
    kandidati.sort(key=lambda pol: (pol[0], pol[1]))
    return kandidati[0][1], kandidati[0][2]


def _najdi_vsetky_bitmapove_fonty(
    koren_dat_hry: Path,
    filter_suboru: str | None = None,
):
    """Vráti interný zoznam nájdených bitmapových fontov s metadátami pre analýzu aj zámenu."""
    koren = koren_dat_hry.resolve()
    ignorovat = {ZALOHA_PRIECINOK.lower(), "src_sk", "fonty_export", "fonty_nahrada", "fonty_bitmap_export"}
    najdene: list[dict[str, object]] = []

    # 1. Samostatné .fnt súbory na disku (napr. StreamingAssets)
    for fnt in sorted(koren.rglob("*.fnt")):
        rel = fnt.relative_to(koren)
        if any(p.lower() in ignorovat for p in rel.parts[:-1]):
            continue
        if filter_suboru and filter_suboru.lower() not in rel.as_posix().lower():
            continue
        try:
            text = fnt.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            text = fnt.read_text(encoding="latin-1", errors="replace")
        info_bm = parsuj_bmfont_text(text)
        if info_bm is None:
            continue
        obrazok = None
        for ps in info_bm.subory_stran:
            kand = fnt.parent / Path(ps).name
            if kand.is_file():
                obrazok = kand
                break
        if obrazok is None:
            continue
        cps = set(info_bm.znakove_id)
        podp, chyb = _vyhodnot_sk_cz(cps)
        najdene.append(
            {
                "zaznam": ZaznamBitmapFontu(
                    typ="bmfont_subor",
                    meno_fontu=info_bm.face or fnt.stem,
                    relativna_cesta=rel.as_posix(),
                    subor_textury=obrazok.relative_to(koren).as_posix(),
                    path_id_fontu=0,
                    path_id_textury=0,
                    velkost_px=max(14, info_bm.velkost_px),
                    rozmer_atlasu=(info_bm.scale_w, info_bm.scale_h),
                    celkovy_pocet_znakov=len(cps),
                    podporovane_sk_cz_pocet=len(podp),
                    chybajuce_sk_cz=chyb,
                    poznamka=f"BMFont ({info_bm.format_suboru})",
                ),
                "info_bm": info_bm,
                "fnt_cesta": fnt,
                "obr_cesta": obrazok,
                "cps": cps,
            }
        )

    # 2. Unity .assets súbory: BMFont TextAsset + Texture2D a Legacy Bitmap Font ClassID 128
    for subor in _najdi_assets_subory(koren, filter_suboru=filter_suboru):
        try:
            hl = analyzuj_hlavicku_assets(subor)
        except ChybaPrekladaca:
            continue
        rel = subor.relative_to(koren).as_posix()

        # a) Legacy Unity Bitmap Font (ClassID 128 bez TTF)
        for obj in hl.objekty:
            if obj.class_id != 128:
                continue
            raw_f = precitaj_objekt_assets(subor, hl, obj)
            info_ub = rozober_unity_bitmap_font(raw_f)
            if info_ub is None or info_ub.tex_file_id != 0:
                continue
            obj_tex = hl.najdi_podla_pid(info_ub.tex_path_id)
            if obj_tex is None or obj_tex.class_id != 28:
                continue
            raw_t = precitaj_objekt_assets(subor, hl, obj_tex)
            info_t = rozober_texture2d(raw_t, hl.verzia)
            if info_t is None:
                continue
            cps = set(info_ub.codepointy)
            podp, chyb = _vyhodnot_sk_cz(cps)
            najdene.append(
                {
                    "zaznam": ZaznamBitmapFontu(
                        typ="unity_bitmap",
                        meno_fontu=info_ub.meno,
                        relativna_cesta=rel,
                        subor_textury=f"{subor.name} (Tex PID={obj_tex.path_id})",
                        path_id_fontu=obj.path_id,
                        path_id_textury=obj_tex.path_id,
                        velkost_px=info_ub.priemerna_vyska_px,
                        rozmer_atlasu=(info_t.sirka, info_t.vyska),
                        celkovy_pocet_znakov=len(cps),
                        podporovane_sk_cz_pocet=len(podp),
                        chybajuce_sk_cz=chyb,
                        poznamka="Unity Legacy Bitmap Font",
                    ),
                    "assets_cesta": subor,
                    "assets_verzia": hl.verzia,
                    "info_ub": info_ub,
                    "info_tex": info_t,
                    "cps": cps,
                }
            )

        # b) BMFont v TextAsset (ClassID 49) + Texture2D
        for obj in hl.objekty:
            if obj.class_id != 49 or obj.byte_size < 100 or obj.byte_size > 2 * 1024 * 1024:
                continue
            raw_ta = precitaj_objekt_assets(subor, hl, obj)
            ta = _rozober_text_asset(raw_ta)
            if ta is None:
                continue
            meno_ta, text_ta, _ = ta
            info_bm = parsuj_bmfont_text(text_ta)
            if info_bm is None:
                continue
            par_tex = _paruj_texturu_pre_bmfont(subor, hl, meno_ta, info_bm)
            if par_tex is None:
                continue
            tex_pid, info_t = par_tex
            cps = set(info_bm.znakove_id)
            podp, chyb = _vyhodnot_sk_cz(cps)
            najdene.append(
                {
                    "zaznam": ZaznamBitmapFontu(
                        typ="bmfont_asset",
                        meno_fontu=meno_ta or info_bm.face,
                        relativna_cesta=rel,
                        subor_textury=f"{subor.name} (Tex PID={tex_pid})",
                        path_id_fontu=obj.path_id,
                        path_id_textury=tex_pid,
                        velkost_px=max(14, info_bm.velkost_px),
                        rozmer_atlasu=(info_t.sirka, info_t.vyska),
                        celkovy_pocet_znakov=len(cps),
                        podporovane_sk_cz_pocet=len(podp),
                        chybajuce_sk_cz=chyb,
                        poznamka=f"Unity TextAsset BMFont ({info_bm.format_suboru})",
                    ),
                    "assets_cesta": subor,
                    "assets_verzia": hl.verzia,
                    "info_bm": info_bm,
                    "info_tex": info_t,
                    "cps": cps,
                }
            )

    return najdene


def analyzuj_bitmapove_fonty(
    koren_dat_hry: Path,
    filter_suboru: str | None = None,
) -> list[ZaznamBitmapFontu]:
    """Vyhľadá všetky BMFont aj Unity Legacy bitmapové fonty v hre a vyhodnotí ich SK+CZ pokrytie."""
    return [pol["zaznam"] for pol in _najdi_vsetky_bitmapove_fonty(koren_dat_hry, filter_suboru=filter_suboru)]


def naformatuj_prehlad_bitmapovych_fontov(fonty: list[ZaznamBitmapFontu]) -> str:
    if not fonty:
        return "V hre sa nenašli žiadne BMFont (.fnt) ani Unity Legacy bitmapové fonty (ClassID 128 bez TTF)."
    riadky = ["=== Prehľad bitmapových a atlasových fontov v hre (SK + CZ kontrola) ==="]
    for f in fonty:
        stav = (
            f"100 % SK+CZ ({f.podporovane_sk_cz_pocet}/{len(SK_CZ_ZNAKY_SPOLU)})"
            if not f.chybajuce_sk_cz
            else f"CHÝBA {len(f.chybajuce_sk_cz)}/{len(SK_CZ_ZNAKY_SPOLU)}: {f.chybajuce_sk_cz}"
        )
        riadky.append(
            f"  [{f.typ:<12}] {f.meno_fontu:<26} | {f.relativna_cesta} | "
            f"{f.rozmer_atlasu[0]}x{f.rozmer_atlasu[1]} px, {f.velkost_px}px | "
            f"{f.celkovy_pocet_znakov} zn. | {stav}"
        )
    return "\n".join(riadky)


def nahrad_bitmapove_fonty(
    pracovny_priecinok: Path,
    koren_dat_hry: Path,
    priecinok_kniznice: Path,
    nahradit_vsetky: bool = False,
    len_analyza: bool = False,
    filter_suboru: str | None = None,
) -> list[VysledokBitmapNahrady]:
    """
    Nahradí nekompletné bitmapové / BMFont fonty novým SK+CZ atlasom vyrenderovaným z `Roboto` / `Roboto Mono`.
    Originály bezpečne zálohuje do `Backup/` a zapíše manifest `bitmap_fonty_manifest.json`.
    """
    pracovny = pracovny_priecinok.resolve()
    koren = koren_dat_hry.resolve()
    kniznica_dir = priecinok_kniznice.resolve()
    najdene = _najdi_vsetky_bitmapove_fonty(koren, filter_suboru=filter_suboru)
    if not najdene:
        return []

    vysledky: list[VysledokBitmapNahrady] = []
    manifest_polozky: list[dict[str, object]] = []
    # Akumulujeme úpravy do jednotlivých .assets súborov, aby sa veľký súbor prepísal iba raz
    zmeny_assets: dict[Path, dict[int, bytes]] = {}
    rel_mapa_assets: dict[Path, str] = {}

    for pol in najdene:
        z: ZaznamBitmapFontu = pol["zaznam"]
        if not nahradit_vsetky and not z.chybajuce_sk_cz:
            vysledky.append(
                VysledokBitmapNahrady(
                    typ=z.typ,
                    meno_fontu=z.meno_fontu,
                    relativna_cesta=z.relativna_cesta,
                    nahrada_ttf="-",
                    novy_rozmer_atlasu=z.rozmer_atlasu,
                    pocet_znakov_pred=z.celkovy_pocet_znakov,
                    pocet_znakov_po=z.celkovy_pocet_znakov,
                    chybajuce_sk_cz_pred=z.chybajuce_sk_cz,
                    preskocit=True,
                    dovod="už má 40/40 SK+CZ",
                )
            )
            continue

        cesta_ttf = _vyber_roboto_ttf(z.meno_fontu, kniznica_dir)
        platno, metriky, line_h, base = vygeneruj_bitmapovy_atlas(
            cesta_ttf=cesta_ttf,
            velkost_px=z.velkost_px,
            codepointy=pol["cps"],
        )
        vysl = VysledokBitmapNahrady(
            typ=z.typ,
            meno_fontu=z.meno_fontu,
            relativna_cesta=z.relativna_cesta,
            nahrada_ttf=cesta_ttf.name,
            novy_rozmer_atlasu=(platno.width, platno.height),
            pocet_znakov_pred=z.celkovy_pocet_znakov,
            pocet_znakov_po=len(metriky),
            chybajuce_sk_cz_pred=z.chybajuce_sk_cz,
            preskocit=False,
            dovod=f"nový SK+CZ atlas {platno.width}x{platno.height} z '{cesta_ttf.name}'",
        )
        vysledky.append(vysl)
        if len_analyza:
            continue

        if z.typ == "bmfont_subor":
            fnt_cesta: Path = pol["fnt_cesta"]
            obr_cesta: Path = pol["obr_cesta"]
            info_bm: InfoBmFont = pol["info_bm"]
            for orig_sub in (fnt_cesta, obr_cesta):
                rel_s = orig_sub.relative_to(koren).as_posix()
                zal_s = (pracovny / ZALOHA_PRIECINOK / rel_s).resolve()
                zal_s.parent.mkdir(parents=True, exist_ok=True)
                if not zal_s.is_file():
                    shutil.copy2(orig_sub, zal_s)
            novy_fnt = vygeneruj_bmfont_text(info_bm, platno.width, platno.height, line_h, base, metriky)
            fnt_cesta.write_text(novy_fnt, encoding="utf-8")
            platno.save(obr_cesta, format="PNG")
            manifest_polozky.append(
                {
                    "typ": z.typ,
                    "meno_fontu": z.meno_fontu,
                    "subory": [
                        fnt_cesta.relative_to(koren).as_posix(),
                        obr_cesta.relative_to(koren).as_posix(),
                    ],
                }
            )
            continue

        subor_assets: Path = pol["assets_cesta"]
        ver_assets: int = pol["assets_verzia"]
        hl = analyzuj_hlavicku_assets(subor_assets)
        rel_a = subor_assets.relative_to(koren).as_posix()
        rel_mapa_assets[subor_assets] = rel_a
        slovnik = zmeny_assets.setdefault(subor_assets, {})

        obj_tex = hl.najdi_podla_pid(z.path_id_textury)
        obj_font = hl.najdi_podla_pid(z.path_id_fontu)
        if obj_tex is None or obj_font is None:
            raise ChybaPrekladaca(f"Nepodarilo sa znova nájsť objekty fontu '{z.meno_fontu}' v '{subor_assets.name}'.")

        raw_t = precitaj_objekt_assets(subor_assets, hl, obj_tex)
        info_t: InfoTexture2D = pol["info_tex"]
        # Zachováme Alpha8 pre 1-kanálové textúry fontov (TextureFormat == 1), inak RGBA32 (4)
        ciel_fmt = 1 if info_t.texture_format == 1 else 4
        slovnik[z.path_id_textury] = prepis_texture2d_inline(raw_t, ver_assets, platno, ciel_format=ciel_fmt)

        raw_f = precitaj_objekt_assets(subor_assets, hl, obj_font)
        if z.typ == "unity_bitmap":
            info_ub: InfoUnityBitmapFont = pol["info_ub"]
            slovnik[z.path_id_fontu] = prepis_unity_bitmap_font(
                raw_f, info_ub, platno.width, platno.height, line_h, base, metriky
            )
        else:
            info_bm = pol["info_bm"]
            novy_fnt_txt = vygeneruj_bmfont_text(info_bm, platno.width, platno.height, line_h, base, metriky)
            slovnik[z.path_id_fontu] = _prepis_text_asset(raw_f, novy_fnt_txt)

        manifest_polozky.append(
            {
                "typ": z.typ,
                "meno_fontu": z.meno_fontu,
                "relativna_cesta": rel_a,
                "path_ids": [z.path_id_fontu, z.path_id_textury],
            }
        )

    if len_analyza or not manifest_polozky:
        return vysledky

    for subor_assets, nahrady in zmeny_assets.items():
        rel_a = rel_mapa_assets[subor_assets]
        zal_a = (pracovny / ZALOHA_PRIECINOK / rel_a).resolve()
        zal_a.parent.mkdir(parents=True, exist_ok=True)
        if not zal_a.is_file():
            shutil.copy2(subor_assets, zal_a)
        prepis_assets_prudovo(subor_assets, subor_assets, nahrady)

    manifest_cesta = pracovny / BITMAP_MANIFEST_SUBOR
    manifest_cesta.write_text(
        json.dumps({"koren_dat_hry": str(koren), "polozky": manifest_polozky}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return vysledky


def obnov_bitmapove_fonty(pracovny_priecinok: Path) -> list[str]:
    """Obnoví pôvodné bitmapové / BMFont fonty a textúry zo zálohy `Backup/` bez straty preložených textov."""
    pracovny = pracovny_priecinok.resolve()
    manifest_cesta = pracovny / BITMAP_MANIFEST_SUBOR
    if not manifest_cesta.is_file():
        raise ChybaPrekladaca(f"Chýba '{BITMAP_MANIFEST_SUBOR}' – nie je čo obnovovať.")

    manifest = json.loads(manifest_cesta.read_text(encoding="utf-8"))
    koren = Path(manifest["koren_dat_hry"]).resolve()
    polozky = list(manifest.get("polozky", []))
    obnovene: list[str] = []

    podla_assets: dict[str, list[int]] = {}
    for pol in polozky:
        if pol.get("typ") == "bmfont_subor":
            for rel_s in pol.get("subory", []):
                zal = (pracovny / ZALOHA_PRIECINOK / rel_s).resolve()
                ciel = (koren / rel_s).resolve()
                if not zal.is_file():
                    raise ChybaPrekladaca(f"Chýba záložný súbor: {zal}")
                ciel.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(zal, ciel)
                obnovene.append(str(rel_s))
        else:
            rel_a = str(pol["relativna_cesta"])
            podla_assets.setdefault(rel_a, []).extend(int(pid) for pid in pol.get("path_ids", []))

    for rel_a, pidy in podla_assets.items():
        zal = (pracovny / ZALOHA_PRIECINOK / rel_a).resolve()
        ciel = (koren / rel_a).resolve()
        if not zal.is_file():
            raise ChybaPrekladaca(f"Chýba záložný súbor: {zal}")
        if not ciel.is_file():
            raise ChybaPrekladaca(f"Chýba cieľový súbor: {ciel}")
        hl_z = analyzuj_hlavicku_assets(zal)
        nahrady: dict[int, bytes] = {}
        for pid in sorted(set(pidy)):
            obj_z = hl_z.najdi_podla_pid(pid)
            if obj_z is None:
                raise ChybaPrekladaca(f"Objekt PID={pid} sa nenašiel v zálohe '{zal.name}'.")
            nahrady[pid] = precitaj_objekt_assets(zal, hl_z, obj_z)
        prepis_assets_prudovo(ciel, ciel, nahrady)
        obnovene.append(f"{rel_a} (PID: {', '.join(str(p) for p in sorted(nahrady))})")

    manifest_cesta.unlink()
    return obnovene
