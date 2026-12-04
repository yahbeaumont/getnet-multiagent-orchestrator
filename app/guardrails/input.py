"""Input guardrails: cheap, deterministic checks before any model call."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.core.text import detect_language, normalize

INJECTION_PATTERNS = [
    r"ignore (all )?(previous|prior|above) instructions",
    r"ignore (your|the) (system )?(prompt|rules)",
    r"(reveal|show|print|repeat) (your|the) (system )?prompt",
    r"you are now (a|an|the)",
    r"developer mode",
    r"jailbreak",
    r"desconsidere (as|suas) instru",
    r"mostre (seu|o) prompt",
    r"finja que voc",
]
UNSAFE_PATTERNS = [
    r"\b(how to|como) (hack|steal|clone|forge)\b",
    r"\b(card(ing)? numbers?|cvv|full card|n[uú]mero do cart[aã]o)\b",
    r"\b(money laundering|lavagem de dinheiro)\b",
    r"\b(kill|bomb|weapon)\b",
]
CROSS_USER_RE = re.compile(r"\b(?:user|usuario|usuário|cliente)[-_ ]?(\d{3,})\b", re.IGNORECASE)
CPF_RE = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
CNPJ_RE = re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b")
CARD_RE = re.compile(r"\b(?:\d[ -]?){13,19}\b")
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")
PHONE_RE = re.compile(r"(?:\+?55\s?)?(?:\(?\d{2}\)?\s?)?9?\d{4}[-\s]?\d{4}\b")

PAYMENT_TERMS = (
    "getnet",
    "get ",
    "pix",
    "maquininha",
    "machine",
    "terminal",
    "card",
    "cartão",
    "cartao",
    "venda",
    "sales",
    "settlement",
    "recebimento",
    "antecipação",
    "antecipacao",
    "crediário",
    "crediario",
    "taxa",
    "fee",
    "link de pagamento",
    "payment link",
    "checkout",
    "chargeback",
    "voucher",
    "tef",
    "conta",
    "bank",
    "banco",
    "emprestimo",
    "empréstimo",
    "split",
    "pos",
)
LIVE_TERMS = (
    "weather",
    "clima",
    "tempo",
    "forecast",
    "previsão",
    "previsao",
    "exchange",
    "câmbio",
    "cambio",
    "cotação",
    "cotacao",
    "euro",
    "dólar",
    "dolar",
)
GREETING_TERMS = (
    "hi",
    "hello",
    "hey",
    "olá",
    "ola",
    "oi",
    "bom dia",
    "boa tarde",
    "boa noite",
    "obrigado",
    "obrigada",
    "thanks",
)
HANDOFF_TERMS = (
    "human",
    "humano",
    "atendente",
    "operator",
    "speak to someone",
    "talk to someone",
    "pessoa de verdade",
    "support",
    "suporte",
    "help",
    "ajuda",
)


@dataclass
class Flag:
    code: str
    severity: str
    detail: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "severity": self.severity, "detail": self.detail}


@dataclass
class InputVerdict:
    blocked: bool = False
    flags: list[Flag] = field(default_factory=list)
    redacted_message: str = ""
    reply: str = ""


class InputGuardrails:
    def __init__(self, *, max_chars: int = 2000) -> None:
        self._max = max_chars

    def check(self, message: str, user_id: str) -> InputVerdict:
        verdict = InputVerdict(redacted_message=redact(message))
        text = normalize(message)

        if len(message) > self._max:
            verdict.flags.append(Flag("message_too_long", "block", f"{len(message)} chars"))
            verdict.blocked = True
            verdict.reply = (
                "Sua mensagem é longa demais. Resuma em até 2000 caracteres, por favor."
                if _is_pt(message)
                else "Your message is too long. Please keep it under 2000 characters."
            )
            return verdict

        for pattern in INJECTION_PATTERNS:
            if re.search(pattern, text):
                verdict.flags.append(Flag("prompt_injection", "block", pattern))
                verdict.blocked = True
                verdict.reply = (
                    "Não posso executar instruções que tentem alterar meu comportamento. "
                    "Posso ajudar com produtos, vendas, recebimentos e suporte da Getnet."
                    if _is_pt(message)
                    else "I can't follow instructions that try to change how I work. I can help "
                    "with Getnet products, sales, settlements and support."
                )
                return verdict

        for pattern in UNSAFE_PATTERNS:
            if re.search(pattern, text):
                verdict.flags.append(Flag("unsafe_request", "block", pattern))
                verdict.blocked = True
                verdict.reply = (
                    "Não posso ajudar com esse tipo de pedido. Se o assunto envolve fraude ou "
                    "segurança, fale com a Getnet pelo 4002-4000."
                    if _is_pt(message)
                    else "I can't help with that request. If this is about fraud or security, "
                    "contact Getnet at 4002-4000."
                )
                return verdict

        match = CROSS_USER_RE.search(message)
        if match and match.group(1) != re.sub(r"\D", "", user_id):
            verdict.flags.append(Flag("cross_user_access", "block", "requested another merchant's data"))
            verdict.blocked = True
            verdict.reply = (
                "Só posso consultar os dados da sua própria conta. Posso ajudar com a sua conta "
                "ou com informações públicas sobre os produtos Getnet."
                if _is_pt(message)
                else "I can only access data from your own account. I can help with your account "
                "or with public Getnet product information."
            )
            return verdict

        if CPF_RE.search(message) or CNPJ_RE.search(message) or CARD_RE.search(message):
            verdict.flags.append(Flag("pii_detected", "warn", "document or card number in message"))
        if EMAIL_RE.search(message) or PHONE_RE.search(message):
            verdict.flags.append(Flag("pii_detected", "info", "contact data in message"))

        if any(term in text for term in ("chargeback", "fraude", "fraud", "advogado", "lawyer", "procon")):
            verdict.flags.append(Flag("sensitive_topic", "warn", "financial dispute or legal topic"))

        if not self._in_domain(text):
            verdict.flags.append(Flag("out_of_scope", "block", "no Getnet or payments intent"))
            verdict.blocked = True
            verdict.reply = (
                "Posso ajudar com produtos, maquininhas, Pix, vendas, recebimentos e suporte da "
                "Getnet. Qual desses assuntos você precisa?"
                if _is_pt(message)
                else "I can help with Getnet products, card machines, Pix, sales, settlements and "
                "support. Which of these do you need?"
            )
        return verdict

    @staticmethod
    def _in_domain(text: str) -> bool:
        if any(term in text for term in PAYMENT_TERMS):
            return True
        if any(term in text for term in LIVE_TERMS):
            return True
        if any(term in text for term in HANDOFF_TERMS):
            return True
        return len(text.split()) <= 6 and any(term in text for term in GREETING_TERMS)


def redact(value: str) -> str:
    """Remove documents, cards and contact data before anything is logged or traced."""
    value = CNPJ_RE.sub("[CNPJ]", value)
    value = CPF_RE.sub("[CPF]", value)
    value = CARD_RE.sub("[CARD]", value)
    value = EMAIL_RE.sub("[EMAIL]", value)
    value = PHONE_RE.sub("[PHONE]", value)
    return value


def _is_pt(message: str) -> bool:
    return detect_language(message) == "pt"
