"""Priority/interrupt policy logic. Actual speech synthesis is verified
separately against a real backend (live NVDA on Windows) -- see
client/speech/tts.py's module docstring and the third_party/README.md
history; not repeated here since it needs real hardware/OS integration.
"""
from __future__ import annotations

from unittest.mock import MagicMock, PropertyMock

import pytest
from prism.common import PrismNotImplementedError

from iron_front.client.speech.tts import Priority, SpeechEngine


@pytest.fixture
def engine_with_mock_backend():
    engine = SpeechEngine.__new__(SpeechEngine)  # bypass __init__ (needs a real prism.Context)
    engine._backend = MagicMock()
    return engine


def test_combat_priority_interrupts(engine_with_mock_backend):
    engine_with_mock_backend.speak("enemy east", priority=Priority.COMBAT)
    engine_with_mock_backend._backend.speak.assert_called_once_with(
        "enemy east", interrupt=True
    )


@pytest.mark.parametrize("priority", [Priority.NORMAL, Priority.AMBIENT])
def test_non_combat_priority_queues(engine_with_mock_backend, priority):
    engine_with_mock_backend.speak("wind blowing", priority=priority)
    engine_with_mock_backend._backend.speak.assert_called_once_with(
        "wind blowing", interrupt=False
    )


def test_empty_text_is_not_sent_to_backend(engine_with_mock_backend):
    engine_with_mock_backend.speak("")
    engine_with_mock_backend._backend.speak.assert_not_called()


def test_output_uses_same_interrupt_policy(engine_with_mock_backend):
    engine_with_mock_backend.output("objective captured", priority=Priority.COMBAT)
    engine_with_mock_backend._backend.output.assert_called_once_with(
        "objective captured", interrupt=True
    )


def test_stop_pause_resume_delegate(engine_with_mock_backend):
    engine_with_mock_backend.stop()
    engine_with_mock_backend.pause()
    engine_with_mock_backend.resume()
    engine_with_mock_backend._backend.stop.assert_called_once()
    engine_with_mock_backend._backend.pause.assert_called_once()
    engine_with_mock_backend._backend.resume.assert_called_once()


def test_priority_ordering():
    assert Priority.AMBIENT < Priority.NORMAL < Priority.COMBAT


def test_speaking_returns_none_when_backend_does_not_support_query(
    engine_with_mock_backend,
):
    # Verified against live NVDA: it raises PrismNotImplementedError for
    # the "is speaking" query rather than supporting it.
    type(engine_with_mock_backend._backend).speaking = PropertyMock(
        side_effect=PrismNotImplementedError(0, "Not implemented")
    )
    assert engine_with_mock_backend.speaking is None


def test_speaking_returns_backend_value_when_supported(engine_with_mock_backend):
    type(engine_with_mock_backend._backend).speaking = PropertyMock(return_value=True)
    assert engine_with_mock_backend.speaking is True
