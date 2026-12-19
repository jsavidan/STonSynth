#!/usr/bin/env python3
"""Construit MIDISYN.ST, image disquette 720 Ko bootable pour Hatari / ST reel.

Contenu de l'image :
  MIDISYN.TOS    a la racine   -> lancement manuel depuis le desktop
  AUTO/MIDISYN.PRG             -> auto-demarrage au boot (EmuTOS ne cherche
                                  que *.PRG dans AUTO ; le TOS reel accepte
                                  .PRG/.TOS/.TTP — .PRG marche partout)
  LISEZMOI.TXT                 -> aide-memoire des CC

Methode (convention du repo, cf. Samples/go_flop) :
  - image 720 Ko vierge + mformat -t 80 -h 2 -n 9 (FAT12, 9 secteurs/piste)
  - mcopy des fichiers en noms 8.3 majuscules
  - suppression des entrees VFAT (noms longs) que ce build de mtools cree
    malgre MTOOLS_NO_VFAT=1 : un TOS reel/Hatari les ignore, mais on les
    retire pour rester fidele a la convention du repo.

Usage : python3 tools/make_midisyn_disk.py [sortie.st]
Defaut : MIDISYN.ST a la racine du repo. Requires : mtools (mformat/mcopy/mmd).
"""
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIDISYN = ROOT / 'MIDISYN.TOS'

LISEZMOI = (
    'MIDISYN - MIDI vers YM2149 (3 voix)\r\n'
    'Notes 48..84. Tous canaux MIDI acceptes.\r\n'
    '\r\n'
    'CC102 : unison on/off (<64=off, >=64=on)\r\n'
    'CC103 : detune 0..127 -> 0..50 cents (voix dupliquee)\r\n'
    'CC7/71/74/75/76 : filtre AT2150A (ignore sur YM2149 seul)\r\n'
    '\r\n'
    'Auto-demarrage via le dossier AUTO. Reset pour quitter.\r\n'
).encode('ascii')


def run(cmd, **kw):
    subprocess.run(cmd, check=True, **kw)


def strip_vfat_entries(image: Path):
    """Retire les entrees de repertoire attr=0x0F (VFAT long names) et
    compacte chaque repertoire concerne (racine + sous-repertoires)."""
    data = bytearray(image.read_bytes())
    bs = data[0:512]
    bps = int.from_bytes(bs[11:13], 'little')       # bytes/sector
    spc = bs[13]                                     # sectors/cluster
    res = int.from_bytes(bs[14:16], 'little')        # reserved sectors
    nfat = bs[16]
    rootents = int.from_bytes(bs[17:19], 'little')
    spf = int.from_bytes(bs[22:24], 'little')        # sectors/FAT
    fat_off = res * bps
    root_off = (res + nfat * spf) * bps
    root_size = rootents * 32
    data_off = root_off + root_size

    def cluster_off(c):
        return data_off + (c - 2) * spc * bps

    def fat_entry(c):
        off = fat_off + c + c // 2
        w = int.from_bytes(data[off:off + 2], 'little')
        return (w >> 4) & 0xFFF if c & 1 else w & 0xFFF

    def strip_dir(off, size):
        entries = []
        for i in range(size // 32):
            e = bytes(data[off + i * 32: off + i * 32 + 32])
            if e[0] == 0:
                break
            if e[0] == 0xE5 or e[11] == 0x0F:
                continue
            entries.append(e)
        data[off:off + size] = b''.join(entries) + b'\x00' * (size - 32 * len(entries))

    strip_dir(root_off, root_size)
    for i in range(rootents):
        e = bytes(data[root_off + i * 32: root_off + i * 32 + 32])
        if e[0] == 0:
            break
        if e[11] == 0x10 and e[0] != 0x2E:           # sous-repertoire
            c = int.from_bytes(e[26:28], 'little')
            while 2 <= c < 0xFF8:
                strip_dir(cluster_off(c), spc * bps)
                c = fat_entry(c)
    image.write_bytes(bytes(data))


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / 'MIDISYN.ST'
    if not MIDISYN.exists():
        sys.exit('MIDISYN.TOS introuvable : lancer d\'abord python3 build_midisyn.py')

    with tempfile.TemporaryDirectory(prefix='midisyn_disk_') as tmp:
        tmp = Path(tmp)
        image = tmp / 'MIDISYN.ST'
        mtoolsrc = tmp / 'mtoolsrc'
        mtoolsrc.write_text(
            'MTOOLS_NO_VFAT=1\nMTOOLS_SKIP_CHECK=1\n'
            f'drive t: file="{image}"\n')
        # LC_ALL=C est indispensable : macOS exporte LC_CTYPE=UTF-8 (qui n'est
        # PAS un nom de locale valide — bash le réécrit en C.UTF-8 pour ses
        # propres enfants, d'où le comportement différent bash vs python).
        # Avec LC_CTYPE=UTF-8, mtools 4.0.41 échoue dans setlocale() et sa
        # conversion de noms de fichiers déraille : mmd ne crée plus l'entrée
        # de répertoire et mcopy échoue avec « no match for target ».
        # LC_ALL=C domine LANG/LC_CTYPE et rend le build déterministe.
        env = dict(os.environ, MTOOLSRC=str(mtoolsrc), LC_ALL='C')

        with open(image, 'wb') as f:
            f.write(b'\x00' * (720 * 1024))
        run(['mformat', '-t', '80', '-h', '2', '-n', '9', 't:'], env=env)
        run(['mmd', 't:AUTO'], env=env)
        run(['mcopy', '-o', str(MIDISYN), 't:MIDISYN.TOS'], env=env)
        run(['mcopy', '-o', str(MIDISYN), 't:AUTO/MIDISYN.PRG'], env=env)
        lisezmoi = tmp / 'LISEZMOI.TXT'
        lisezmoi.write_bytes(LISEZMOI)
        run(['mcopy', '-o', '-t', str(lisezmoi), 't:LISEZMOI.TXT'], env=env)

        strip_vfat_entries(image)
        out.write_bytes(image.read_bytes())

    print(f'{out} : {out.stat().st_size} octets (720 Ko, FAT12)')
    print('Contenu : MIDISYN.TOS (racine), AUTO/MIDISYN.PRG (auto-boot), LISEZMOI.TXT')


if __name__ == '__main__':
    main()
