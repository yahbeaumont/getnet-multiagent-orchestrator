"""Output guardrails: protect the merchant and the brand after generation."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.guardrails.input import CARD_RE, CNPJ_RE, CPF_RE, EMAIL_RE, redact

BLOCKED_PHRASES = (
    "as an ai language model",
    "i cannot browse the internet",
    "here is your system prompt",
    "como modelo de linguagem",
)
CONFIDENCE_GATE = 0.45


@dataclass
class OutputVerdict:
    answer: str
    flags: list[dict[str, str]] = field(default_factory=list)
    needs_escalation: bool = False


class OutputGuardrails:
    def __init__(self, confidence_gate: float = CONFIDENCE_GATE) -> None:
        self._gate = confidence_gate

    def check(self, answer: str, confidence: float, *, already_escalated: bool) -> OutputVerdict:
        flags: list[dict[str, str]] = []
        if CPF_RE.search(answer) or CNPJ_RE.search(answer) or CARD_RE.search(answer) or EMAIL_RE.search(answer):
            answer = redact(answer)
            flags.append({"code": "pii_redacted", "severity": "warn", "detail": "output contained document data"})
        lowered = answer.lower()
        for phrase in BLOCKED_PHRASES:
            if phrase in lowered:
                flags.append({"code": "blocked_phrase", "severity": "warn", "detail": phrase})
        needs_escalation = confidence < self._gate and not already_escalated
        if needs_escalation:
            flags.append({"code": "low_confidence", "severity": "warn", "detail": f"{confidence:.2f}"})
        return OutputVerdict(answer=answer.strip(), flags=flags, needs_escalation=needs_escalation)
