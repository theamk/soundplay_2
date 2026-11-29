# Copyright (C) 2025 theamk
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
"""
A low-level library (and a CLI) to process sounds for soundplay_2 board.

This deals with audio formats. It does not know how to talk to board,
see uploader.py for this.

Audio files are decoded with "miniaudio" library (WAV, FLAC, MP3 and Ogg Vorbis), which has no
external dependencies and works on Linux and Windows. Everything else (filtering, resampling to
8 kHz, normalization) is done in pure Python, in a way that mimics what "sox" was doing before:
    sox -D INPUT -b8 -c1 -r8000 -eunsigned -traw - gain -n -1 highpass 10 lowpass 4000
miniaudio's own resampler is not used: it lets through a lot of aliasing (a 5 kHz tone comes out at -9 dB).
"""

from __future__ import annotations

from collections.abc import Callable, Generator, Sequence
from typing import Optional
import argparse
import array
import dataclasses
import datetime
import enum
import logging
import math
import operator
import os
import sys
import tempfile
import threading
import time
import wave

import miniaudio


class Compression(enum.Enum):
    """Audio formats supported by the board
    Lowercased version of enum names are also used as file extensions.
    The numeric values match the values in MEMORY_LAYOUT.md
    """
    # Unsigned, mono, 8 bit, 8000 Hz
    RAW8U = 1

    # Dialogic/OKI 4-bit ADPCM audio, 8000 Hz
    # Not implemented yet
    # VOX = 2

def calculate_duration_s(data_len: int, compression: Compression) -> float:
    """Given the size of data block and compression, calculate the duration of audio in seconds"""
    if compression == Compression.RAW8U        :
        return data_len / 8000.0
    assert False

@dataclasses.dataclass(frozen=True)
class AudioFile:
    """Audio file, in the board-compatible format"""

    # Original name, for reference only
    name: str
    data: bytes  # Bytes to be uploaded
    compression: Compression

    @property
    def duration_s(self) -> float:
        return calculate_duration_s(len(self.data), self.compression)

    def size_whole_kb(self) -> int:
        """Size in KB, rounded up. This can be presented to user, and won't have
        "out of space" errors due to padding"""
        return (len(self.data) + 1023) // 1024

    def __str__(self) -> str:
        return (self.name  or "(name missing)") + \
            f" ({self.compression.name}, {self.duration_s:.2f}s, {self.size_whole_kb()}K)"

    def __repr__(self) -> str:
        if len(self.data) > 8:
            data_r = f'({len(self.data)}b){self.data[:8]!a}...'
        else:
            data_r = repr(self.data)
        return f'AudioFile(name={self.name!r}, data={data_r}, compression={self.compression!r}'


class AudioError(Exception):
    """An exception raised on audio problems (bad format)"""


OUTPUT_RATE = 8000
HIGHPASS_HZ = 10.0      # Removes DC offset
LOWPASS_HZ = 4000.0     # Gentle 2-pole filter, same as sox "lowpass 4000"; shapes the sound a bit
NORMALIZE_DB = -1.0     # Peak level after all processing
RESAMPLER_ATTEN_DB = 70.0      # Stopband attenuation; 8-bit output only has ~48 dB of range
RESAMPLER_TRANSITION_HZ = 800.0


def _kaiser_lowpass(numtaps: int, cutoff: float, fs: float, atten_db: float) -> list[float]:
    """Windowed-sinc FIR lowpass filter (Kaiser window), normalized to unity DC gain"""
    beta = 0.1102 * (atten_db - 8.7)

    def bessel_i0(x: float) -> float:
        total, term, k = 1.0, 1.0, 1
        while term > 1e-12 * total:
            term *= (x / (2 * k)) ** 2
            total += term
            k += 1
        return total

    m = numtaps - 1
    fc = cutoff / fs
    i0_beta = bessel_i0(beta)
    taps = []
    for n in range(numtaps):
        k = n - m / 2
        sinc = math.sin(2 * math.pi * fc * k) / (math.pi * k) if k else 2 * fc
        window = bessel_i0(beta * math.sqrt(max(0.0, 1 - (2 * n / m - 1) ** 2))) / i0_beta if m else 1.0
        taps.append(sinc * window)
    total = sum(taps)
    return [t / total for t in taps]


def resample(samples: Sequence[float], in_rate: int, out_rate: int = OUTPUT_RATE) -> array.array[float]:
    """
    Resample using polyphase FIR filter, with rational ratio out_rate/in_rate.
    Output has len(samples) * out_rate // in_rate samples, aligned with input (no delay).
    """
    if in_rate <= 0:
        raise AudioError(f'Invalid sample rate {in_rate}')
    g = math.gcd(in_rate, out_rate)
    up, down = out_rate // g, in_rate // g
    if up == down:
        return array.array('f', samples)

    # Stopband starts slightly above lower Nyquist frequency: aliases of signals there land
    # above the passband edge.
    nyquist = min(in_rate, out_rate) / 2
    cutoff = nyquist - RESAMPLER_TRANSITION_HZ / 2 + 300
    fs_high = in_rate * up
    per_phase = int(math.ceil(
        (RESAMPLER_ATTEN_DB - 8) / (2.285 * 2 * math.pi * RESAMPLER_TRANSITION_HZ / fs_high) / up)) | 1
    numtaps = per_phase * up
    taps = [t * up for t in _kaiser_lowpass(numtaps, cutoff, fs_high, RESAMPLER_ATTEN_DB)]
    # Reversed per-phase taps, so they can be multiplied with forward slices of input
    phases = [list(reversed(taps[p::up])) for p in range(up)]

    padding = array.array('f', bytes(4 * per_phase))
    padded = padding + array.array('f', samples) + padding
    delay = (numtaps - 1) // 2  # In high-rate samples; compensated so output is aligned with input
    mul = operator.mul
    out = array.array('f', bytes(4 * (len(samples) * up // down)))
    for n in range(len(out)):
        pos = n * down + delay
        # This is the hot loop: dot product is done by C code in sum() and map()
        start = pos // up + 1
        out[n] = sum(map(mul, phases[pos % up], padded[start:start + per_phase]))
    return out


def _biquad(kind: str, freq: float, fs: float) -> tuple[float, float, float, float, float]:
    """Butterworth (Q=1/sqrt(2)) biquad coefficients (b0, b1, b2, a1, a2), same as sox highpass/lowpass"""
    w0 = 2 * math.pi * freq / fs
    alpha = math.sin(w0) / math.sqrt(2)
    cos_w0 = math.cos(w0)
    if kind == 'highpass':
        b0, b1, b2 = (1 + cos_w0) / 2, -(1 + cos_w0), (1 + cos_w0) / 2
    elif kind == 'lowpass':
        b0, b1, b2 = (1 - cos_w0) / 2, 1 - cos_w0, (1 - cos_w0) / 2
    else:
        raise ValueError(kind)
    a0 = 1 + alpha
    return b0 / a0, b1 / a0, b2 / a0, -2 * cos_w0 / a0, (1 - alpha) / a0


def _apply_biquads(samples: Sequence[float], sections: list[tuple[float, float, float, float, float]]
                   ) -> array.array[float]:
    out = array.array('f', samples)
    for b0, b1, b2, a1, a2 in sections:
        x1 = x2 = y1 = y2 = 0.0
        for i, x in enumerate(out):
            y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
            x2, x1, y2, y1 = x1, x, y1, y
            out[i] = y
    return out


def convert_samples(samples: Sequence[float], sample_rate: int) -> bytes:
    """
    Convert mono float samples (range -1..1) to board format: unsigned 8-bit, 8 kHz, normalized.
    Same processing as sox "gain -n -1 highpass 10 lowpass 4000", except that normalization is done last,
    so the full 8-bit range is used.
    """
    sections = [_biquad('highpass', HIGHPASS_HZ, sample_rate)]
    if LOWPASS_HZ < sample_rate / 2:
        sections.append(_biquad('lowpass', LOWPASS_HZ, sample_rate))
    filtered = _apply_biquads(samples, sections)
    resampled = resample(filtered, sample_rate, OUTPUT_RATE)

    peak = max(map(abs, resampled), default=0.0)
    gain = 10 ** (NORMALIZE_DB / 20) / peak if peak > 1e-9 else 0.0
    # No dither (same as sox -D): decreases dynamic range, but also gets rid of the background noise
    scale = 128 * gain
    return bytes(min(255, max(0, math.floor(128.5 + scale * x))) for x in resampled)


# Format-specific info functions, tried in order. MP3 is last, as its parser is the least strict.
_INFO_FUNCTIONS: list[tuple[str, Callable[[bytes], miniaudio.SoundFileInfo]]] = [
    ('WAV', miniaudio.wav_get_info),
    ('FLAC', miniaudio.flac_get_info),
    ('Ogg Vorbis', miniaudio.vorbis_get_info),
    ('MP3', miniaudio.mp3_get_info),
]


def decode_audio(data: bytes) -> tuple[array.array[float], int, str]:
    """Decode audio file contents into mono float samples. Returns (samples, sample_rate, format_name)."""
    for format_name, get_info in _INFO_FUNCTIONS:
        try:
            info = get_info(data)
        except miniaudio.MiniaudioError:
            continue
        if info.sample_rate <= 0 or info.num_frames == 0:
            continue
        try:
            # Same sample rate as the file: we only want channel mixing, not miniaudio's resampler
            decoded = miniaudio.decode(data, output_format=miniaudio.SampleFormat.FLOAT32, nchannels=1,
                                       sample_rate=info.sample_rate)
        except miniaudio.MiniaudioError as err:
            raise AudioError(f'Could not convert input file: {format_name} decoding failed: {err}') from err
        if decoded.sample_rate != info.sample_rate:
            raise AudioError(f'Unexpected sample rate change {info.sample_rate} -> {decoded.sample_rate}')
        return array.array('f', decoded.samples), info.sample_rate, format_name
    raise AudioError('Could not convert input file: unknown or unsupported audio format '
                     '(supported: WAV, FLAC, MP3, Ogg Vorbis)')


def read_one_file(filename: str) -> AudioFile:
    """Read a single input file, return AudioFile object"""
    logger = logging.getLogger('read_input')
    name = filename

    if filename.startswith('sin:') or filename.startswith('sine:'):
        # sine wave generation, format is FREQ[,duration][
        parts = filename.split(':', 1)[1].split(',')
        freq = float(parts[0])
        duration = float(parts[1]) if len(parts) >= 2 else 1.0
        # Use the full range (0..255)
        sample_rate = 8000
        step = freq * 2 * math.pi / sample_rate
        data = bytes([int(127.5 + 128 * math.sin(step * i)) for i in range(int(duration * sample_rate))])
        logger.info(f'Generated based on {filename!a}, got {len(data)} bytes of data, {_data_range(data)}')
        return AudioFile(name=name, data=data, compression=Compression.RAW8U)

    if filename.endswith('.raw8u'):
        # Raw data, pass as-is
        with open(filename, 'rb') as f:
            data = f.read()
        name = os.path.splitext(os.path.basename(filename))[0]  # Split trailer
        logger.info(f'Read raw file {filename!a}, got {len(data)} bytes of data, {_data_range(data)}')
        return AudioFile(name=name, data=data, compression=Compression.RAW8U)

    # Generic decode. Read file ourselves: this gives usual errors for missing files, and avoids
    # problems with non-ASCII file names on Windows.
    with open(filename, 'rb') as f:
        file_data = f.read()
    t0 = time.monotonic()
    samples, sample_rate, format_name = decode_audio(file_data)
    data = convert_samples(samples, sample_rate)
    name = os.path.basename(filename)

    # TODO: strip silence at the beginning/end.

    logger.info(f'Converted {filename!a} ({format_name}, {sample_rate} Hz, {len(samples) / sample_rate:.2f}s) '
                f'in {time.monotonic() - t0:.2f}s, got {len(data)} bytes of data, {_data_range(data)}')
    return AudioFile(name=name, data=data, compression=Compression.RAW8U)


def _data_range(data: bytes) -> str:
    return f'range {min(data)}..{max(data)}' if data else 'empty'


class Player:
    """
    Non-blocking local playback of board-format audio (unsigned 8-bit, 8 kHz).
    Call start(), then poll "finished" (e.g. from GUI timer); call close() when done.
    """
    BUFFERSIZE_MSEC = 200

    def __init__(self, af: AudioFile, backends: Optional[list[miniaudio.Backend]] = None) -> None:
        if af.compression != Compression.RAW8U:
            raise AudioError(f'Local playback of {af.compression.name} is not supported')
        self.duration_s = af.duration_s
        self._data = af.data
        self._backends = backends
        self._device: Optional[miniaudio.PlaybackDevice] = None
        self._started_at = 0.0
        # Do not rely on device.running: it is set by device.start() itself, so if generator finishes
        # before start() returns (e.g. empty data), it would stay set forever.
        self._all_sent = threading.Event()
        self._all_sent_at = 0.0

    def _generator(self) -> Generator[bytes, int, None]:
        data = self._data
        frames = yield b''
        pos = 0
        while pos < len(data):
            chunk = data[pos:pos + frames]
            pos += len(chunk)
            frames = yield chunk
        self._all_sent_at = time.monotonic()
        self._all_sent.set()
        while True:
            yield b''  # Silence until device is closed

    def start(self) -> None:
        logging.info(f'Playing {len(self._data)} bytes ({self.duration_s:.2f}s) locally')
        try:
            self._device = miniaudio.PlaybackDevice(
                output_format=miniaudio.SampleFormat.UNSIGNED8, nchannels=1, sample_rate=OUTPUT_RATE,
                buffersize_msec=self.BUFFERSIZE_MSEC, backends=self._backends, app_name='soundplay_2')
            stream = self._generator()
            next(stream)  # Generator must be started before handing it to miniaudio
            self._started_at = time.monotonic()
            self._device.start(stream)
        except miniaudio.MiniaudioError as err:
            self.close()
            raise AudioError(f'Local playback failed: {err}') from err

    @property
    def position_s(self) -> float:
        """Approximate playback position"""
        return min(self.duration_s, time.monotonic() - self._started_at) if self._started_at else 0.0

    @property
    def finished(self) -> bool:
        if self._device is None:
            return True
        if not self._all_sent.is_set():
            return False
        # Device requests data ahead of time (buffer plus one period), so the end is still playing
        return time.monotonic() >= self._all_sent_at + 2 * self.BUFFERSIZE_MSEC / 1000

    def wait(self) -> None:
        """Wait until playback is finished"""
        if not self._all_sent.wait(timeout=self.duration_s + 5):
            raise AudioError('Local playback timed out')
        while not self.finished:
            time.sleep(0.02)

    def close(self) -> None:
        """Stop playback (if still playing) and release audio device"""
        if self._device is not None:
            self._device.close()
            self._device = None


def play_data_locally(af: AudioFile, backends: Optional[list[miniaudio.Backend]] = None) -> None:
    """Given "data", play it on local machine, and wait until playback is done.

    Useful to be able to tell if the sound quality degradation is from the cheap speaker on the board,
    or from the compression algorithms.
    """
    player = Player(af, backends=backends)
    try:
        player.start()
        player.wait()
    finally:
        player.close()


# Recording format: mono, 16 bit. 48 kHz is native rate of most devices, and is exactly 6 * OUTPUT_RATE.
RECORD_RATE = 48000
RECORD_MAX_S = 300


@dataclasses.dataclass(frozen=True)
class CaptureDeviceInfo:
    """Audio input device. device_id of None means system default."""
    name: str
    device_id: object


def list_capture_devices(backends: Optional[list[miniaudio.Backend]] = None) -> list[CaptureDeviceInfo]:
    """Audio input devices, system default first"""
    result = [CaptureDeviceInfo(name='System default', device_id=None)]
    try:
        result += [CaptureDeviceInfo(name=dev['name'], device_id=dev['id'])
                   for dev in miniaudio.Devices(backends=backends).get_captures()]
    except miniaudio.MiniaudioError as err:
        logging.warning(f'Cannot list audio input devices: {err}')
    return result


class Recorder:
    """
    Record from audio input in background (mono, 16 bit, RECORD_RATE).
    Call start(), poll "duration_s" / "full" (e.g. from GUI timer), then stop() to get the data.
    """

    def __init__(self, device: Optional[CaptureDeviceInfo] = None,
                 backends: Optional[list[miniaudio.Backend]] = None, max_duration_s: Optional[float] = None) -> None:
        self._device_info = device
        self._backends = backends
        self._max_frames = int((RECORD_MAX_S if max_duration_s is None else max_duration_s) * RECORD_RATE)
        self._device: Optional[miniaudio.CaptureDevice] = None
        # Audio thread appends, GUI thread reads: protect with lock
        self._lock = threading.Lock()
        self._chunks: list[bytes] = []
        self._frames = 0

    def _generator(self) -> Generator[None, bytes | array.array[int], None]:
        while True:
            data = yield
            raw = data.tobytes() if isinstance(data, array.array) else bytes(data)
            with self._lock:
                room = (self._max_frames - self._frames) * 2
                if room > 0:
                    chunk = raw[:room]
                    self._chunks.append(chunk)
                    self._frames += len(chunk) // 2

    def start(self) -> None:
        name = self._device_info.name if self._device_info else 'System default'
        logging.info(f'Recording from {name!a} ({RECORD_RATE} Hz, 16 bit, mono)')
        try:
            self._device = miniaudio.CaptureDevice(
                input_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=RECORD_RATE,
                device_id=self._device_info.device_id if self._device_info else None,
                backends=self._backends, app_name='soundplay_2')
            stream = self._generator()
            next(stream)
            self._device.start(stream)
        except miniaudio.MiniaudioError as err:
            self._close_device()
            raise AudioError(f'Cannot start recording from {name!a}: {err}') from err

    @property
    def duration_s(self) -> float:
        with self._lock:
            return self._frames / RECORD_RATE

    @property
    def full(self) -> bool:
        """Maximum duration reached, nothing more is recorded"""
        with self._lock:
            return self._frames >= self._max_frames

    def _close_device(self) -> None:
        if self._device is not None:
            self._device.close()
            self._device = None

    def stop(self) -> bytes:
        """Stop recording, return recorded data (16-bit signed little-endian mono samples)"""
        self._close_device()
        with self._lock:
            data = b''.join(self._chunks)
        logging.info(f'Recorded {len(data) // 2 / RECORD_RATE:.2f}s')
        return data


def recordings_dir() -> str:
    """Directory where all recordings are kept (never cleaned up by this program)"""
    path = os.path.join(tempfile.gettempdir(), 'sp2_recordings')
    os.makedirs(path, exist_ok=True)
    return path


def save_recording(data: bytes, directory: Optional[str] = None) -> str:
    """Save 16-bit mono RECORD_RATE samples as WAV file named after current date and time; return its path"""
    directory = directory or recordings_dir()
    base = 'recording_' + datetime.datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
    path = os.path.join(directory, base + '.wav')
    counter = 2
    while os.path.exists(path):
        path = os.path.join(directory, f'{base}_{counter}.wav')
        counter += 1
    with wave.Wave_write(path) as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RECORD_RATE)
        w.writeframes(data)
    logging.info(f'Saved recording to {path!a}')
    return path


def _unwrapped_main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('name', nargs=1,
                        help='Input filename')
    parser.add_argument('-v', '--verbose', action='store_true',
                        help='Show more output')

    actgroup = parser.add_argument_group('Action').add_mutually_exclusive_group()
    actgroup.add_argument('--info', action='store_true',
                          help='Parse file, show info (default)')
    actgroup.add_argument('--play', action='store_true',
                          help='Test quality: play file on local PC')
    actgroup.add_argument('--to-raw', action='store_true',
                          help='Convert to raw format, output binary on stdout')

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s.%(msecs).3d [%(levelname).1s] %(name)s: %(message)s", datefmt="%T"
    )

    af = read_one_file(args.name[0])
    logging.info(f'Read: {af}')
    logging.debug(f'Repr: {af!a}')

    if args.play:
        play_data_locally(af)

    if args.to_raw:
        sys.stdout.buffer.write(af.data)


def main() -> None:
    try:
        _unwrapped_main()
    except AudioError as err:
        sys.exit(f'FATAL AudioError: {err}')
