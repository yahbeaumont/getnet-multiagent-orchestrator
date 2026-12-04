"""Domain lexicon for cross-lingual query expansion (EN <-> PT-BR).

The corpus is mostly Portuguese (Brazilian product pages) while evaluators often ask in
English. Instead of translating every query with an extra LLM call, a curated payments
lexicon expands the query with its Portuguese equivalents. It is deterministic, free and
easy to extend; the eval dataset measures whether it actually helps.
"""

from __future__ import annotations

from app.core.text import normalize

# english phrase -> portuguese equivalents
LEXICON: dict[str, tuple[str, ...]] = {
    "card machine": ("maquininha", "maquina de cartao", "terminal"),
    "machine": ("maquininha", "maquina", "terminal"),
    "terminal": ("maquininha", "maquina", "terminal"),
    "pos": ("maquininha", "terminal"),
    "sales": ("vendas", "transacoes"),
    "sale": ("venda", "transacao"),
    "settlement": ("recebimento", "repasse", "liquidacao", "deposito"),
    "deposit": ("deposito", "recebimento", "repasse"),
    "payout": ("repasse", "recebimento"),
    "receivables advance": ("antecipacao de recebiveis", "antecipacao de vendas", "antecipacao"),
    "advance": ("antecipacao",),
    "installments": ("parcelas", "parcelamento", "crediario"),
    "installment": ("parcela", "parcelamento"),
    "split a sale": ("parcelar venda", "parcelamento"),
    "bank account": ("conta bancaria", "domicilio bancario"),
    "payment link": ("link de pagamento",),
    "link": ("link de pagamento",),
    "decline": ("negada", "recusada", "declinada", "recusado"),
    "declined": ("negada", "recusada", "declinada"),
    "error": ("erro", "falha"),
    "connect": ("conectar", "conexao"),
    "connection": ("conexao", "internet"),
    "internet": ("internet", "conexao", "wi-fi"),
    "wifi": ("wi-fi", "internet"),
    "fee": ("taxa", "taxas"),
    "fees": ("taxas", "tarifas"),
    "rate": ("taxa",),
    "difference": ("diferenca", "comparar", "comparativo"),
    "compare": ("comparar", "diferenca"),
    "weather": ("previsao do tempo", "clima"),
    "forecast": ("previsao",),
    "exchange rate": ("cotacao", "cambio", "dolar", "euro"),
    "euro": ("euro", "cotacao"),
    "receipt": ("comprovante", "recibo"),
    "battery": ("bateria",),
    "printer": ("impressora", "bobina"),
    "paper roll": ("bobina",),
    "update": ("atualizacao", "atualizar"),
    "refund": ("estorno", "cancelamento"),
    "chargeback": ("chargeback", "contestacao"),
    "voucher": ("voucher", "vale refeicao", "vale alimentacao"),
    "pix": ("pix", "qr code"),
    "whatsapp": ("whatsapp", "link de pagamento"),
    "receivables": ("recebiveis",),
    "working capital": ("capital de giro", "emprestimo"),
    "loan": ("emprestimo", "credito"),
    "support": ("atendimento", "suporte", "ajuda"),
    "human": ("atendente", "humano"),
}

# portuguese phrase -> english equivalents (for the reverse direction)
LEXICON_PT: dict[str, tuple[str, ...]] = {
    "maquininha": ("card machine", "terminal"),
    "maquina": ("machine", "terminal"),
    "vendas": ("sales",),
    "recebimento": ("settlement", "payout"),
    "deposito": ("deposit",),
    "antecipacao": ("advance", "receivables advance"),
    "parcelas": ("installments",),
    "parcelamento": ("installments", "split"),
    "conta bancaria": ("bank account",),
    "link de pagamento": ("payment link",),
    "negada": ("declined",),
    "erro": ("error",),
    "conexao": ("connection",),
    "taxa": ("fee", "rate"),
    "taxas": ("fees",),
    "diferenca": ("difference",),
    "cotacao": ("exchange rate",),
    "previsao do tempo": ("weather forecast",),
    "estorno": ("refund",),
    "bobina": ("paper roll",),
    "bateria": ("battery",),
    "atendente": ("human agent",),
}


def expand_query(query: str, *, max_terms: int = 12) -> str:
    """Return the original query plus domain synonyms in both directions."""
    normalized = f" {normalize(query)} "
    additions: list[str] = []
    for phrase, equivalents in LEXICON.items():
        if f" {phrase} " in normalized:
            additions.extend(equivalents)
    for phrase, equivalents in LEXICON_PT.items():
        if f" {phrase} " in normalized:
            additions.extend(equivalents)
    seen: set[str] = set()
    unique: list[str] = []
    for term in additions:
        if term not in seen:
            seen.add(term)
            unique.append(term)
    return f"{query} {' '.join(unique[:max_terms])}".strip()
