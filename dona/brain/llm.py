"""Fast streaming LLM backends (MLX local on Apple Silicon & OpenAI-compatible remote)."""

from __future__ import annotations

import importlib.util
import json
import logging
import platform
import re
import sys
from abc import ABC, abstractmethod
from typing import Callable, Iterable, Iterator, Optional

from dona.mlx_worker import run_in_mlx_thread, stream_in_mlx_thread

logger = logging.getLogger(__name__)

_MOOD_TAG_RE = re.compile(r"\[\s*MOOD\s*:\s*([a-zA-Z]+)\s*\]", re.IGNORECASE)
_LEAKED_BRACKET_RE = re.compile(
    r"\[(?:\s*(?:calm|worried|anxious|scolding|concerned|happy|sad|angry|sighs?|laughs?|tilts?[^\]\n]{0,40}))\s*\]",
    re.IGNORECASE,
)
_LEAKED_PAREN_RE = re.compile(
    r"\((?:\s*(?:calm|worried|anxious|scolding|concerned|sighs?|laughs?|chuckles?|tilts?[^\)\n]{0,40}))\s*\)",
    re.IGNORECASE,
)
_LEAKED_ASTERISK_RE = re.compile(r"\*{1,2}([^*\n]{1,50})\*{1,2}")
_LEADING_META_RE = re.compile(
    r"^\s*(?:mood\s*:\s*(?:calm|worried|anxious|scolding)\b[\s,:.-]*|dona\s*:\s*)",
    re.IGNORECASE,
)
_VALID_MOODS = ("calm", "worried", "anxious", "scolding")
_ABBREV_ENDINGS = ("mr.", "mrs.", "ms.", "dr.", "prof.", "st.", "e.g.", "i.e.", "vs.")


def sanitize_for_speech(text: str, on_mood: Optional[Callable[[str], None]] = None) -> str:
    """Remove [MOOD:xxx] tags and any leaked stage directions so TTS never reads them."""
    def _extract_mood(match: re.Match[str]) -> str:
        mood = match.group(1).strip().lower()
        if on_mood is not None and mood in _VALID_MOODS:
            on_mood(mood)
        return " "

    cleaned = _MOOD_TAG_RE.sub(_extract_mood, text)
    cleaned = _LEAKED_BRACKET_RE.sub(" ", cleaned)
    cleaned = _LEAKED_PAREN_RE.sub(" ", cleaned)
    # Strip stage directions in asterisks like *sighs* or *worried*, keep plain words if bolded
    def _strip_asterisk(m: re.Match[str]) -> str:
        inner = m.group(1).strip()
        if inner.lower() in _VALID_MOODS or any(
            w in inner.lower() for w in ("sigh", "tilt", "lean", "frown", "gasp", "nod", "smile", "worry")
        ):
            return " "
        return inner

    cleaned = _LEAKED_ASTERISK_RE.sub(_strip_asterisk, cleaned)
    cleaned = _LEADING_META_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _find_sentence_boundary(buf: str, max_clause_len: int = 150) -> int:
    """Return index right after a speakable sentence boundary, or -1 if incomplete."""
    i = 0
    n = len(buf)
    while i < n:
        ch = buf[i]
        if ch in ".!?":
            # Skip consecutive punctuation like "..." or "?!"
            j = i + 1
            while j < n and buf[j] in ".!?":
                j += 1
            # Don't split decimal numbers like 23.4
            if ch == "." and i > 0 and buf[i - 1].isdigit() and j < n and buf[j].isdigit():
                i = j
                continue
            # Require whitespace after punctuation (or end-checked by caller)
            if j < n and buf[j].isspace():
                prefix = buf[:j].strip().lower()
                if ch == "." and any(prefix.endswith(abbr) for abbr in _ABBREV_ENDINGS):
                    i = j
                    continue
                return j
            i = j
            continue
        i += 1

    if len(buf) >= max_clause_len:
        for sep in ("; ", ", "):
            pos = buf.rfind(sep, 40, max_clause_len)
            if pos != -1:
                return pos + 1
    return -1


def parse_mood_and_stream_sentences(
    token_iter: Iterable[str],
    on_mood: Optional[Callable[[str], None]] = None,
) -> Iterator[str]:
    """Strip <think> blocks, extract [MOOD:xxx], sanitize stage cues, and yield spoken sentences."""
    in_think = False
    think_buf = ""
    mood_resolved = False
    mood_buf = ""
    sentence_buf = ""

    def _emit_clean(raw_piece: str) -> Optional[str]:
        cleaned = sanitize_for_speech(raw_piece, on_mood=on_mood)
        if cleaned and any(c.isalnum() for c in cleaned):
            return cleaned
        return None

    def _feed_clean(chunk: str) -> Iterator[str]:
        nonlocal mood_resolved, mood_buf, sentence_buf
        if not chunk:
            return

        if not mood_resolved:
            mood_buf += chunk
            stripped = mood_buf.lstrip()
            if stripped.startswith("["):
                if "]" not in stripped and len(stripped) < 28:
                    return
                m = _MOOD_TAG_RE.match(stripped)
                if m:
                    mood = m.group(1).lower()
                    if on_mood is not None and mood in _VALID_MOODS:
                        on_mood(mood)
                    remainder = stripped[m.end() :]
                else:
                    remainder = mood_buf
                mood_resolved = True
                mood_buf = ""
                sentence_buf += remainder
            elif len(stripped) > 0:
                mood_resolved = True
                sentence_buf += mood_buf
                mood_buf = ""
        else:
            sentence_buf += chunk

        while True:
            # If a bracketed tag is mid-stream, wait until ']' arrives before splitting
            last_open = sentence_buf.rfind("[")
            if last_open != -1 and "]" not in sentence_buf[last_open:] and len(sentence_buf) - last_open < 28:
                break
            cut = _find_sentence_boundary(sentence_buf)
            if cut == -1:
                break
            piece = sentence_buf[:cut].strip()
            sentence_buf = sentence_buf[cut:].lstrip()
            emitted = _emit_clean(piece)
            if emitted:
                yield emitted

    for raw_tok in token_iter:
        if not raw_tok:
            continue
        think_buf += raw_tok

        while think_buf:
            if in_think:
                end_idx = think_buf.find("</think>")
                if end_idx == -1:
                    if len(think_buf) > 16:
                        think_buf = think_buf[-16:]
                    break
                think_buf = think_buf[end_idx + len("</think>") :]
                in_think = False
            else:
                start_idx = think_buf.find("<think>")
                if start_idx == -1:
                    safe_len = max(0, len(think_buf) - 7)
                    if safe_len > 0:
                        yield from _feed_clean(think_buf[:safe_len])
                        think_buf = think_buf[safe_len:]
                    break
                if start_idx > 0:
                    yield from _feed_clean(think_buf[:start_idx])
                think_buf = think_buf[start_idx + len("<think>") :]
                in_think = True

    if not in_think and think_buf:
        yield from _feed_clean(think_buf)

    leftover = (mood_buf + sentence_buf).strip()
    if leftover:
        emitted = _emit_clean(leftover)
        if emitted:
            yield emitted


class LLMBackend(ABC):
    """Abstract chat LLM supporting streaming sentence generation."""

    def __init__(self, max_history_turns: int = 10) -> None:
        self.history: list[dict[str, str]] = []
        self.max_history_turns = max_history_turns

    def record_turn(self, user_text: str, assistant_text: str) -> None:
        self.history.append({"role": "user", "content": user_text})
        self.history.append({"role": "assistant", "content": assistant_text})
        max_msgs = self.max_history_turns * 2
        if len(self.history) > max_msgs:
            self.history = self.history[-max_msgs:]

    def record_proactive(self, assistant_text: str) -> None:
        """Store a proactive sensor/schedule alert so follow-up replies stay coherent."""
        self.record_turn("[Proactive sensor/schedule alert triggered]", assistant_text)

    def clear_history(self) -> None:
        """Forget all prior conversation turns while preserving persona/context."""
        self.history.clear()

    def get_history(self) -> list[dict[str, str]]:
        return [dict(item) for item in self.history]

    def build_messages(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        include_history: bool = True,
    ) -> list[dict[str, str]]:
        if not include_history:
            return [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}]
        return [{"role": "system", "content": system_prompt}, *self.history, {"role": "user", "content": user_prompt}]

    @abstractmethod
    def warmup(self) -> None:
        """Load weights or verify server connectivity."""

    @abstractmethod
    def stream_tokens(self, messages: list[dict[str, str]]) -> Iterator[str]:
        """Yield raw text tokens for the given chat messages."""


class MLXLocalLLM(LLMBackend):
    """Ultra-fast local MLX inference on Apple Silicon macOS."""

    def __init__(
        self,
        model_repo: str = "mlx-community/Qwen3-4B-4bit",
        max_tokens: int = 180,
        temperature: float = 0.75,
    ) -> None:
        super().__init__()
        self.model_repo = model_repo
        self.max_tokens = max_tokens
        self.temperature = temperature
        self._model = None
        self._tokenizer = None

    def _ensure_loaded_on_mlx_thread(self) -> None:
        if self._model is None:
            from mlx_lm import load

            logger.info("Loading MLX LLM (%s)...", self.model_repo)
            self._model, self._tokenizer = load(self.model_repo)

    def _ensure_loaded(self) -> None:
        run_in_mlx_thread(self._ensure_loaded_on_mlx_thread)

    def _warmup_impl(self) -> None:
        self._ensure_loaded_on_mlx_thread()
        list(
            self._stream_tokens_impl(
                [
                    {"role": "system", "content": "Reply with OK."},
                    {"role": "user", "content": "Hi"},
                ]
            )
        )
        logger.info("MLX LLM warmed up (%s).", self.model_repo)

    def warmup(self) -> None:
        run_in_mlx_thread(self._warmup_impl)

    def _format_prompt(self, messages: list[dict[str, str]]) -> str:
        assert self._tokenizer is not None
        if getattr(self._tokenizer, "chat_template", None) is None:
            return "\n".join(f"{m['role']}: {m['content']}" for m in messages) + "\nassistant:"
        try:
            return self._tokenizer.apply_chat_template(
                messages,
                add_generation_prompt=True,
                tokenize=False,
                enable_thinking=False,
            )
        except TypeError:
            return self._tokenizer.apply_chat_template(
                messages,
                add_generation_prompt=True,
                tokenize=False,
            )

    def _stream_tokens_impl(self, messages: list[dict[str, str]]) -> Iterator[str]:
        from mlx_lm import stream_generate
        from mlx_lm.sample_utils import make_logits_processors, make_sampler

        self._ensure_loaded_on_mlx_thread()
        prompt = self._format_prompt(messages)
        sampler = make_sampler(temp=self.temperature, top_p=0.92)
        logits_processors = make_logits_processors(
            repetition_penalty=1.12,
            repetition_context_size=128,
        )
        for resp in stream_generate(
            model=self._model,
            tokenizer=self._tokenizer,
            prompt=prompt,
            max_tokens=self.max_tokens,
            sampler=sampler,
            logits_processors=logits_processors,
        ):
            if resp.text:
                yield resp.text

    def stream_tokens(self, messages: list[dict[str, str]]) -> Iterator[str]:
        yield from stream_in_mlx_thread(self._stream_tokens_impl, messages)


class OpenAICompatLLM(LLMBackend):
    """Streaming OpenAI-compatible client (for local/remote Ollama, LM Studio, vLLM, or mlx_lm.server)."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        max_tokens: int = 180,
        temperature: float = 0.75,
    ) -> None:
        super().__init__()
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature
        self._client = None

    def _get_client(self):
        if self._client is None:
            import httpx

            self._client = httpx.Client(timeout=30.0)
        return self._client

    def warmup(self) -> None:
        logger.info("Configured OpenAI-compatible LLM at %s (model=%s).", self.base_url, self.model)
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": "hi"}],
            "max_tokens": 1,
            "temperature": 0.0,
            "reasoning_effort": "none",
            "stream": False,
        }
        try:
            client = self._get_client()
            resp = client.post(url, headers=headers, json=payload, timeout=20.0)
            if resp.status_code in (400, 422):
                payload.pop("reasoning_effort", None)
                resp = client.post(url, headers=headers, json=payload, timeout=20.0)
            resp.raise_for_status()
            logger.info("OpenAI-compatible LLM preloaded into memory (%s).", self.model)
        except Exception as exc:
            logger.warning("OpenAI-compatible LLM warmup ping skipped (%s): %s", self.model, exc)

    def stream_tokens(self, messages: list[dict[str, str]]) -> Iterator[str]:
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "top_p": 0.85,
            "reasoning_effort": "none",
            "stream": True,
        }
        client = self._get_client()
        for attempt in range(2):
            with client.stream("POST", url, headers=headers, json=payload) as resp:
                if attempt == 0 and resp.status_code in (400, 422) and "reasoning_effort" in payload:
                    payload.pop("reasoning_effort", None)
                    continue
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                        delta = chunk["choices"][0].get("delta", {})
                        content = delta.get("content")
                        if content:
                            yield content
                    except (json.JSONDecodeError, KeyError, IndexError):
                        continue
                break


def build_llm_backend(
    backend: str,
    mlx_model: str,
    openai_base_url: str,
    openai_api_key: str,
    openai_model: str,
    max_tokens: int,
    temperature: float,
) -> LLMBackend:
    selected = backend.strip().lower()
    if selected == "auto":
        is_apple_silicon = sys.platform == "darwin" and platform.machine() == "arm64"
        if is_apple_silicon:
            selected = "mlx" if importlib.util.find_spec("mlx_lm") is not None else "openai_compat"
        else:
            selected = "openai_compat"

    if selected == "openai_compat":
        return OpenAICompatLLM(
            base_url=openai_base_url,
            api_key=openai_api_key,
            model=openai_model,
            max_tokens=max_tokens,
            temperature=temperature,
        )
    return MLXLocalLLM(
        model_repo=mlx_model,
        max_tokens=max_tokens,
        temperature=temperature,
    )
