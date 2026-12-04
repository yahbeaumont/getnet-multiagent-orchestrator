"""Router Agent: one structured LLM call, plus a deterministic rules fallback."""

from __future__ import annotations

import logging
import re
from typing import Any

from app.agents.base import RouterDecision
from app.core.text import detect_language, normalize, parse_json_object
from app.llm.client import LLM, LLMError
from app.prompts import load_prompt

logger = logging.getLogger(__name__)

ALLOWED = {"knowledge", "support", "escalation"}
PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": ["knowledge", "support", "escalation", "smalltalk"]},
        "plan": {
            "type": "array",
            "items": {"type": "string", "enum": ["knowledge", "support", "escalation"]},
            "minItems": 1,
            "maxItems": 3,
        },
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "language": {"type": "string", "enum": ["pt", "en"]},
        "rationale": {"type": "string"},
    },
    "required": ["intent", "plan", "confidence", "language", "rationale"],
    "additionalProperties": False,
}

SUPPORT_CUES = (
    "my sales",
    "my settlement",
    "my machine",
    "my terminal",
    "my account",
    "my plan",
    "my sales",
    "yesterday's sales",
    "yesterday sales",
    "won't connect",
    "not connecting",
    "declined",
    "my card machine",
    "minhas vendas",
    "meu recebimento",
    "minha maquininha",
    "minha máquina",
    "não conecta",
    "nao conecta",
    "negada",
    "minha conta",
    "meu plano",
    "meu terminal",
    "meu cartão",
    "minha antecipação",
    "meu pix",
    "comprovante da minha",
    "vou receber",
    "quanto recebo",
    "vendas de ontem",
    "vendas de hoje",
    "receber das vendas",
    "cai na conta",
    "caiu na conta",
    "não caiu",
    "nao caiu",
    "minha conta bancária",
    "minha conta bancaria",
)
ESCALATION_CUES = (
    "human",
    "agent",
    "operator",
    "speak to someone",
    "talk to someone",
    "atendente",
    "humano",
    "pessoa de verdade",
    "chargeback dispute",
    "disputa de chargeback",
    "cancel my account",
    "cancelar minha conta",
    "lawyer",
    "advogado",
    "procon",
)
KNOWLEDGE_CUES = (
    "get ",
    "pix",
    "crediário",
    "crediario",
    "antecipação",
    "antecipacao",
    "link",
    "taxa",
    "fee",
    "how does",
    "how do",
    "difference",
    "diferença",
    "what is",
    "o que é",
    "weather",
    "clima",
    "exchange rate",
    "câmbio",
    "cotação",
    "installment",
    "parcela",
)
GREETING_RE = re.compile(
    r"^\s*(hi|hello|hey|good morning|good afternoon|bom dia|boa tarde|boa noite|olá|ola|oi)[\s!.,]*$",
    re.IGNORECASE,
)


class RouterAgent:
    name = "router"

    def __init__(self, llm: LLM, *, confidence_threshold: float = 0.45) -> None:
        self._llm = llm
        self._threshold = confidence_threshold

    def route(self, message: str, language_hint: str | None = None) -> RouterDecision:
        if self._llm.mode == "llm":
            try:
                decision = self._llm_route(message, language_hint)
                if decision:
                    return decision
            except LLMError as exc:
                logger.warning("router llm failed; using rules", extra={"context": {"error": str(exc)}})
        return self._rules_route(message, language_hint)

    def _llm_route(self, message: str, language_hint: str | None) -> RouterDecision | None:
        system = load_prompt("router")
        user = f"Language hint: {language_hint or 'auto'}\nMessage:\n<<<\n{message}\n>>>\n\nReturn the JSON plan."
        response = self._llm.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_schema=PLAN_SCHEMA,
            temperature=0,
            max_tokens=400,
        )
        payload = parse_json_object(response.text)
        if not payload:
            return None
        plan = [step for step in payload.get("plan", []) if step in ALLOWED]
        # Deduplicate while preserving order; the pipeline must not run an agent twice.
        plan = list(dict.fromkeys(plan))[:3]
        if not plan:
            return None
        return RouterDecision(
            intent=str(payload.get("intent", plan[0])),
            plan=plan,
            confidence=max(0.0, min(1.0, float(payload.get("confidence", 0.6)))),
            language=_language(payload.get("language"), message),
            rationale=str(payload.get("rationale", ""))[:240],
            mode="llm",
        )

    def _rules_route(self, message: str, language_hint: str | None) -> RouterDecision:
        text = normalize(message)
        language = language_hint or detect_language(message)
        if GREETING_RE.match(message.strip()):
            return RouterDecision("smalltalk", ["knowledge"], 0.9, language, "greeting detected", "rules")
        if any(cue in text for cue in ESCALATION_CUES):
            return RouterDecision("escalation", ["escalation"], 0.85, language, "human handoff requested", "rules")
        has_support = any(cue in text for cue in SUPPORT_CUES)
        has_knowledge = any(cue in text for cue in KNOWLEDGE_CUES)
        if has_support and has_knowledge:
            return RouterDecision(
                "support", ["knowledge", "support"], 0.62, language, "account data plus product context", "rules"
            )
        if has_support:
            return RouterDecision("support", ["support"], 0.72, language, "account or terminal keywords", "rules")
        return RouterDecision("knowledge", ["knowledge"], 0.58, language, "default to documentation", "rules")


def _language(value: Any, message: str) -> str:
    return value if value in {"pt", "en"} else detect_language(message)
