"""LLM falso HEURÍSTICO: régua de teste para rodar o pipeline em documentos reais sem endpoint.

NÃO é o agente entregue e não mede a qualidade de nenhum modelo: ele só devolve, no formato da resposta v2.0,
uma extração mecânica (uma evidência por frase com valor ou data, mais as duas primeiras frases do corpo). Serve
para exercitar o pipeline inteiro (âncoras, conferência da descrição, valores, datas, lacunas, avisos, cobertura)
em PDFs reais e para injetar falhas controladas que exercitam reparo, descarte e fallback.

Mesma interface do `LLMFalso` (`completar(mensagens, schema)`). O cortador de frases (`segment.cortes_de_sentenca`)
é aqui só ferramenta de desenvolvimento: o agente de verdade não pré-segmenta.

Falhas injetáveis (`falhas`), todas desligadas por padrão:

| chave               | efeito                                                                                          |
|---------------------|-------------------------------------------------------------------------------------------------|
| `json_invalido`     | as N primeiras chamadas (fora reparo) devolvem texto que não é JSON                             |
| `classe_invalida`   | as N chamadas seguintes devolvem um código de classe fora da taxonomia                          |
| `ancora_inexistente`| as N primeiras evidências recebem um começo de âncora que não existe na página                  |
| `numero_inventado`  | as N evidências seguintes ganham, na descrição, um número que não está nos trechos              |
| `pagina_inexistente`| as N evidências seguintes citam uma página que o documento não tem                              |
| `reparo_corrige`    | (bool, padrão True) o reparo devolve as versões corretas; False devolve as mesmas, com erro     |
"""

from __future__ import annotations

import re

from . import extrator, rules, segment
from .llm import LLMFalso

FALHAS_PADRAO: dict = {"json_invalido": 0, "classe_invalida": 0, "ancora_inexistente": 0, "numero_inventado": 0,
                       "pagina_inexistente": 0, "reparo_corrige": True}
PALAVRAS_ANCORA = 8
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


def _ancoras(trecho: str) -> tuple[str, str]:
    palavras = trecho.split()
    if len(palavras) <= PALAVRAS_ANCORA:
        return " ".join(palavras), " ".join(palavras)
    return " ".join(palavras[:PALAVRAS_ANCORA]), " ".join(palavras[-PALAVRAS_ANCORA:])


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


def extracao_mecanica(paginas: list[str]) -> list[dict]:
    """Evidências LIMPAS (sem falha injetada), em ordem de documento, cada uma com os campos da resposta do LLM
    (`papeis`, `descricao`, `segmentos`) e o trecho de origem em `_trecho`/`_pagina` (uso interno do falso)."""
    candidatas, abertura = [], 0
    for n, texto in enumerate(paginas, 1):
        for a, b in frases_da_pagina(texto):
            trecho = texto[a:b]
            if segment.idioma_do_texto(trecho) == "en":
                continue
            tem_valor = bool(rules.extrair_valores(trecho))
            tem_data = bool(rules.extrair_datas(trecho, CORTE_FICTICIO))
            eh_abertura = abertura < N_FRASES_DE_ABERTURA and len(trecho.split()) >= MIN_PALAVRAS_CORPO
            if eh_abertura:
                abertura += 1
            if tem_valor or tem_data or eh_abertura:
                candidatas.append((n, a, trecho, tem_valor))
    evidencias = []
    for n, _, trecho, tem_valor in candidatas:
        inicio, fim = _ancoras(trecho)
        evidencias.append({"papeis": ["quantificacao" if tem_valor else "fato_evento"],
                           "descricao": _cortar_descricao(trecho),
                           "segmentos": [{"pagina": n, "inicio": inicio, "fim": fim}]})
    return evidencias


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
    def _com_falha(self, limpas: list[dict], n_paginas: int) -> list[dict]:
        f = self.falhas
        i1 = f["ancora_inexistente"]
        i2 = i1 + f["numero_inventado"]
        i3 = i2 + f["pagina_inexistente"]
        emitidas = []
        for k, limpa in enumerate(limpas):
            ev = {**limpa, "segmentos": [dict(s) for s in limpa["segmentos"]]}
            if k < i1:
                ev["segmentos"][0]["inicio"] = "palavras que nunca aparecem neste documento em nenhuma página"
            elif k < i2:
                # sem estourar o limite do schema (senão a resposta inteira seria recusada, não só a evidência)
                base = ev["descricao"].rstrip()[:extrator.MAX_DESCRICAO - len(NUMERO_INVENTADO)].rsplit(" ", 1)[0]
                ev["descricao"] = base + NUMERO_INVENTADO
            elif k < i3:
                ev["segmentos"][0]["pagina"] = n_paginas + 1
            emitidas.append(ev)
            self._emitidas.append((limpa, ev))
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
        paginas = paginas_do_prompt(mensagens)
        if self._cache is None:
            self._cache = self._com_falha(extracao_mecanica(paginas), len(paginas))
        evidencias = self._cache
        assunto = _assunto_do_prompt(mensagens)[:80] or "evento não classificado pelo LLM falso"
        if i < f["json_invalido"] + f["classe_invalida"]:
            classe = {"codigos": ["codigo_fora_da_taxonomia"]}
        else:
            classe = {"codigos": ["outro"], "descricao_outro": assunto}
        return {"evento_classe": classe, "evidencias": evidencias}
