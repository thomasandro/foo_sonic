"""Bounded decoding and the MusiCNN audio front end."""

import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile
from urllib.error import URLError
from urllib.request import urlopen

import numpy as np


MODEL_URL = (
    "https://github.com/NeptuneHub/AudioMuse-AI/releases/download/"
    "v5.0.0-model/musicnn_embedding.onnx"
)
MODEL_SHA256 = "a48ad887950a557aefbb4dcddf58ad4802213ff5fc6fb51eda3507cd797bb9b0"
MODEL_LIMIT = 4 * 1024 * 1024
DIMENSIONS = 200
PIPELINE_ID = f"musicnn-v5-patches-v1:{MODEL_SHA256}"
SAMPLE_RATE = 16_000
CLIP_SECONDS = 9
AUDIBLE_PEAK = 1e-5
SILENCE_PEAK_DB = -140
FFT_SIZE = 512
HOP = 256
PATCH_FRAMES = 187
MEL_BANDS = 96


class TrackError(Exception):
    """A file could not yield an embedding."""


class SilentTrack(TrackError):
    """A complete decode confirmed silence on every channel."""


def model_bytes(path: Path) -> bytes:
    try:
        with path.open("rb") as stream:
            data = stream.read(MODEL_LIMIT + 1)
    except FileNotFoundError as exc:
        raise ValueError(f"Model missing at {path}. Run 'python -m foo_sonic model'.") from exc
    if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise ValueError(f"Unexpected SHA-256 for model at {path}.")
    return data


def download_model(path: Path) -> None:
    if path.exists():
        model_bytes(path)
        return
    try:
        with urlopen(MODEL_URL, timeout=30) as response:
            data = response.read(MODEL_LIMIT + 1)
    except (URLError, TimeoutError) as exc:
        raise ValueError(f"Model download failed: {exc}") from exc
    if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise ValueError("Downloaded model does not match the published SHA-256.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        temporary.write_bytes(data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def run_decoder(args: list[str], *, stderr=False) -> bytes:
    try:
        result = subprocess.run(
            args, capture_output=True, timeout=60, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise TrackError("Decoder timed out after 60 seconds.") from exc
    except subprocess.CalledProcessError as exc:
        message = exc.stderr.decode("utf-8", "replace").strip()
        raise TrackError(message[-1000:] or f"Decoder exited with code {exc.returncode}.") from exc
    return result.stderr if stderr else result.stdout


def clip_ranges(duration: float | None) -> list[tuple[float, int]]:
    if duration is None or duration <= 3 * CLIP_SECONDS:
        return [(0, 3 * CLIP_SECONDS)]
    return [(max(0, duration * fraction - CLIP_SECONDS / 2), CLIP_SECONDS)
            for fraction in (0.20, 0.50, 0.80)]


def duration_from_probe(details: dict) -> float | None:
    for item in [*details.get("streams", []), details.get("format", {})]:
        try:
            duration = float(item.get("duration", "nan"))
        except (ValueError, TypeError):
            continue
        if math.isfinite(duration) and duration > 0:
            return duration
    return None


def decoder_binary(name: str) -> str | None:
    root = Path(__file__).resolve().parent.parent
    bundled = root / "ffmpeg" / "bin" / f"{name}.exe"
    if (root / "python" / "pythonw.exe").is_file():
        return str(bundled) if bundled.is_file() else None
    return shutil.which(name)


def read_pcm(command: list[str], channels=1) -> np.ndarray:
    decoded = run_decoder([
        *command, "-ac", str(channels), "-ar", str(SAMPLE_RATE), "-f", "f32le", "pipe:1",
    ])
    return np.frombuffer(decoded, dtype="<f4")


def strongest_channel(clips: list[np.ndarray], channels: int) -> list[np.ndarray]:
    # Keep one channel across the excerpts so their sound is comparable.
    frames = [clip.reshape(-1, channels) for clip in clips]
    energy = sum((np.einsum("ij,ij->j", clip, clip, dtype=np.float64) for clip in frames),
                 np.zeros(channels))
    channel = np.argmax(np.where(np.isfinite(energy), energy, -np.inf))
    return [clip[:, channel].copy() for clip in frames]


class Decoder:
    def __init__(self) -> None:
        self.ffmpeg = decoder_binary("ffmpeg")
        self.ffprobe = decoder_binary("ffprobe")
        if not self.ffmpeg or not self.ffprobe:
            raise ValueError("FFmpeg and FFprobe must be available on PATH.")

    def probe(self, path: Path, input_options: list[str]) -> dict:
        return json.loads(run_decoder([
            self.ffprobe, "-v", "error", "-protocol_whitelist", "file,pipe",
            "-select_streams", "a:0", "-show_entries", "stream=duration,channels:format=duration",
            "-of", "json", *input_options, str(path),
        ]))

    def clips(self, path: Path) -> list[np.ndarray]:
        try:
            return self._decode_clips(path)
        except SilentTrack:
            raise
        except TrackError as automatic_error:
            if path.suffix.lower() != ".mp3":
                raise
            try:
                return self._decode_clips(path, force_mp3=True)
            except SilentTrack:
                raise
            except TrackError as forced_error:
                raise TrackError(
                    f"Automatic input format: {automatic_error}\n"
                    f"Forced MP3 input format: {forced_error}"
                ) from forced_error

    def _decode_clips(self, path: Path, *, force_mp3: bool = False) -> list[np.ndarray]:
        input_options = ["-f", "mp3"] if force_mp3 else []
        details = self.probe(path, input_options)
        ranges = clip_ranges(duration_from_probe(details))
        commands = [
            [
                self.ffmpeg, "-hide_banner", "-v", "error", "-nostdin",
                "-protocol_whitelist", "file,pipe", "-ss", f"{start:.6f}",
                "-threads", "1", *input_options, "-i", str(path), "-map", "0:a:0", "-t", str(length),
            ]
            for start, length in ranges
        ]
        clips = [read_pcm(command) for command in commands]
        if not any(clip.size for clip in clips):
            raise TrackError("Decoder produced no audio samples.")
        if audible_clips(clips):
            return clips
        if self.is_silent(path, input_options):
            raise SilentTrack("Silent on all channels throughout the track.")
        channels = (details.get("streams") or [{}])[0].get("channels", 0)
        if 1 < channels <= 32:
            return strongest_channel([read_pcm(command, channels) for command in commands], channels)
        return clips

    def is_silent(self, path: Path, input_options: list[str]) -> bool:
        # Measure the original channels through EOF, including gaps between excerpts.
        stats = run_decoder([
            self.ffmpeg, "-hide_banner", "-nostats", "-v", "info", "-xerror", "-nostdin",
            "-protocol_whitelist", "file,pipe", "-threads", "1", *input_options, "-i", str(path),
            "-map", "0:a:0", "-af",
            "aformat=sample_fmts=flt,"
            "astats=measure_perchannel=none:measure_overall=Peak_level+Number_of_samples+Number_of_NaNs+Number_of_Infs",
            "-f", "null", "-",
        ], stderr=True).decode("utf-8", "replace")
        values = dict(re.findall(r"\[Parsed_astats_\d+ @ [^\]]+\] ([^:\r\n]+): (\S+)", stats))
        try:
            return (float(values["Number of samples"]) > 0
                    and float(values["Number of NaNs"]) == float(values["Number of Infs"]) == 0
                    and float(values["Peak level dB"]) <= SILENCE_PEAK_DB)
        except (KeyError, ValueError):
            return False


def audible_clips(clips: list[np.ndarray]) -> list[np.ndarray]:
    return [pcm for pcm in clips if pcm.size and np.isfinite(pcm).all()
            and np.max(np.abs(pcm)) > AUDIBLE_PEAK]


def mel_filterbank() -> np.ndarray:
    """Build area-normalized Slaney triangles for a 16 kHz power spectrum."""
    linear_step = 200 / 3
    log_step = np.log(6.4) / 27
    highest_mel = 15 + np.log((SAMPLE_RATE / 2) / 1000) / log_step
    mel = np.linspace(0, highest_mel, MEL_BANDS + 2)
    edges = np.where(mel < 15, mel * linear_step, 1000 * np.exp((mel - 15) * log_step))
    frequencies = np.fft.rfftfreq(FFT_SIZE, 1 / SAMPLE_RATE)
    widths = np.diff(edges)
    rising = (frequencies - edges[:-2, None]) / widths[:-1, None]
    falling = (edges[2:, None] - frequencies) / widths[1:, None]
    triangles = np.maximum(0, np.minimum(rising, falling))
    return (triangles * (2 / (edges[2:] - edges[:-2]))[:, None]).T.astype(np.float32)


HANN = np.hanning(FFT_SIZE + 1)[:-1].astype(np.float32)
MEL_FILTERS = mel_filterbank()


def log_mel_patches(pcm: np.ndarray) -> np.ndarray:
    min_samples = (PATCH_FRAMES - 1) * HOP
    pcm = np.pad(pcm, (FFT_SIZE // 2, FFT_SIZE // 2 + max(0, min_samples - pcm.size)))
    frames = np.lib.stride_tricks.sliding_window_view(pcm, FFT_SIZE)[::HOP]
    spectrum = np.fft.rfft(frames * HANN)
    power = np.square(spectrum.real) + np.square(spectrum.imag)
    mel = np.einsum("ij,jk->ik", power, MEL_FILTERS)
    log_mel = np.log10(1 + 10_000 * mel)
    full_patches = len(log_mel) // PATCH_FRAMES
    return log_mel[:full_patches * PATCH_FRAMES].reshape(-1, PATCH_FRAMES, MEL_BANDS)


class Embedder:
    def __init__(self, path: Path, *, fallback=None) -> None:
        import onnxruntime as ort

        data = model_bytes(path)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(data, sess_options=options, providers=["CPUExecutionProvider"])
        inputs = self.session.get_inputs()
        if len(inputs) != 1 or inputs[0].shape[1:] != [PATCH_FRAMES, MEL_BANDS]:
            raise ValueError(f"Unexpected MusiCNN input: {[item.shape for item in inputs]}")
        self.input_name = inputs[0].name
        self.decoder = Decoder()
        self.fallback = fallback

    def embed(self, path: Path) -> np.ndarray:
        native = False
        try:
            clips = audible_clips(self.decoder.clips(path))
            if not clips:
                raise TrackError("No audible audio was found in the FFmpeg excerpts.")
        except SilentTrack:
            raise
        except (TrackError, OSError) as primary_error:
            if self.fallback is None:
                raise
            try:
                clips = audible_clips(self.fallback.clips(path, self.decoder.ffmpeg))
                if not clips:
                    raise TrackError("No audible mono audio was decoded.")
            except SilentTrack:
                raise
            except (TrackError, OSError) as fallback_error:
                raise TrackError(f"FFmpeg: {primary_error}\nfoobar2000: {fallback_error}") from fallback_error
            native = True
        patches = [log_mel_patches(pcm) for pcm in clips]
        batch = np.concatenate(patches).astype(np.float32, copy=False)
        output, = self.session.run(None, {self.input_name: batch})
        if output.shape != (len(batch), DIMENSIONS):
            raise ValueError(f"Unexpected MusiCNN output: {output.shape}")
        vector = output.mean(axis=0)
        norm = np.linalg.norm(vector)
        if not np.isfinite(norm) or norm <= 0:
            raise TrackError("MusiCNN returned an invalid vector.")
        if native:
            print(f"Recovered with foobar2000 decoder: {path}", file=sys.stderr, flush=True)
        return vector / norm
