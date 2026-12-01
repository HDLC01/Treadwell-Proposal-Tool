"""Recording both sides of a Phone Link call on Windows. Grown from the Windows test app
(calltest_win.py), whose capture was proven on Hanz's PC on 2026-12-01:

  them = everything the PC plays on the call output device (a WASAPI loopback, PyAudioWPatch)
  me   = the call microphone

Call apps such as Phone Link use Windows' "communications" device, which can differ from the normal
default, so both sides follow the communications default (falling back to the normal one) unless a
device is picked in the settings. A Phone Link call's sound is played by svchost.exe on that device;
`call_session()` asks Windows whether one of the call programs is playing there right now.

WASAPI loopback sends nothing while the PC is silent, so missing time is written as silence and every
file keeps real time. A device change (a headset connecting) restarts both sides as a new numbered
part; each part knows its offset from the start of the call. Files are mono 16-bit WAV.

Windows only: imported by app.py and the self-test, never by the logic or its tests.
"""
from __future__ import annotations

import io
import logging
import math
import os
import threading
import time
import wave
from typing import Callable

import numpy as np
import pyaudiowpatch as pyaudio

from .machine import Reading

log = logging.getLogger("recorder")
RETRY_S = 5               # a side that died is tried again this often
WATCH_S = 1.0             # devices and call programs are checked this often
SILENT_AFTER_S = 0.3      # no audio for this long = silence (loopback sends nothing when quiet)
TONE_HZ, TONE_S = 880, 0.8


def level_db(samples: np.ndarray) -> float:
    if samples.size == 0:
        return -120.0
    x = samples.astype(np.float32) / 32768.0
    return 20.0 * math.log10(math.sqrt(float(np.mean(x * x))) + 1e-12)


def com_init() -> None:
    """Windows' audio interfaces need COM on the calling thread (the recorder's worker thread)."""
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception:  # noqa: BLE001 - already initialised, or not Windows
        pass


# ── Windows audio: default devices, call programs ────────────────────────────────────────────────
def default_devices() -> dict[str, str]:
    """Live default device names: normal and communications, speakers and microphone. PortAudio's own
    list goes stale until it is restarted; this does not."""
    names = {"speakers": "", "mic": "", "call_speakers": "", "call_mic": ""}
    try:
        import comtypes
        from pycaw.api.mmdeviceapi import IMMDeviceEnumerator
        from pycaw.constants import CLSID_MMDeviceEnumerator, EDataFlow, ERole
        from pycaw.pycaw import AudioUtilities
        enum = comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator,
                                         comtypes.CLSCTX_INPROC_SERVER)
    except Exception:  # noqa: BLE001
        return names
    want = {
        "speakers": (EDataFlow.eRender, ERole.eMultimedia),
        "mic": (EDataFlow.eCapture, ERole.eMultimedia),
        "call_speakers": (EDataFlow.eRender, ERole.eCommunications),
        "call_mic": (EDataFlow.eCapture, ERole.eCommunications),
    }
    for key, (flow, role) in want.items():
        try:
            dev = enum.GetDefaultAudioEndpoint(flow.value, role.value)
            names[key] = AudioUtilities.CreateDevice(dev).FriendlyName or ""
        except Exception:  # noqa: BLE001 - "Element not found" = no such device right now
            names[key] = ""
    return names


def _same_device(a: str, b: str) -> bool:
    return bool(a and b) and (a == b or a.startswith(b[:31]) or b.startswith(a[:31]))


def playing_programs(device: str = "") -> dict[str, set[str]] | None:
    """{output device name: names of programs with an ACTIVE audio session on it}; only `device`'s
    when it is named and found. None when Windows can't be asked."""
    try:
        from pycaw.api.audiopolicy import IAudioSessionControl2
        from pycaw.constants import DEVICE_STATE, EDataFlow
        from pycaw.pycaw import AudioUtilities
        import psutil
        devices = AudioUtilities.GetAllDevices(EDataFlow.eRender.value, DEVICE_STATE.ACTIVE.value)
    except Exception:  # noqa: BLE001
        return None
    devices = [d for d in devices if d is not None]
    if device:
        devices = [d for d in devices if _same_device(d.FriendlyName or "", device)] or devices
    out: dict[str, set[str]] = {}
    for d in devices:
        try:
            sessions = d.AudioSessionManager.GetSessionEnumerator()
            count = sessions.GetCount()
        except Exception:  # noqa: BLE001 - this device can't be asked: skip only it
            continue
        names = out.setdefault(d.FriendlyName or "?", set())
        for i in range(count):
            try:
                ctl = sessions.GetSession(i).QueryInterface(IAudioSessionControl2)
                if ctl.GetState() != 1:                       # 1 = AudioSessionStateActive
                    continue
                pid = ctl.GetProcessId()
                names.add(psutil.Process(pid).name() if pid else "System sounds")
            except Exception:  # noqa: BLE001 - that program just closed
                continue
    return out if out else None


def call_session(programs: list[str], device: str = "") -> bool | None:
    """Is a call program (svchost.exe for Phone Link) playing on the call device? None = can't tell."""
    playing = playing_programs(device)
    if playing is None:
        return None
    wanted = {p.lower() for p in programs}
    return any(n.lower() in wanted for names in playing.values() for n in names)


def list_devices() -> tuple[list[str], list[str]]:
    """(outputs the recorder can listen to, microphones), by name, from a fresh device list (a phone's
    Bluetooth device appears only once it connects). Never while a call is being recorded."""
    pa = pyaudio.PyAudio()
    try:
        w = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        devs = [pa.get_device_info_by_index(i) for i in range(pa.get_device_count())]
        devs = [d for d in devs if d["hostApi"] == w["index"]]
        outs = sorted({d["name"].replace(" [Loopback]", "") for d in devs if d.get("isLoopbackDevice")})
        ins = sorted({d["name"] for d in devs if d["maxInputChannels"] > 0 and not d.get("isLoopbackDevice")})
        return outs, ins
    finally:
        pa.terminate()


# ── one side of a call ───────────────────────────────────────────────────────────────────────────
class Side:
    """Records one side to a mono 16-bit WAV with a live level."""

    def __init__(self, who: str) -> None:
        self.who = who                          # "them" | "me"
        self.stream = None
        self.wav: wave.Wave_write | None = None
        self.path = ""
        self.rate = 48000
        self.channels = 2
        self.part_t0 = 0.0
        self.frames = 0
        self.level = -120.0
        self.peak = -120.0
        self.last_audio = 0.0
        self.device = ""
        self.part = 0
        self.down = False
        self.next_try = 0.0
        self.closing = False
        self.lock = threading.Lock()
        self.error = ""

    @staticmethod
    def _wasapi(pa) -> dict:
        return pa.get_host_api_info_by_type(pyaudio.paWASAPI)

    def find_device(self, pa, prefer: str) -> dict:
        """The PortAudio device for this side: the one named `prefer` when it is there, else Windows'
        normal default."""
        w = self._wasapi(pa)
        devs = [pa.get_device_info_by_index(i) for i in range(pa.get_device_count())]
        devs = [d for d in devs if d["hostApi"] == w["index"]]
        if self.who == "me":
            mics = [d for d in devs if d["maxInputChannels"] > 0 and not d.get("isLoopbackDevice")]
            for d in mics:
                if prefer and _same_device(d["name"], prefer):
                    return d
            if w["defaultInputDevice"] < 0:
                raise RuntimeError("no microphone is switched on")
            return pa.get_device_info_by_index(w["defaultInputDevice"])
        loops = [d for d in devs if d.get("isLoopbackDevice")]
        target = prefer or pa.get_device_info_by_index(w["defaultOutputDevice"])["name"]
        for d in loops:
            if _same_device(d["name"].replace(" [Loopback]", ""), target):
                return d
        if prefer:                                # that device has no loopback now: use the default
            return self.find_device(pa, "")
        raise RuntimeError("no loopback for '%s'" % target)

    def start(self, pa, path: str | None, prefer: str = "") -> None:
        info = self.find_device(pa, prefer)
        self.device = info["name"].replace(" [Loopback]", "")
        self.rate = int(info["defaultSampleRate"])
        self.channels = max(1, min(2, int(info["maxInputChannels"])))
        self.frames = 0
        self.closing = False
        self.path = path or ""
        self.wav = None
        if path:
            self.wav = wave.open(path, "wb")
            self.wav.setnchannels(1)
            self.wav.setsampwidth(2)
            self.wav.setframerate(self.rate)
        self.part_t0 = time.monotonic()
        self.last_audio = 0.0
        try:
            self.stream = pa.open(format=pyaudio.paInt16, channels=self.channels, rate=self.rate,
                                  input=True, input_device_index=info["index"],
                                  frames_per_buffer=int(self.rate * 0.1), stream_callback=self._cb)
            self.stream.start_stream()
        except Exception:
            self.stream = None
            self._close_file(remove=True)
            raise
        self.down = False

    def _pad_to(self, part_elapsed: float) -> None:
        gap = int(part_elapsed * self.rate) - self.frames
        if gap > int(self.rate * 0.05) and self.wav:
            self.wav.writeframes(b"\x00\x00" * gap)
            self.frames += gap

    def _cb(self, data, frame_count, _time_info, _status):
        if self.closing:
            return (None, pyaudio.paComplete)
        try:
            with self.lock:
                now = time.monotonic()
                self._pad_to(max(0.0, now - self.part_t0 - frame_count / self.rate))
                samples = np.frombuffer(data, dtype=np.int16)
                if self.channels > 1:
                    samples = samples.reshape(-1, self.channels).mean(axis=1).astype(np.int16)
                if self.wav:
                    self.wav.writeframes(samples.tobytes())
                self.frames += frame_count
                db = level_db(samples)
                self.level = db
                self.peak = max(self.peak, db)
                self.last_audio = now
        except Exception as e:  # noqa: BLE001 - keep recording; report once
            self.error = self.error or str(e)
        return (None, pyaudio.paContinue)

    def current_level(self) -> float:
        if not self.stream or time.monotonic() - self.last_audio > SILENT_AFTER_S:
            return -120.0
        return self.level

    def active(self) -> bool:
        try:
            return bool(self.stream and self.stream.is_active())
        except Exception:  # noqa: BLE001
            return False

    def _close_file(self, remove: bool = False) -> None:
        with self.lock:
            if self.wav:
                if not remove:
                    self._pad_to(time.monotonic() - self.part_t0)
                self.wav.close()
                self.wav = None
        if remove and self.path:
            try:
                os.remove(self.path)
            except OSError:
                pass

    def stop(self) -> None:
        """Never holds the lock while PortAudio waits for the callback (that deadlocks)."""
        self.closing = True
        with self.lock:
            stream, self.stream = self.stream, None
        if stream:
            try:
                stream.stop_stream()
            except Exception:  # noqa: BLE001
                pass
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass
        self._close_file()
        self.level = -120.0


# ── a call: both sides, restarts when the call devices change ────────────────────────────────────
class Capture:
    """The recorder's `capture`: start(call_id), read() -> Reading, stop() -> [part]."""

    def __init__(self, folder: str, settings: Callable) -> None:
        self.folder = str(folder)
        os.makedirs(self.folder, exist_ok=True)
        self.settings = settings                 # () -> config.Config, read at each call's start
        self.pa = None
        self.them = Side("them")
        self.me = Side("me")
        self.t0 = 0.0
        self.call_id = ""
        self.devices: dict[str, str] = {}
        self.parts: list[dict] = []
        self.next_watch = 0.0
        self.session: bool | None = None
        self.programs: list[str] = []
        self.listen_to = self.mic = ""
        self.running = False

    def _path(self, side: Side) -> str:
        return os.path.join(self.folder, "%s-%s-%d.wav" % (self.call_id, side.who, side.part))

    def _start_side(self, side: Side, why: str = "") -> bool:
        picked = self.listen_to if side.who == "them" else self.mic
        prefer = picked or self.devices.get("call_speakers" if side.who == "them" else "call_mic", "")
        side.part += 1
        path = self._path(side)
        try:
            side.start(self.pa, path, prefer)
        except Exception as e:  # noqa: BLE001
            side.part -= 1
            if not side.down:
                log.warning("the %s side could not start (%s)%s", side.who, e,
                            "; only the other person is recorded" if side.who == "me" else "")
            side.down = True
            side.device = ""
            side.next_try = time.monotonic() + RETRY_S
            return False
        self.parts.append({"speaker": side.who, "path": path, "offset_s": round(side.part_t0 - self.t0, 3)})
        if why:
            log.info("the %s side restarted as part %d because %s; now on %s", side.who, side.part, why, side.device)
        return True

    def start(self, call_id: str) -> None:
        cfg = self.settings()
        self.listen_to, self.mic = cfg.output_device, cfg.microphone
        self.programs = list(cfg.call_programs)
        self.call_id = call_id
        self.parts = []
        self.them, self.me = Side("them"), Side("me")
        self.devices = default_devices()
        self.pa = pyaudio.PyAudio()
        self.t0 = time.monotonic()
        if not self._start_side(self.them):
            self._close_all()
            raise RuntimeError("couldn't listen to the call device (speakers or headset)")
        self._start_side(self.me)
        self.running = True
        self.next_watch = 0.0
        log.info("recording: call output %s, microphone %s (picked: %s / %s)", self.them.device,
                 self.me.device or "none", self.listen_to or "automatic", self.mic or "automatic")

    def _watch(self) -> None:
        """Every second: a device change restarts both sides; a side that died is tried again; ask
        Windows whether the call program is playing."""
        devices = default_devices()
        if devices.get("speakers") and devices != self.devices:
            changed = ", ".join("%s '%s' -> '%s'" % (k, self.devices.get(k), v)
                                for k, v in devices.items() if self.devices.get(k) != v)
            self._restart_all("a device changed (%s)" % changed, devices)
        else:
            for side in (self.them, self.me):
                if side.down:
                    if time.monotonic() >= side.next_try:
                        self._start_side(side, "it came back")
                elif not side.active():
                    side.stop()
                    self._start_side(side, "it stopped")
        for side in (self.them, self.me):
            if side.error:
                log.warning("the %s side reported an error: %s", side.who, side.error)
                side.error = ""
        self.session = call_session(self.programs, self.them.device)

    def _restart_all(self, why: str, devices: dict[str, str]) -> None:
        self.them.stop()
        self.me.stop()
        if self.pa:
            self.pa.terminate()
        self.devices = devices
        self.pa = pyaudio.PyAudio()
        for side in (self.them, self.me):
            side.down = False
            self._start_side(side, why)

    def read(self) -> Reading:
        if not self.running:
            return Reading()
        now = time.monotonic()
        if now >= self.next_watch:
            self.next_watch = now + WATCH_S
            try:
                self._watch()
            except Exception as e:  # noqa: BLE001 - the recording must never die mid-call
                log.warning("device watch failed: %s", e)
        return Reading(them_db=self.them.current_level(), me_db=self.me.current_level(), call_session=self.session)

    def _close_all(self) -> None:
        self.them.stop()
        self.me.stop()
        if self.pa:
            self.pa.terminate()
            self.pa = None

    def stop(self) -> list[dict]:
        self.running = False
        self._close_all()
        log.info("recording stopped: %d file(s)", len(self.parts))
        return [p for p in self.parts if os.path.exists(p["path"])]


# ── the self-test's sound check ──────────────────────────────────────────────────────────────────
def tone_wav() -> bytes:
    rate = 44100
    t = np.arange(int(rate * TONE_S)) / rate
    env = np.minimum(1, np.minimum(t / 0.05, (TONE_S - t) / 0.05))
    y = (0.5 * np.sin(2 * np.pi * TONE_HZ * t) * env * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(y.tobytes())
    return buf.getvalue()


def play_tone() -> None:
    import winsound
    winsound.PlaySound(tone_wav(), winsound.SND_MEMORY)
