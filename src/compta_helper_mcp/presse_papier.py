"""Mettre du texte dans le presse-papier, accents et tabulations compris."""

from __future__ import annotations

import subprocess
import sys

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


def copier(texte: str) -> None:
    if sys.platform == "win32":
        _copier_windows(texte)
    elif sys.platform == "darwin":
        subprocess.run(["pbcopy"], input=texte.encode("utf-8"), check=True)
    else:
        raise RuntimeError("Copie dans le presse-papier non prise en charge sur ce système.")


def lire() -> str:
    """Pour les tests, sous Windows seulement."""
    import ctypes
    from ctypes import wintypes

    user32, kernel32 = _api()
    if not user32.OpenClipboard(None):
        raise RuntimeError("Presse-papier occupé.")
    try:
        poignee = user32.GetClipboardData(CF_UNICODETEXT)
        if not poignee:
            return ""
        pointeur = kernel32.GlobalLock(poignee)
        try:
            return ctypes.wstring_at(pointeur)
        finally:
            kernel32.GlobalUnlock(wintypes.HGLOBAL(poignee))
    finally:
        user32.CloseClipboard()


def _api():  # type: ignore[no-untyped-def]
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL
    return user32, kernel32


def _copier_windows(texte: str) -> None:
    import ctypes
    import time

    user32, kernel32 = _api()
    donnees = ctypes.create_unicode_buffer(texte)  # terminé par un zéro
    taille = ctypes.sizeof(donnees)
    for _ in range(10):  # un autre programme peut tenir le presse-papier un instant
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("Le presse-papier est occupé par un autre programme ; réessayer.")
    try:
        user32.EmptyClipboard()
        memoire = kernel32.GlobalAlloc(GMEM_MOVEABLE, taille)
        if not memoire:
            raise RuntimeError("Mémoire insuffisante pour le presse-papier.")
        pointeur = kernel32.GlobalLock(memoire)
        ctypes.memmove(pointeur, donnees, taille)
        kernel32.GlobalUnlock(memoire)
        if not user32.SetClipboardData(CF_UNICODETEXT, memoire):
            kernel32.GlobalFree(memoire)
            raise RuntimeError("Le texte n'a pas pu être mis dans le presse-papier.")
    finally:
        user32.CloseClipboard()
