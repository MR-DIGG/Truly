"""The PC's own microphone and speakers, through Windows' built-in waveIn/waveOut (winmm.dll) via ctypes.

Live listening (ADR-0023) has to work with Truly's window closed, so it can't use the browser's microphone.
winmm ships with every Windows, so this adds no package (P8, non-negotiable 10). Windows does the resampling:
the microphone is always read as 16 kHz mono 16-bit, the format the speech recognizer wants.

Windows shows its own "microphone in use" mark in the taskbar while a MicIn is open.
On other systems, or with no microphone, opening raises AudioUnavailable with a plain-words reason.
"""
from __future__ import annotations

import array
import ctypes
import os
import sys
import threading
from ctypes import wintypes


class AudioUnavailable(Exception):
    """The microphone or speakers can't be used; the message says why in plain words."""


WAVE_MAPPER = 0xFFFFFFFF
WAVE_FORMAT_PCM = 1
CALLBACK_EVENT = 0x00050000
WHDR_DONE = 0x00000001
MMSYSERR_NOERROR = 0
WAIT_TIMEOUT = 0x102

ERRORS = {
    2: "no microphone or speaker was found",           # MMSYSERR_BADDEVICEID
    4: "the device is busy in another app",            # MMSYSERR_ALLOCATED
    6: "no audio driver is installed",                 # MMSYSERR_NODRIVER
    7: "out of memory",                                # MMSYSERR_NOMEM
    32: "the device doesn't support this format",      # WAVERR_BADFORMAT
}


class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [("wFormatTag", wintypes.WORD), ("nChannels", wintypes.WORD), ("nSamplesPerSec", wintypes.DWORD),
                ("nAvgBytesPerSec", wintypes.DWORD), ("nBlockAlign", wintypes.WORD),
                ("wBitsPerSample", wintypes.WORD), ("cbSize", wintypes.WORD)]


class WAVEHDR(ctypes.Structure):
    pass


WAVEHDR._fields_ = [("lpData", ctypes.c_void_p), ("dwBufferLength", wintypes.DWORD),
                    ("dwBytesRecorded", wintypes.DWORD), ("dwUser", ctypes.c_size_t), ("dwFlags", wintypes.DWORD),
                    ("dwLoops", wintypes.DWORD), ("lpNext", ctypes.POINTER(WAVEHDR)), ("reserved", ctypes.c_size_t)]


def pcm_format(rate: int) -> WAVEFORMATEX:
    return WAVEFORMATEX(WAVE_FORMAT_PCM, 1, rate, rate * 2, 2, 16, 0)


_api = None


def _winmm():
    """Load winmm/kernel32 once and declare the signatures (handles are pointer-sized on 64-bit Windows)."""
    global _api
    if _api is not None:
        return _api
    if os.name != "nt":
        raise AudioUnavailable("the PC's microphone can only be used on Windows")
    w = ctypes.WinDLL("winmm")
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    H, P, U = ctypes.c_void_p, ctypes.POINTER(WAVEHDR), wintypes.UINT
    for pre in ("waveIn", "waveOut"):
        open_ = getattr(w, pre + "Open")
        open_.argtypes = [ctypes.POINTER(H), U, ctypes.POINTER(WAVEFORMATEX), ctypes.c_size_t, ctypes.c_size_t,
                          wintypes.DWORD]
        open_.restype = U
        for name in ("PrepareHeader", "UnprepareHeader"):
            f = getattr(w, pre + name)
            f.argtypes, f.restype = [H, P, U], U
        for name in ("Reset", "Close"):
            f = getattr(w, pre + name)
            f.argtypes, f.restype = [H], U
    w.waveInAddBuffer.argtypes, w.waveInAddBuffer.restype = [H, P, U], U
    w.waveInStart.argtypes, w.waveInStart.restype = [H], U
    w.waveInStop.argtypes, w.waveInStop.restype = [H], U
    w.waveOutWrite.argtypes, w.waveOutWrite.restype = [H, P, U], U
    w.waveInGetNumDevs.argtypes, w.waveInGetNumDevs.restype = [], U
    k.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    k.CreateEventW.restype = H
    k.WaitForSingleObject.argtypes, k.WaitForSingleObject.restype = [H, wintypes.DWORD], wintypes.DWORD
    k.CloseHandle.argtypes, k.CloseHandle.restype = [H], wintypes.BOOL
    _api = (w, k)
    return _api


def _check(rc: int, what: str) -> None:
    if rc != MMSYSERR_NOERROR:
        raise AudioUnavailable(f"{what}: {ERRORS.get(rc, f'Windows audio error {rc}')}")


def to_pcm16(samples) -> bytes:
    a = array.array("h", (max(-32768, min(32767, int(x * 32767))) for x in samples))
    if sys.byteorder == "big":
        a.byteswap()
    return a.tobytes()


class MicIn:
    """The default microphone as 16 kHz mono 16-bit chunks. read() returns bytes, or b"" on a quiet timeout."""

    def __init__(self, rate: int = 16000, chunk_ms: int = 100, buffers: int = 10):
        self.rate = rate
        self.chunk = rate * 2 * chunk_ms // 1000
        self.n = buffers
        self.h = ctypes.c_void_p()
        self.event = None
        self.bufs: list = []
        self.hdrs: list[WAVEHDR] = []
        self.next = 0
        self.closed = True

    def open(self) -> "MicIn":
        w, k = _winmm()
        if w.waveInGetNumDevs() == 0:
            raise AudioUnavailable("no microphone was found")
        self.event = k.CreateEventW(None, False, False, None)
        fmt = pcm_format(self.rate)
        _check(w.waveInOpen(ctypes.byref(self.h), WAVE_MAPPER, ctypes.byref(fmt), self.event or 0, 0,
                            CALLBACK_EVENT), "couldn't open the microphone")
        for _ in range(self.n):
            buf = ctypes.create_string_buffer(self.chunk)
            hdr = WAVEHDR()
            hdr.lpData = ctypes.cast(buf, ctypes.c_void_p)
            hdr.dwBufferLength = self.chunk
            _check(w.waveInPrepareHeader(self.h, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR)), "microphone buffer")
            _check(w.waveInAddBuffer(self.h, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR)), "microphone buffer")
            self.bufs.append(buf)
            self.hdrs.append(hdr)
        _check(w.waveInStart(self.h), "couldn't start the microphone")
        self.closed = False
        return self

    def read(self, timeout_s: float = 0.5) -> bytes:
        if self.closed:
            raise AudioUnavailable("the microphone is closed")
        w, k = _winmm()
        hdr = self.hdrs[self.next]
        if not hdr.dwFlags & WHDR_DONE:
            k.WaitForSingleObject(self.event, int(timeout_s * 1000))
            if not hdr.dwFlags & WHDR_DONE:
                return b""
        data = ctypes.string_at(self.bufs[self.next], hdr.dwBytesRecorded)
        if not self.closed:                 # hand the buffer back to Windows
            w.waveInUnprepareHeader(self.h, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR))
            hdr.dwFlags, hdr.dwBytesRecorded = 0, 0
            w.waveInPrepareHeader(self.h, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR))
            w.waveInAddBuffer(self.h, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR))
        self.next = (self.next + 1) % self.n
        return data

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        w, k = _winmm()
        w.waveInStop(self.h)
        w.waveInReset(self.h)               # returns every buffer, marked done
        for hdr in self.hdrs:
            w.waveInUnprepareHeader(self.h, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR))
        w.waveInClose(self.h)
        if self.event:
            k.CloseHandle(self.event)
        self.hdrs, self.bufs = [], []


class SpeakerOut:
    """The default speakers. play() blocks until the sound has finished or stop() was called."""

    def __init__(self):
        self.h = ctypes.c_void_p()
        self.rate = 0
        self.event = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def _open(self, rate: int) -> None:
        w, k = _winmm()
        if self.rate == rate:
            return
        self.close()
        if self.event is None:
            self.event = k.CreateEventW(None, False, False, None)
        fmt = pcm_format(rate)
        _check(w.waveOutOpen(ctypes.byref(self.h), WAVE_MAPPER, ctypes.byref(fmt), self.event or 0, 0,
                             CALLBACK_EVENT), "couldn't open the speakers")
        self.rate = rate

    def play(self, samples, rate: int) -> bool:
        """True if it played to the end, False if stopped."""
        with self._lock:
            self._stop.clear()
            self._open(rate)
            w, k = _winmm()
            data = to_pcm16(samples)
            buf = ctypes.create_string_buffer(data, len(data))
            hdr = WAVEHDR()
            hdr.lpData = ctypes.cast(buf, ctypes.c_void_p)
            hdr.dwBufferLength = len(data)
            _check(w.waveOutPrepareHeader(self.h, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR)), "speaker buffer")
            try:
                _check(w.waveOutWrite(self.h, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR)), "couldn't play sound")
                while not hdr.dwFlags & WHDR_DONE:
                    if self._stop.is_set():
                        w.waveOutReset(self.h)
                        break
                    k.WaitForSingleObject(self.event, 50)
            finally:
                w.waveOutUnprepareHeader(self.h, ctypes.byref(hdr), ctypes.sizeof(WAVEHDR))
            return not self._stop.is_set()

    def stop(self) -> None:
        self._stop.set()

    def close(self) -> None:
        if self.rate:
            w, _k = _winmm()
            w.waveOutReset(self.h)
            w.waveOutClose(self.h)
            self.rate = 0
