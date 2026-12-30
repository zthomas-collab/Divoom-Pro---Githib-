"""Microphone, speech to text, and text to speech. Heavy libraries load on first use."""
import asyncio
import io
import re
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RATE = 16000  # what Whisper expects
MAX_SECONDS = 60
FIRST_SOUND = 5  # seconds a Bluetooth microphone may take to come alive
AUTO = ""  # setting value: prefer the Ditoo, else the Windows default
MODEL_REPO = "Systran/faster-whisper-small.en"
MODEL_FILES = ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"]


class VoiceError(Exception):
    """A problem worded for the person using the app."""


# ---- text ----
def plain(text):
    """Markdown reduced to something a voice can read."""
    text = re.sub(r"```.*?(```|\Z)", " ", text, flags=re.S)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^\s*(#+|[-*+]|\d+\.|>)\s+", "", text, flags=re.M)
    text = re.sub(r"^\s*\|.*$", " ", text, flags=re.M)
    text = re.sub(r"[*`]|~~", "", text)
    return re.sub(r"\s+", " ", text).strip()


def split_reply(text):
    """(what to show, what to say). Claude is asked to end with a 'SPOKEN:' line."""
    found = list(re.finditer(r"^[ \t*]*SPOKEN:[ \t*]*(.*)\Z", text, flags=re.M | re.S))
    if found:
        shown, spoken = text[:found[-1].start()].strip(), plain(found[-1][1])
        if spoken:
            return shown or spoken, spoken[:600]
        text = shown
    sentences = re.split(r"(?<=[.!?])\s+", plain(text))
    return text.strip(), " ".join(sentences[:2])[:400]


def pick(names, wanted):
    """The device to use: the chosen one, else the Ditoo, else None for the Windows default."""
    if wanted:
        if wanted not in names:
            raise VoiceError(f"{wanted} isn't connected. Reconnect it or choose another device.")
        return wanted
    return next((n for n in names if "ditoo" in n.lower()), None)


# ---- audio ----
class Audio:
    """All PortAudio calls run on one thread, because WASAPI ties streams to the thread that opened them."""

    def __init__(self):
        self._thread = ThreadPoolExecutor(1, "audio")
        self._sd = None
        self._recording = self._playing = None
        self._chunks = []
        self.level = 0.0

    async def _on_thread(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self._thread, fn, *args)

    def _load(self, refresh=False):
        if self._sd is None:
            import sounddevice
            self._sd = sounddevice
        elif refresh and not self._recording and not self._playing:
            # PortAudio lists devices once, at start; this is the only way to notice new ones
            self._sd._terminate()
            self._sd._initialize()
        return self._sd

    def _table(self, refresh=False):
        """{"input": {name: index}, "output": {...}}, from WASAPI alone so each device is listed once."""
        sd = self._load(refresh)
        api = next((n for n, a in enumerate(sd.query_hostapis()) if "WASAPI" in a["name"]), None)
        table = {"input": {}, "output": {}}
        for index, d in enumerate(sd.query_devices()):
            if api is None or d["hostapi"] == api:
                for kind in table:
                    if d[f"max_{kind}_channels"]:
                        table[kind].setdefault(d["name"], index)
        return table

    def _open(self, kind, wanted, **options):
        table = self._table(refresh=True)[kind]
        if not table:
            raise VoiceError("Windows has no microphone connected." if kind == "input"
                             else "Windows has no speaker connected.")
        name = pick(list(table), wanted)
        sd = self._sd
        if name is None:
            api = next((a for a in sd.query_hostapis() if "WASAPI" in a["name"]), None)
            index = api[f"default_{kind}_device"] if api else sd.default.device[kind == "output"]
            if index < 0:
                index = next(iter(table.values()))
        else:
            index = table[name]
        extra = None
        if "WASAPI" in sd.query_hostapis(sd.query_devices(index)["hostapi"])["name"]:
            extra = sd.WasapiSettings(auto_convert=True)  # let Windows match the device's own rate
        cls = sd.InputStream if kind == "input" else sd.OutputStream
        try:
            stream = cls(device=index, channels=1, dtype="float32", extra_settings=extra, **options)
            stream.start()
        except sd.PortAudioError as e:
            what = "microphone" if kind == "input" else "speaker"
            raise VoiceError(f"Couldn't open the {what} ({sd.query_devices(index)['name']}). "
                             "Check it's connected and that Windows lets desktop apps use it.") from e
        return stream

    async def devices(self):
        table = await self._on_thread(self._table, True)
        return {kind: list(names) for kind, names in table.items()}

    async def start_recording(self, wanted):
        """Returns once sound is arriving; whatever is said before that is lost."""
        def start():
            self._close("_recording")
            self._chunks = chunks = []

            def heard(data, _frames, _time, _status):
                if len(chunks) * len(data) < MAX_SECONDS * RATE:
                    chunks.append(data[:, 0].copy())
                self.level = min(1.0, float(abs(data).max()))
            self._recording = self._open("input", wanted, samplerate=RATE, blocksize=RATE // 20, callback=heard)
        await self._on_thread(start)
        give_up = time.monotonic() + FIRST_SOUND
        while not self._chunks:
            if time.monotonic() > give_up:
                await self.stop_recording()
                raise VoiceError("The microphone opened but sent no sound. Reconnect it, or choose another one.")
            await asyncio.sleep(0.02)

    async def stop_recording(self):
        def stop():
            import numpy
            self._close("_recording")
            self.level = 0.0
            chunks, self._chunks = self._chunks, []
            return numpy.concatenate(chunks) if chunks else numpy.zeros(0, "float32")
        return await self._on_thread(stop)

    def so_far(self):
        """What has been recorded up to now."""
        import numpy
        chunks = list(self._chunks)
        return numpy.concatenate(chunks) if chunks else numpy.zeros(0, "float32")

    async def play(self, samples, rate, wanted):
        """Play to the end, or until stop_playing()."""
        import numpy
        # Bluetooth speakers swallow the start while they switch out of call mode
        samples = numpy.concatenate([numpy.zeros(int(rate * 0.4), "float32"), samples])
        done = threading.Event()
        at = 0

        def more(out, frames, _time, _status):
            nonlocal at
            part = samples[at:at + frames]
            out[:len(part), 0] = part
            out[len(part):] = 0
            at += frames
            if at >= len(samples) + rate // 4:  # let the tail leave the device's buffer
                done.set()

        def start():
            self._close("_playing")
            self._playing = self._open("output", wanted, samplerate=rate, callback=more)
            return self._playing
        stream = await self._on_thread(start)
        try:
            limit = len(samples) / rate + 5  # a device that vanishes never calls back
            while limit > 0 and not done.is_set() and self._playing is stream:
                await asyncio.sleep(0.05)
                limit -= 0.05
            if limit <= 0:
                raise VoiceError("The speaker stopped responding.")
        finally:
            if self._playing is stream:
                await self.stop_playing()

    async def stop_playing(self):
        await self._on_thread(self._close, "_playing")

    def _close(self, which):
        stream = getattr(self, which)
        setattr(self, which, None)
        if stream:
            stream.close(ignore_errors=True)


# ---- speech to text ----
class Transcriber:
    def __init__(self, folder):
        self.folder = Path(folder)
        self._done = self.folder / "complete"
        self._model = None
        self._lock = threading.Lock()

    @property
    def ready(self):
        return self._done.exists()

    def download(self):
        from huggingface_hub import snapshot_download
        try:
            snapshot_download(MODEL_REPO, local_dir=self.folder, allow_patterns=MODEL_FILES)
        except Exception as e:
            raise VoiceError("The speech model didn't finish downloading. Check your internet connection "
                             "and try again; it picks up where it stopped.") from e
        self._done.touch()

    def _load(self):
        if self._model is None:
            from faster_whisper import WhisperModel
            self._model = WhisperModel(str(self.folder), device="cpu", compute_type="int8")

    def warm(self):
        """Load the model ahead of the first use, which otherwise waits for it."""
        with self._lock:
            self._load()

    def transcribe(self, samples):
        with self._lock:
            self._load()
            parts, _ = self._model.transcribe(samples, language="en", beam_size=5, vad_filter=True,
                                              condition_on_previous_text=False)
            return " ".join(p.text.strip() for p in parts).strip()


def speech_end(samples):
    """Seconds from the start to the end of the last speech, or None if nobody has spoken."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    parts = get_speech_timestamps(samples, VadOptions(min_speech_duration_ms=200, min_silence_duration_ms=300,
                                                      speech_pad_ms=0))
    return parts[-1]["end"] / RATE if parts else None


# ---- text to speech ----
def wav_samples(data):
    import numpy
    with wave.open(io.BytesIO(data)) as w:
        if w.getsampwidth() != 2:
            raise VoiceError("Windows returned speech in an unexpected format.")
        samples = numpy.frombuffer(w.readframes(w.getnframes()), "<i2").astype("float32") / 32768
        return samples.reshape(-1, w.getnchannels()).mean(axis=1), w.getframerate()


async def synthesize(text):
    """(samples, rate) spoken by the default Windows voice."""
    from winrt.windows.media.speechsynthesis import SpeechSynthesizer
    from winrt.windows.storage.streams import DataReader
    synth = SpeechSynthesizer()
    try:
        stream = await synth.synthesize_text_to_stream_async(text)
        reader = DataReader(stream.get_input_stream_at(0))
        await reader.load_async(stream.size)
        data = bytearray(stream.size)
        reader.read_bytes(data)
        reader.close()
        stream.close()
    finally:
        synth.close()
    return wav_samples(bytes(data))
