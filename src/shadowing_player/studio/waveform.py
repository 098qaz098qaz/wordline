from __future__ import annotations

import logging
from pathlib import Path

import av
import numpy as np
from PySide6.QtCore import QThread, Signal


LOGGER = logging.getLogger(__name__)
SAMPLE_RATE = 8_000
SILENCE_DB = -54


def audio_envelope(path: Path, track: int, duration_ms: int, cancelled) -> tuple[float, ...]:
    """Summarize decoded PCM over the complete media clock, independently of playback."""
    sample_count = (duration_ms * SAMPLE_RATE + 999) // 1000
    if sample_count <= 0:
        return ()
    samples_per_bin = max(SAMPLE_RATE // 50, (sample_count + 23_999) // 24_000)
    bins = (sample_count + samples_per_bin - 1) // samples_per_bin
    energy = np.zeros(bins)
    counts = np.zeros(bins)
    with av.open(str(path)) as container:
        if not 0 <= track < len(container.streams.audio):
            return ()
        stream = container.streams.audio[track]
        origin = (container.start_time or 0) / av.time_base
        cursor = round((float(stream.start_time * stream.time_base) - origin) * SAMPLE_RATE) \
            if stream.start_time is not None else 0
        resampler = av.AudioResampler(format="fltp", rate=SAMPLE_RATE)

        def accumulate(frame):
            nonlocal cursor
            if frame.pts is not None and frame.time_base is not None:
                cursor = round((float(frame.pts * frame.time_base) - origin) * SAMPLE_RATE)
            begin, end = max(0, cursor), min(sample_count, cursor + frame.samples)
            if end > begin:
                pcm = frame.to_ndarray()[:, begin - cursor:end - cursor]
                power = np.mean(np.square(pcm), axis=0, dtype=np.float64)
                cuts = np.r_[begin, np.arange((begin // samples_per_bin + 1) * samples_per_bin,
                                              end, samples_per_bin), end]
                ids = cuts[:-1] // samples_per_bin
                energy[ids] += np.add.reduceat(power, cuts[:-1] - begin)
                counts[ids] += np.diff(cuts)
            cursor += frame.samples

        for frame in container.decode(stream):
            if cancelled():
                return ()
            for converted in resampler.resample(frame):
                accumulate(converted)
        for converted in resampler.resample(None):
            accumulate(converted)

    # Map RMS to a logarithmic scale so quiet speech is visible and silence stays empty.
    mean_power = energy / np.maximum(1, counts)
    db = 10 * np.log10(np.maximum(mean_power, 1e-12))
    return tuple(np.nan_to_num(np.clip((db - SILENCE_DB) / -SILENCE_DB, 0, 1)))


class WaveformJob(QThread):
    ready = Signal(object, tuple)

    def __init__(self, key, parent=None):
        super().__init__(parent)
        self.key = key

    def run(self) -> None:
        path, _, _, track, duration = self.key
        try:
            values = audio_envelope(path, track, duration, self.isInterruptionRequested)
        except (OSError, ValueError, av.FFmpegError):
            LOGGER.warning("Could not draw waveform for %s", path, exc_info=True)
            values = ()
        if not self.isInterruptionRequested():
            self.ready.emit(self.key, values)
