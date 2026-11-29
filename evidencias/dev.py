"""LLM falso HEURÍSTICO: régua de teste para rodar o pipeline em documentos reais sem endpoint.

NÃO é o agente entregue e não mede a qualidade de nenhum modelo: ele só devolve, no formato da resposta (só `papeis` e `descricao`),
uma extração mecânica (uma evidência por frase com valor ou data, mais as duas primeiras frases do corpo). Serve
para exercitar o pipeline inteiro (conferência da descrição, trechos de apoio, valores, datas, lacunas, avisos, cobertura)
em PDFs reais e para injetar falhas controladas que exercitam reparo, descarte e fallback.

Mesma interface do `LLMFalso` (`completar(mensagens, schema)`). O cortador de frases (`segment.cortes_de_sentenca`)
é aqui só ferramenta de desenvolvimento: o agente de verdade não pré-segmenta.

Falhas injetáveis (`falhas`), todas desligadas por padrão:

| chave               | efeito                                                                                          |
|---------------------|-------------------------------------------------------------------------------------------------|
| `json_invalido`     | as N primeiras chamadas (fora reparo) devolvem texto que não é JSON                             |
| `resposta_cortada`  | as N chamadas seguintes devolvem JSON cortado, com `finish_reason = length`                     |
| `classe_invalida`   | as N chamadas seguintes devolvem um código de classe fora da taxonomia                          |
| `numero_inventado`  | as N primeiras evidências ganham, na descrição, um número que não está no documento             |
| `evidencias_demais` | a resposta traz N evidências a mais que o limite do schema                                      |
| `reparo_corrige`    | (bool, padrão True) o reparo devolve as versões corretas; False devolve as mesmas, com erro     |
"""

from __future__ import annotations

import json
import re

from . import extrator, rules, segment
from .llm import LLMFalso

FALHAS_PADRAO: dict = {"json_invalido": 0, "resposta_cortada": 0, "classe_invalida": 0, "numero_inventado": 0,
                       "evidencias_demais": 0, "reparo_corrige": True}
MIN_PALAVRAS_CORPO = 8       # frase de abertura precisa ter corpo (título e assinatura não contam)
N_FRASES_DE_ABERTURA = 2
CORTE_FICTICIO = "9999-12-31"  # só para reconhecer datas: o falso não conhece a data de corte
MARCA_REPARO = "Algumas evidências da sua resposta foram REJEITADAS"
_RE_PAGINA = re.compile(r"^=== PÁGINA (\d+) ===\n", re.M)
_RE_ASSUNTO = re.compile(r"^Assunto declarado pela companhia: (.*)$", re.M)
NUMERO_INVENTADO = " O valor informado foi de R$ 987,65 milhões."


def paginas_do_prompt(mensagens: list[dict]) -> list[str]:
    """Texto normalizado de cada página, lido dos blocos `=== PÁGINA n ===` do prompt do usuário."""
    conteudo = mensagens[1]["content"]
    achados = list(_RE_PAGINA.finditer(conteudo))
    if not achados:
        return []
    textos = {}
    for m in achados:
        textos[int(m.group(1))] = conteudo[m.end():].split("\n\n", 1)[0].strip("\n")
    return [textos.get(n, "") for n in range(1, max(textos) + 1)]


def _assunto_do_prompt(mensagens: list[dict]) -> str:
    m = _RE_ASSUNTO.search(mensagens[1]["content"])
    return m.group(1).strip() if m else ""


def _cortar_descricao(trecho: str) -> str:
    if len(trecho) <= extrator.MAX_DESCRICAO:
        return trecho
    return trecho[:extrator.MAX_DESCRICAO].rsplit(" ", 1)[0]


def frases_da_pagina(texto: str) -> list[tuple[int, int]]:
    """Fronteiras (inicio, fim) das frases do texto da página, já sem espaços nas pontas."""
    saida = []
    for a, b in segment.cortes_de_sentenca(texto):
        trecho = texto[a:b]
        a2, b2 = a + (len(trecho) - len(trecho.lstrip())), b - (len(trecho) - len(trecho.rstrip()))
        if b2 > a2:
            saida.append((a2, b2))
    return saida


_CADASTRO = re.compile(r"\b(CNPJ|NIRE)\b", re.I)


def _ruido(trecho: str) -> bool:
    """Cabeçalho cadastral e linha de local e data: o prompt manda o LLM ignorá-los, e o falso também."""
    return bool(_CADASTRO.search(trecho) or segment.RODAPE.match(trecho))


def extracao_mecanica(paginas: list[str]) -> list[dict]:
    """Evidências LIMPAS (sem falha injetada), em ordem de documento, cada uma com `papeis` e `descricao` (a própria
    frase, até `MAX_DESCRICAO` caracteres). No máximo `MAX_EVIDENCIAS`, como o schema."""
    evidencias, abertura = [], 0
    for texto in paginas:
        for a, b in frases_da_pagina(texto):
            trecho = texto[a:b]
            if segment.idioma_do_texto(trecho) == "en" or _ruido(trecho):
                continue
            tem_valor = bool(rules.extrair_valores(trecho))
            tem_data = bool(rules.extrair_datas(trecho, CORTE_FICTICIO))
            eh_abertura = abertura < N_FRASES_DE_ABERTURA and len(trecho.split()) >= MIN_PALAVRAS_CORPO
            if eh_abertura:
                abertura += 1
            if tem_valor or tem_data or eh_abertura:
                evidencias.append({"papeis": ["quantificacao" if tem_valor else "fato_evento"],
                                   "descricao": _cortar_descricao(trecho)})
    return evidencias[:extrator.MAX_EVIDENCIAS]


class LLMFalsoHeuristico(LLMFalso):
    def __init__(self, *, falhas: dict | None = None, modelo: str = "llm-falso-heuristico"):
        desconhecidas = set(falhas or {}) - set(FALHAS_PADRAO)
        if desconhecidas:
            raise ValueError(f"falhas desconhecidas: {sorted(desconhecidas)}; válidas: {sorted(FALHAS_PADRAO)}")
        self.falhas = {**FALHAS_PADRAO, **(falhas or {})}
        self._normais = 0                       # chamadas que não são de reparo
        self._emitidas: list[tuple[dict, dict]] = []  # (evidência limpa, evidência como emitida)
        self._cache: list[dict] | None = None   # evidências emitidas na 1ª resposta válida (as retentativas repetem)
        super().__init__(self._responder, modelo)

    # ------------------------------------------------------------------------------------------ falhas
    def _com_falha(self, limpas: list[dict]) -> list[dict]:
        f = self.falhas
        emitidas = []
        for k, limpa in enumerate(limpas):
            ev = dict(limpa)
            if k < f["numero_inventado"]:
                # sem estourar o limite do schema (senão a resposta inteira seria recusada, não só a evidência)
                base = ev["descricao"].rstrip()[:extrator.MAX_DESCRICAO - len(NUMERO_INVENTADO)].rsplit(" ", 1)[0]
                ev["descricao"] = base + NUMERO_INVENTADO
            emitidas.append(ev)
            self._emitidas.append((limpa, ev))
        if f["evidencias_demais"] and emitidas:
            emitidas += [dict(emitidas[-1]) for _ in range(f["evidencias_demais"] + extrator.MAX_EVIDENCIAS - len(emitidas))]
        return emitidas

    # ------------------------------------------------------------------------------------------ resposta
    def _responder(self, mensagens: list[dict], schema: dict | None):
        ultima = mensagens[-1]["content"]
        if ultima.startswith(MARCA_REPARO):
            return {"evidencias": [limpa if self.falhas["reparo_corrige"] else emitida
                                   for limpa, emitida in self._emitidas
                                   if repr(emitida["descricao"][:80]) in ultima]}
        i = self._normais
        self._normais += 1
        f = self.falhas
        if i < f["json_invalido"]:
            return "isto não é um objeto JSON"
        if self._cache is None:
            self._cache = self._com_falha(extracao_mecanica(paginas_do_prompt(mensagens)))
        assunto = _assunto_do_prompt(mensagens)[:80] or "evento não classificado pelo LLM falso"
        if i < f["json_invalido"] + f["resposta_cortada"]:
            self.ultimo_finish_reason = "length"
            corpo = json.dumps({"evento_classe": {"codigos": ["outro"], "descricao_outro": assunto},
                                "evidencias": self._cache}, ensure_ascii=False)
            return corpo[: len(corpo) // 2]      # JSON quebrado no meio, como uma resposta que estourou o limite
        classe = ({"codigos": ["codigo_fora_da_taxonomia"]}
                  if i < f["json_invalido"] + f["resposta_cortada"] + f["classe_invalida"]
                  else {"codigos": ["outro"], "descricao_outro": assunto})
        return {"evento_classe": classe, "evidencias": self._cache}
