# Copyright (C) 2026 theamk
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
Unit tests for soundplay_2.audio: decoding, resampling and conversion to board format.

Run from uploader/ directory with "make tests".
"""

import array
import math
from pathlib import Path
import tempfile
import time
import unittest
import wave

import miniaudio

from soundplay_2 import audio
from soundplay_2.audio import AudioError, AudioFile, Compression


def tone(freq: float, rate: int, duration: float = 1.0, amplitude: float = 0.5) -> array.array:  # type: ignore[type-arg]
    return array.array('f', [amplitude * math.sin(2 * math.pi * freq * i / rate) for i in range(int(rate * duration))])


def rms_db(samples: 'array.array[float]', reference: float) -> float:
    """RMS level relative to the RMS of a sine with given amplitude, skipping edges"""
    middle = samples[len(samples) // 10:-len(samples) // 10]
    rms = math.sqrt(sum(x * x for x in middle) / len(middle))
    return 20 * math.log10(rms / (reference / math.sqrt(2)) + 1e-12)


def write_wav(path: Path, channels: list['array.array[float]'], rate: int, sampwidth: int = 2) -> None:
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(len(channels))
        w.setsampwidth(sampwidth)
        w.setframerate(rate)
        frames = []
        for frame in zip(*channels):
            for x in frame:
                if sampwidth == 1:
                    frames.append(max(0, min(255, round(128 + 127 * x))))
                else:
                    frames.append(max(-32768, min(32767, round(32767 * x))))
        if sampwidth == 1:
            w.writeframes(bytes(frames))
        else:
            w.writeframes(array.array('h', frames).tobytes())


class TestResample(unittest.TestCase):

    def test_passband_and_stopband(self) -> None:
        for rate in [44100, 48000, 22050, 16000, 11025]:
            for freq, expected in [(1000, 'pass'), (3000, 'pass'), (3500, 'pass'),
                                   (4300, 'stop'), (5000, 'stop'), (10000, 'stop')]:
                if freq >= rate / 2:
                    continue
                with self.subTest(rate=rate, freq=freq):
                    out = audio.resample(tone(freq, rate, duration=0.5), rate)
                    level = rms_db(out, 0.5)
                    if expected == 'pass':
                        self.assertGreater(level, -0.5)
                        self.assertLess(level, 0.5)
                    else:
                        # 8-bit output has ~48 dB of range, so this is inaudible
                        self.assertLess(level, -60)

    def test_length_and_alignment(self) -> None:
        """Output is not delayed: resampled tone matches tone generated directly at 8 kHz"""
        for rate in [44100, 48000, 16000]:
            with self.subTest(rate=rate):
                src = tone(440, rate, duration=0.5)
                out = audio.resample(src, rate)
                self.assertEqual(len(out), len(src) * 8000 // rate)
                expected = tone(440, 8000, duration=0.5)
                err = max(abs(a - b) for a, b in list(zip(out, expected))[400:-400])
                self.assertLess(err, 0.01)

    def test_same_rate(self) -> None:
        src = tone(440, 8000)
        self.assertEqual(audio.resample(src, 8000), src)

    def test_upsample(self) -> None:
        out = audio.resample(tone(1000, 4000), 4000)
        self.assertEqual(len(out), 8000)
        self.assertGreater(rms_db(out, 0.5), -0.5)

    def test_invalid_rate(self) -> None:
        with self.assertRaises(AudioError):
            audio.resample([0.0], 0)


class TestConvertSamples(unittest.TestCase):

    def test_normalized(self) -> None:
        for amplitude in [0.01, 0.5, 1.0]:
            with self.subTest(amplitude=amplitude):
                data = audio.convert_samples(tone(440, 44100, amplitude=amplitude), 44100)
                self.assertEqual(len(data), 8000)
                # -1 dB peak is 0.891 of full scale: 128 +- 114
                self.assertLessEqual(max(data), 128 + 115)
                self.assertGreaterEqual(min(data), 128 - 115)
                self.assertGreater(max(data), 128 + 110)
                self.assertLess(min(data), 128 - 110)

    def test_dc_removed(self) -> None:
        samples = array.array('f', [0.3 + x for x in tone(440, 16000, amplitude=0.2)])
        data = audio.convert_samples(samples, 16000)
        mean = sum(data[2000:]) / len(data[2000:])
        self.assertAlmostEqual(mean, 128, delta=1)

    def test_highs_reduced(self) -> None:
        """Gentle 4 kHz lowpass (same as sox "lowpass 4000") slightly attenuates high frequencies"""
        section = [audio._biquad('lowpass', 4000, 44100)]  # pylint: disable=protected-access
        low = audio._apply_biquads(tone(300, 44100), section)  # pylint: disable=protected-access
        high = audio._apply_biquads(tone(3500, 44100), section)  # pylint: disable=protected-access
        self.assertAlmostEqual(rms_db(low, 0.5), 0, delta=0.1)
        # 2-pole Butterworth: 1/sqrt(1 + (3500/4000)^4) is -2.0 dB
        self.assertAlmostEqual(rms_db(high, 0.5), -2.0, delta=0.3)

    def test_silence(self) -> None:
        self.assertEqual(audio.convert_samples(array.array('f', bytes(4 * 1000)), 8000), b'\x80' * 1000)
        self.assertEqual(audio.convert_samples(array.array('f'), 44100), b'')


class TestReadFile(unittest.TestCase):

    def setUp(self) -> None:
        tmpdir = tempfile.TemporaryDirectory(prefix='sp2test-')  # pylint: disable=consider-using-with
        self.addCleanup(tmpdir.cleanup)
        self.tmp = Path(tmpdir.name)

    def test_wav_formats(self) -> None:
        for rate, sampwidth, nchannels in [(44100, 2, 1), (44100, 2, 2), (48000, 1, 1), (22050, 2, 2),
                                           (8000, 2, 1), (11025, 1, 2)]:
            with self.subTest(rate=rate, sampwidth=sampwidth, nchannels=nchannels):
                path = self.tmp / f'tone-{rate}-{sampwidth}-{nchannels}.wav'
                write_wav(path, [tone(440, rate, duration=0.5)] * nchannels, rate, sampwidth)
                af = audio.read_one_file(str(path))
                self.assertEqual(af.name, path.name)
                self.assertEqual(af.compression, Compression.RAW8U)
                self.assertAlmostEqual(af.duration_s, 0.5, delta=0.01)
                # Normalized sine
                self.assertGreater(max(af.data), 128 + 110)
                self.assertLess(min(af.data), 128 - 110)

    def test_stereo_mixed_to_mono(self) -> None:
        path = self.tmp / 'stereo.wav'
        left = tone(440, 16000, amplitude=0.5)
        right = tone(1000, 16000, amplitude=0.5)
        write_wav(path, [left, right], 16000)
        samples, rate, format_name = audio.decode_audio(path.read_bytes())
        self.assertEqual((rate, format_name), (16000, 'WAV'))
        expected = [(a + b) / 2 for a, b in zip(left, right)]
        self.assertLess(max(abs(a - b) for a, b in zip(samples, expected)), 0.001)

    def test_file_with_non_ascii_name(self) -> None:
        path = self.tmp / 'café sound.wav'
        write_wav(path, [tone(440, 8000, duration=0.1)], 8000)
        self.assertEqual(audio.read_one_file(str(path)).name, 'café sound.wav')

    def test_written_by_miniaudio(self) -> None:
        """WAV written by miniaudio itself (32-bit float) can be read too"""
        path = self.tmp / 'float.wav'
        samples = tone(440, 22050, duration=0.25)
        sound = miniaudio.DecodedSoundFile('x', 1, 22050, miniaudio.SampleFormat.FLOAT32, samples)
        miniaudio.wav_write_file(str(path), sound)
        self.assertAlmostEqual(audio.read_one_file(str(path)).duration_s, 0.25, delta=0.01)

    def test_errors(self) -> None:
        not_audio = self.tmp / 'not-audio.mp3'
        not_audio.write_text('hello, this is not audio\n' * 10, encoding='utf-8')
        empty = self.tmp / 'empty.wav'
        empty.write_bytes(b'')
        truncated = self.tmp / 'truncated.wav'
        write_wav(truncated, [tone(440, 8000)], 8000)
        truncated.write_bytes(truncated.read_bytes()[:30])
        for path in [not_audio, empty, truncated]:
            with self.subTest(path.name):
                with self.assertRaises(AudioError) as ctx:
                    audio.read_one_file(str(path))
                self.assertIn('Could not convert input file', str(ctx.exception))
        with self.assertRaises(FileNotFoundError):
            audio.read_one_file(str(self.tmp / 'missing.wav'))

    def test_raw8u(self) -> None:
        path = self.tmp / 'data.raw8u'
        path.write_bytes(bytes(range(256)))
        af = audio.read_one_file(str(path))
        self.assertEqual((af.name, af.data), ('data', bytes(range(256))))
        # Empty raw file is not an error
        path.write_bytes(b'')
        self.assertEqual(audio.read_one_file(str(path)).data, b'')

    def test_sine(self) -> None:
        af = audio.read_one_file('sine:1000,0.5')
        self.assertEqual((af.name, len(af.data)), ('sine:1000,0.5', 4000))
        self.assertEqual((min(af.data), max(af.data)), (0, 255))


class TestPlayback(unittest.TestCase):

    def test_play_null_backend(self) -> None:
        """Playback (using "null" audio backend, so nothing is heard) returns after audio is played"""
        for size in [100, 9600]:
            with self.subTest(size=size):
                af = AudioFile(name='x', data=b'\x80' * size, compression=Compression.RAW8U)
                t0 = time.monotonic()
                audio.play_data_locally(af, backends=[miniaudio.Backend.NULL])
                elapsed = time.monotonic() - t0
                # Null device is paced in real time
                self.assertGreater(elapsed, af.duration_s)
                self.assertLess(elapsed, af.duration_s + 1.5)

    def test_play_empty(self) -> None:
        af = AudioFile(name='x', data=b'', compression=Compression.RAW8U)
        audio.play_data_locally(af, backends=[miniaudio.Backend.NULL])


if __name__ == '__main__':
    unittest.main()
