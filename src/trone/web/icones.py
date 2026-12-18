"""Générateur d'icônes PNG (192×192 et 512×512) en bibliothèque standard (zlib + struct)."""

from __future__ import annotations

import struct
import zlib
from functools import lru_cache
from pathlib import Path

_SIGNATURE_PNG = b"\x89PNG\r\n\x1a\n"

# Palette sobre cohérente avec l'interface du Trône
_FOND = (0x2C, 0x5A, 0x85)       # bleu ardoise Forge
_CADRE = (0x1E, 0x3F, 0x5E)      # bordure profonde
_MOTIF = (0xF6, 0xF5, 0xF2)      # pierre claire
_ACCENT = (0xD9, 0x9B, 0x43)     # cuivre / forge


def _chunk(type_bloc: bytes, donnees: bytes) -> bytes:
    crc = zlib.crc32(type_bloc + donnees) & 0xFFFFFFFF
    return struct.pack(">I", len(donnees)) + type_bloc + donnees + struct.pack(">I", crc)


@lru_cache(maxsize=4)
def generer_icone_png(taille: int) -> bytes:
    """Génère une icône PNG carrée `taille × taille` (RGB 8 bits) sans dépendance externe."""
    if taille < 16 or taille > 2048:
        raise ValueError(f"Taille d'icône hors bornes : {taille}")

    bord = max(4, taille // 16)
    marge_x = taille // 5
    barre_haut_y0 = taille // 4
    barre_haut_y1 = barre_haut_y0 + max(8, taille // 7)
    accent_y0 = barre_haut_y1 + max(4, taille // 32)
    accent_y1 = accent_y0 + max(4, taille // 24)
    pied_demi = max(6, taille // 11)
    centre_x = taille // 2
    pied_x0 = centre_x - pied_demi
    pied_x1 = centre_x + pied_demi
    pied_y1 = taille - taille // 5

    px_fond = bytes(_FOND)
    px_cadre = bytes(_CADRE)
    px_motif = bytes(_MOTIF)
    px_accent = bytes(_ACCENT)

    ligne_cadre = b"\x00" + px_cadre * taille
    ligne_interieure_vide = b"\x00" + px_cadre * bord + px_fond * (taille - 2 * bord) + px_cadre * bord
    ligne_barre_t = (
        b"\x00"
        + px_cadre * bord
        + px_fond * (marge_x - bord)
        + px_motif * (taille - 2 * marge_x)
        + px_fond * (marge_x - bord)
        + px_cadre * bord
    )
    ligne_accent = (
        b"\x00"
        + px_cadre * bord
        + px_fond * (marge_x - bord)
        + px_accent * (taille - 2 * marge_x)
        + px_fond * (marge_x - bord)
        + px_cadre * bord
    )
    ligne_pied = (
        b"\x00"
        + px_cadre * bord
        + px_fond * (pied_x0 - bord)
        + px_motif * (pied_x1 - pied_x0)
        + px_fond * (taille - bord - pied_x1)
        + px_cadre * bord
    )

    lignes: list[bytes] = []
    for y in range(taille):
        if y < bord or y >= taille - bord:
            lignes.append(ligne_cadre)
        elif barre_haut_y0 <= y < barre_haut_y1:
            lignes.append(ligne_barre_t)
        elif accent_y0 <= y < accent_y1:
            lignes.append(ligne_accent)
        elif accent_y1 <= y < pied_y1:
            lignes.append(ligne_pied)
        else:
            lignes.append(ligne_interieure_vide)

    brut = b"".join(lignes)
    ihdr = struct.pack(">IIBBBBB", taille, taille, 8, 2, 0, 0, 0)
    idat = zlib.compress(brut, level=9)
    return _SIGNATURE_PNG + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def ecrire_icones_statiques(dossier_static: Path) -> None:
    """Écrit icon-192.png et icon-512.png dans le dossier static si absentes ou obsolètes."""
    dossier_static.mkdir(parents=True, exist_ok=True)
    for taille in (192, 512):
        cible = dossier_static / f"icon-{taille}.png"
        contenu = generer_icone_png(taille)
        if not cible.is_file() or cible.read_bytes() != contenu:
            cible.write_bytes(contenu)
