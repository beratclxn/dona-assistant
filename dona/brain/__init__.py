"""Dona persona prompt, proactive state machine, and streaming LLM backends."""

from dona.brain.llm import (
    LLMBackend,
    MLXLocalLLM,
    OpenAICompatLLM,
    build_llm_backend,
    parse_mood_and_stream_sentences,
)
from dona.brain.persona import build_system_prompt
from dona.brain.state import DonaStateMachine, ProactiveEvent, ScheduleItem

__all__ = [
    "DonaStateMachine",
    "LLMBackend",
    "MLXLocalLLM",
    "OpenAICompatLLM",
    "ProactiveEvent",
    "ScheduleItem",
    "build_llm_backend",
    "build_system_prompt",
    "parse_mood_and_stream_sentences",
]
