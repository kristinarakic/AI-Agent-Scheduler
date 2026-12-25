"""Koje tri verzije čitaju poruku."""
from agent.extraction import MockExtractor, RealExtractor

# Simulirane verzije greše različito: najvažnija razlika je p_half ("pola šest").
# Brojevi su izmišljeni i ne opisuju stvarne modele.
PROFILES = {
    "mock-a": dict(p_timeout=0.03, p_error=0.05, p_slip=0.08, p_half=0.8, p_guess=0.3),
    "mock-b": dict(p_timeout=0.03, p_error=0.05, p_slip=0.05, p_half=0.1, p_guess=0.3),
    "mock-c": dict(p_timeout=0.03, p_error=0.05, p_slip=0.05, p_half=0.3, p_guess=0.3),
}

REAL_MODELS = ("groq:openai/gpt-oss-120b", "groq:qwen/qwen3.8-27b", "groq:openai/gpt-oss-20b")


def mock_versions(seed=0, faults=True) -> list:
    return [(name, MockExtractor(seed + i, **(profile if faults else {})))
            for i, (name, profile) in enumerate(PROFILES.items())]


def same_versions(seed=0) -> list:
    """Tri kopije iste verzije (TMR), samo za poređenje u measure.py."""
    return [(f"mock-a{i}", MockExtractor(seed + i, **PROFILES["mock-a"])) for i in range(3)]


def real_versions() -> list:
    return [(model, RealExtractor(model)) for model in REAL_MODELS]