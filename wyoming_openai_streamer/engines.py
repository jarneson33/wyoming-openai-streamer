from __future__ import annotations

import os
from dataclasses import dataclass
from typing import AsyncGenerator, Optional, Tuple
from openai import OpenAI

@dataclass
class AudioFormat:
    rate: int      # Hz
    width: int     # bytes per sample (e.g., 2 for 16-bit)
    channels: int  # 1=mono, 2=stereo


# Formats the Wyoming protocol can carry: uncompressed PCM frames only
# (a WAV container from the provider is accepted and stripped). Compressed
# formats (mp3/opus/aac/flac) cannot be decoded here, so they are not offered.
SUPPORTED_RESPONSE_FORMATS = ("pcm", "wav")


def response_format_from_env() -> str:
    """Resolve OPENAI_TTS_RESPONSE_FORMAT (default: 'pcm')."""
    fmt = os.getenv("OPENAI_TTS_RESPONSE_FORMAT", "").strip().lower() or "pcm"
    if fmt not in SUPPORTED_RESPONSE_FORMATS:
        raise ValueError(
            f"OPENAI_TTS_RESPONSE_FORMAT must be one of "
            f"{' or '.join(SUPPORTED_RESPONSE_FORMATS)} (got '{fmt}'); the "
            f"Wyoming protocol can only carry uncompressed PCM audio."
        )
    return fmt


def _looks_like_wav(buf: bytes) -> bool:
    return len(buf) >= 12 and buf[0:4] == b"RIFF" and buf[8:12] == b"WAVE"


def _looks_like_compressed(buf: bytes) -> bool:
    """Detect MP3/Ogg/MP4/FLAC containers so we can fail loudly instead of
    playing a compressed bitstream as raw PCM samples (garbled audio)."""
    if buf[0:3] == b"ID3":
        return True
    if len(buf) >= 2 and buf[0] == 0xFF and (buf[1] & 0xE0) == 0xE0:
        return True  # MP3 frame sync (11 set bits)
    if buf[0:4] in (b"OggS", b"fLaC") or buf[4:8] == b"ftyp":
        return True
    return False


def _parse_wav_header(buf: bytes):
    """Walk RIFF chunks to locate fmt/data (a fixed 44-byte offset breaks on
    files with extra chunks like LIST/INFO).

    Returns (rate, width, channels, data_offset), or (None,) when more bytes
    are needed, or raises on a malformed WAV."""
    rate = width = channels = None
    pos = 12
    while pos + 8 <= len(buf):
        chunk_id = buf[pos : pos + 4]
        chunk_size = int.from_bytes(buf[pos + 4 : pos + 8], "little")
        if chunk_id == b"fmt ":
            if pos + 8 + 16 > len(buf):
                return (None,)
            channels = int.from_bytes(buf[pos + 10 : pos + 12], "little")
            rate = int.from_bytes(buf[pos + 12 : pos + 16], "little")
            bits = int.from_bytes(buf[pos + 22 : pos + 24], "little")
            width = (bits // 8) if bits else 2
        elif chunk_id == b"data":
            if rate is None:
                raise ValueError("WAV 'data' chunk found before 'fmt' chunk")
            return (rate, width, channels, pos + 8)
        pos += 8 + chunk_size + (chunk_size & 1)
    return (None,)


class BaseTTSEngine:
    """Uniform async streaming API for TTS engines.

    stream(text, voice_name, cli_args) -> async generator that yields:
      ('format', AudioFormat) exactly once, then
      ('chunk', bytes) one or more times with PCM frames.
    """
    async def stream(
        self, text: str, voice_name: str, cli_args
    ) -> AsyncGenerator[Tuple[str, object], None]:
        raise NotImplementedError


class OpenAITTSEngine(BaseTTSEngine):
    """Streams from an OpenAI-compatible /v1/audio/speech endpoint.

    Always requests an explicit response_format (default: raw pcm) instead of
    relying on the server default: e.g. lemonade defaults to mp3 for buffered
    requests, which would be played as raw PCM and sound garbled."""

    def __init__(self) -> None:
        self.default_model = "gpt-4o-mini-tts"

    def _parse_speed(self) -> Optional[float]:
        speed_raw = os.getenv("OPENAI_TTS_SPEED", "").strip()
        if not speed_raw:
            return None

        try:
            speed = float(speed_raw)
        except ValueError:
            return None

        # OpenAI speed range
        if speed < 0.25:
            return 0.25
        if speed > 4.0:
            return 4.0
        return speed

    def _create_client(self) -> OpenAI:
        api_key = os.getenv("OPENAI_API_KEY", "").strip()
        base_url = os.getenv("OPENAI_BASE_URL", "").strip()

        client_kwargs = {}
        if base_url:
            client_kwargs["base_url"] = base_url

        if api_key:
            client_kwargs["api_key"] = api_key
        elif base_url:
            # Some OpenAI-compatible local providers don't require a real key,
            # but the SDK expects a non-empty api_key value.
            client_kwargs["api_key"] = "not-needed"

        return OpenAI(**client_kwargs)

    def _parse_voice(self, voice_name: str) -> str:
        # Accept "en-US-openai-alloy" or plain "alloy"
        n = voice_name.strip()
        if "-openai-" in n.lower():
            return n.split("-openai-", 1)[1]
        return n

    async def stream(
        self, text: str, voice_name: str, cli_args
    ) -> AsyncGenerator[Tuple[str, object], None]:
        client = self._create_client()
        voice = self._parse_voice(voice_name)

        # Resolve model precedence: ENV > default
        model = os.getenv("OPENAI_TTS_MODEL") or self.default_model
        speed = self._parse_speed()
        response_format = response_format_from_env()

        # Container-sniffing state: the provider may still return WAV even when
        # pcm was requested; raw PCM is passed through untouched.
        header_done = False
        header_buf = b""

        # Fallbacks for raw pcm until a WAV header refines them
        sample_rate = 24000
        channels = 1
        width = 2

        # Start streaming
        request_kwargs = {
            "model": model,
            "voice": voice,
            "input": text,
            "response_format": response_format,
        }
        if speed is not None:
            request_kwargs["speed"] = speed

        with client.audio.speech.with_streaming_response.create(**request_kwargs) as resp:
            # We'll emit ('format', ...) once we know the real numbers
            for chunk in resp.iter_bytes():
                if not chunk:
                    continue

                if not header_done:
                    header_buf += chunk

                    if _looks_like_wav(header_buf):
                        parsed = _parse_wav_header(header_buf)
                        if parsed[0] is None:
                            continue  # need more bytes to find fmt/data
                        sample_rate, width, channels, data_off = (
                            parsed[0] or 24000,
                            parsed[1] or 2,
                            parsed[2] or 1,
                            parsed[3],
                        )
                        yield ("format", AudioFormat(rate=sample_rate, width=width, channels=channels))
                        payload = header_buf[data_off:]
                        if payload:
                            yield ("chunk", payload)
                    elif _looks_like_compressed(header_buf):
                        raise RuntimeError(
                            "TTS provider returned compressed audio "
                            f"(response_format='{response_format}' was "
                            "ignored or unsupported); the Wyoming protocol "
                            "requires uncompressed pcm or wav. Point the "
                            "add-on at a provider that supports "
                            "'response_format: pcm'."
                        )
                    else:
                        # Already raw PCM
                        yield ("format", AudioFormat(rate=sample_rate, width=width, channels=channels))
                        yield ("chunk", header_buf)

                    header_done = True
                    continue

                # After header all chunks are PCM
                yield ("chunk", chunk)

class EngineRegistry:
    def __init__(self) -> None:
        self._engines = {
            "openai": OpenAITTSEngine(),
        }

    def pick(self, voice_name: str) -> Tuple[str, BaseTTSEngine, str]:
        """Return (provider, engine, normalized_voice) based on voice_name."""
        v = (voice_name or "").strip().lower()
        return ("openai", self._engines["openai"], v)

ENGINE_REGISTRY = EngineRegistry()
