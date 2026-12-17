---
name: add-provider
description: Use when adding an STT, TTS, LLM, embedding, or catalog provider adapter.
---
1. Implement the ABC in `gateway/interface.py`, `providers/catalog/interface.py`, `providers/embeddings/interface.py`, `providers/stt/interface.py`, or `providers/tts/interface.py`.
2. Read API keys exclusively from `core/config.py` (`Settings`). Never read `os.environ` directly.
3. Register the provider in the fallback chain / factory and add quota/429 handling plus retry caps with jitter.
4. Add contract tests using mocked HTTP/recorded cassettes in `tests/unit/`.
