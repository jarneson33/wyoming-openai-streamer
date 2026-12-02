# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.2] - 2026-12-02
### Added
- New `openai_response_format` add-on option (`pcm` default, or `wav`): the streamer now always sends an explicit `response_format` instead of relying on the provider default. Providers that default to compressed audio (e.g. Lemonade returns mp3 for buffered requests) previously produced garbled speech.
- Loud failure when a provider returns compressed audio (mp3/opus/aac/flac) instead of failing silently as garbled noise.

### Fixed
- WAV headers with extra RIFF chunks (LIST/INFO) are parsed correctly (chunk walk instead of fixed 44-byte offset).
- Wyoming `AudioChunk` events now carry the sample rate/width/channels announced by the engine instead of a hardcoded 22050 Hz fallback.

### Dependencies
- `regex` 2026.7.19 → 2026.9.29, `sentence-stream` 1.3.0 → 1.4.0 (cherry-picked from dependabot PR #9).

## [0.1.1] - 2026-09-08
### Added
- Home Assistant add-on packaging and metadata for Wyoming OpenAI Streamer.
- Streaming support for OpenAI-compatible TTS integration via Wyoming protocol.

### Changed
- Refactored project focus from cloud-only to local OpenAI-compatible streaming providers.

### Notes
- Initial tracked release in this changelog.
