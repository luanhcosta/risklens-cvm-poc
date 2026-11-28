"""Extrator de evidências com LLM: o modelo lê o documento INTEIRO e cria as evidências.

Não há pré-segmentação em sentenças. Cada evidência tem `papeis`, uma `descricao` (reformulação do que os trechos
dizem) e `segmentos`: trechos do texto das páginas indicados por âncoras (primeiras e últimas palavras). O
código localiza o trecho exato (literal por construção), confere a descrição (todo número e toda data dela
precisa existir nos trechos) e rejeita o que não fechar. O LLM nunca digita citação nem número financeiro final.

Fluxo: chamada única com o documento inteiro -> validação da resposta (JSON Schema + âncoras + descrição) ->
no máximo `max_reparos` chamadas pedindo SÓ as evidências rejeitadas corrigidas -> o que continuar inválido é
descartado e registrado no diagnóstico (nunca vai ao contrato).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from jsonschema import Draft202012Validator

from . import ancoras, rules, segment
from .llm import ClienteLLM
from .taxonomia import CODIGO_OUTRO, Taxonomia

PAPEIS = ["fato_evento", "quantificacao", "impacto_declarado", "mitigacao", "condicao_ou_incerteza", "prazo"]
MAX_SEGMENTOS = 8
MAX_DESCRICAO = 700

SISTEMA = """Você é o agente de EVIDÊNCIAS do RiskLens CVM. Você lê UM documento público de companhia aberta \
(Fato Relevante etc.) e extrai as evidências que a etapa seguinte, de análise financeira, vai usar. Você NÃO \
interpreta risco, NÃO avalia se algo é bom ou ruim, NÃO calcula e NÃO recomenda nada.

O QUE É UMA EVIDÊNCIA
Um dado ou fato do documento, com os trechos que o sustentam. Uma evidência pode juntar trechos distantes: por \
exemplo, a frase que apresenta uma tabela, a própria tabela e a frase que a explica. Crie as evidências na ordem em \
que a informação aparece no documento. Cada evidência tem:
- "papeis": de 1 a 3 papéis (o primeiro é o principal), entre: fato_evento (o que aconteceu, foi decidido ou \
anunciado), quantificacao (o TAMANHO do evento ou do impacto, financeiro ou físico: R$, %, toneladas, linhas \
paradas, dias), impacto_declarado (informa ou nega efeito sobre operação, ativos ou resultado), mitigacao (ações \
para conter o problema), condicao_ou_incerteza (depende de algo, está pendente, é "eventual" ou sujeito a aprovação), \
prazo (quando, até quando, por quanto tempo). Papel é navegação, não conclusão: nenhum papel diz se é bom ou ruim.
- "descricao": de 1 a 3 frases que reformulam o que os trechos dizem, para que quem lê entenda a informação sem \
reler o documento (em tabelas, diga a que linha e coluna cada número pertence). Regras da descrição: \
(a) só reformule, sem avaliar, comparar ou concluir (nada de "abaixo da faixa", "piora", "risco", "relevante"); \
(b) copie números e datas EXATAMENTE como aparecem nos trechos ("34,0%", "R$ 4.100,0 milhões", "16 de dezembro de \
2024"); não invente, converta nem arredonde número; não escreva dígito que não esteja nos trechos (escreva \
"primeiro semestre" por extenso, não "1º semestre"); (c) escreva faixas como "de X a Y" ou "entre X e Y"; \
(d) para tabelas use a LEITURA ALINHADA (fornecida como apoio) para associar rótulos e números corretamente.
- "segmentos": os trechos do texto que sustentam a evidência, na ordem em que aparecem. Cada um é CONTÍGUO e vem \
de UMA página, indicado por "pagina", "inicio" (as primeiras palavras do trecho) e "fim" (as últimas palavras). \
Copie "inicio" e "fim" EXATAMENTE do texto da página, com pelo menos 8 palavras cada (ou o trecho inteiro, se ele \
for menor); o código recupera o trecho completo entre as duas âncoras. A âncora precisa ser ÚNICA na página: se a \
frase se repete, use mais palavras. Inclua a frase COMPLETA que cita ou explica o dado, não só a menção a ele. \
Para uma tabela, cite o bloco da tabela (título e células) exatamente como aparece no texto da página. Cite \
somente texto em português (nunca a versão em inglês).

O QUE NÃO VIRA EVIDÊNCIA
Avisos legais, declarações prospectivas genéricas, perfil da empresa, contatos, assinaturas e dados de rodapé. Na \
dúvida sobre a relevância de um dado do evento, crie a evidência com o papel fato_evento. Não deixe de fora \
nenhum valor (R$, %, quantidade) nem data do evento que apareça no corpo do documento.

CLASSE DO EVENTO
Classifique o EVENTO que o documento reporta usando a taxonomia fornecida (de 1 a 3 códigos; o primeiro é o \
principal). Se nenhuma classe descreve razoavelmente o evento, use "outro" (não force um encaixe e não combine \
"outro" com outros códigos). Só quando usar "outro", preencha "descricao_outro" com uma frase curta (até 80 \
caracteres) dizendo que evento foi.

Responda SOMENTE com um objeto JSON no formato pedido, sem texto antes ou depois."""

REPARO = """Algumas evidências da sua resposta foram REJEITADAS pelo código:
{lista}

Reemita SOMENTE essas evidências, corrigidas, no mesmo formato ({{"evidencias": [...]}}). Se a âncora não foi \
encontrada, copie as palavras exatamente como estão no texto da página; se foi ambígua, use mais palavras; se a \
descrição trouxe número ou data que não está nos trechos, reescreva a descrição só com o que os trechos dizem \
(ou inclua o trecho que contém o número). Se uma evidência não puder ser corrigida, omita-a."""

REFORMATAR = """Sua resposta não pôde ser usada: {erro}
Responda de novo, SOMENTE com o objeto JSON no formato pedido."""


class RespostaInvalida(RuntimeError):
    """O LLM não devolveu, após as tentativas, uma resposta utilizável (JSON/Schema)."""


@dataclass(frozen=True)
class SegmentoLocalizado:
    pagina: int
    char_inicio: int
    char_fim: int
    trecho: str


@dataclass
class EvidenciaBruta:
    papeis: list[str]
    descricao: str
    segmentos: list[SegmentoLocalizado]


@dataclass
class ResultadoExtracao:
    evidencias: list[EvidenciaBruta]
    evento_classe: list[str]
    classe_origem: str                  # llm | normalizada | fallback_outro
    descricao_outro: str | None = None  # só log/harness (decisão 29): nunca vai ao contrato
    rejeitadas: list[dict] = field(default_factory=list)
    tentativas: int = 0
    reparos: int = 0


# ------------------------------------------------------------------------------------------------ schemas
def schema_resposta(taxonomia: Taxonomia) -> dict:
    return {
        "type": "object", "additionalProperties": False, "required": ["evento_classe", "evidencias"],
        "properties": {
            "evento_classe": {
                "type": "object", "additionalProperties": False, "required": ["codigos"],
                "properties": {
                    "codigos": {"type": "array", "minItems": 1, "maxItems": 3, "uniqueItems": True,
                                "items": {"enum": taxonomia.codigos}},
                    "descricao_outro": {"type": "string", "maxLength": 120}}},
            "evidencias": {"type": "array", "items": _schema_evidencia()}}}


def schema_reparo() -> dict:
    return {"type": "object", "additionalProperties": False, "required": ["evidencias"],
            "properties": {"evidencias": {"type": "array", "items": _schema_evidencia()}}}


def _schema_evidencia() -> dict:
    return {
        "type": "object", "additionalProperties": False, "required": ["papeis", "descricao", "segmentos"],
        "properties": {
            "papeis": {"type": "array", "minItems": 1, "maxItems": 3, "uniqueItems": True, "items": {"enum": PAPEIS}},
            "descricao": {"type": "string", "minLength": 1, "maxLength": MAX_DESCRICAO},
            "segmentos": {
                "type": "array", "minItems": 1, "maxItems": MAX_SEGMENTOS,
                "items": {"type": "object", "additionalProperties": False, "required": ["pagina", "inicio", "fim"],
                          "properties": {"pagina": {"type": "integer", "minimum": 1},
                                         "inicio": {"type": "string", "minLength": 1},
                                         "fim": {"type": "string", "minLength": 1}}}}}}


# ------------------------------------------------------------------------------------------------ prompt
def montar_mensagens(taxonomia: Taxonomia, textos_paginas: list[str], categoria: str | None, assunto: str | None,
                     tabelas_layout: list[tuple[int, str]] | None = None) -> list[dict]:
    """Mensagens do prompt. `textos_paginas[i]` é o texto normalizado da página i+1 (o mesmo que serve de base
    aos offsets); `tabelas_layout` = [(pagina, texto alinhado)] só como apoio de leitura."""
    partes = [f"Categoria: {categoria or 'não informada'}\nAssunto declarado pela companhia: {assunto or 'não informado'}",
              "TAXONOMIA DE EVENTOS (use exatamente estes códigos)\n" + taxonomia.texto_para_prompt(),
              "DOCUMENTO (texto das páginas; cite SOMENTE daqui)"]
    for n, texto in enumerate(textos_paginas, 1):
        partes.append(f"=== PÁGINA {n} ===\n{texto}")
    if tabelas_layout:
        partes.append("LEITURAS ALINHADAS DE TABELAS (apenas apoio de leitura para entender linhas e colunas; NÃO "
                      "cite este bloco: os trechos vêm sempre do texto das páginas acima)")
        for n, layout in tabelas_layout:
            partes.append(f"[Tabela na página {n}]\n{layout}")
    return [{"role": "system", "content": SISTEMA}, {"role": "user", "content": "\n\n".join(partes)}]


def prompt_hash(taxonomia: Taxonomia) -> str:
    """Hash das partes ESTÁTICAS do prompt (instruções, taxonomia e schema): muda se qualquer uma mudar."""
    base = json.dumps({"sistema": SISTEMA, "reparo": REPARO, "taxonomia": taxonomia.id,
                       "classes": list(taxonomia.classes), "regras": list(taxonomia.regras_de_uso),
                       "schema": schema_resposta(taxonomia)}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------------------------ resposta
def _json_da_resposta(bruto: str):
    texto = bruto.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", texto, flags=re.S)
    return json.loads(m.group(1) if m else texto)


def _erros_schema(validador: Draft202012Validator, obj) -> list[str]:
    return [f"{'/'.join(map(str, e.absolute_path)) or '(raiz)'}: {e.message}" for e in validador.iter_errors(obj)]


def validar_evidencia(item: dict, textos_paginas: list[str]) -> tuple[EvidenciaBruta | None, list[str]]:
    """Localiza os trechos por âncora e confere a descrição. Devolve (evidência, erros); erros vazio = ok."""
    erros, segmentos = [], []
    for k, s in enumerate(item["segmentos"], 1):
        n = s["pagina"]
        if not 1 <= n <= len(textos_paginas):
            erros.append(f"segmento {k}: a página {n} não existe (o documento tem {len(textos_paginas)})")
            continue
        try:
            a, b = ancoras.localizar(textos_paginas[n - 1], s["inicio"], s["fim"])
        except ancoras.AncoraErro as exc:
            erros.append(f"segmento {k} (página {n}): {exc}")
            continue
        trecho = textos_paginas[n - 1][a:b]
        if segment.idioma_do_texto(trecho) == "en":
            erros.append(f"segmento {k} (página {n}): o trecho está em inglês; cite só o texto em português")
            continue
        segmentos.append(SegmentoLocalizado(n, a, b, trecho))
    if erros:
        return None, erros
    unicos = sorted({(s.pagina, s.char_inicio, s.char_fim): s for s in segmentos}.values(),
                    key=lambda s: (s.pagina, s.char_inicio))
    erros = rules.conferir_descricao(item["descricao"], [s.trecho for s in unicos])
    if erros:
        return None, erros
    return EvidenciaBruta(list(item["papeis"]), item["descricao"].strip(), unicos), []


def _classe(obj: dict, validador_classe: Draft202012Validator) -> tuple[list[str] | None, str | None, str]:
    """(codigos, descricao_outro, origem). `outro` combinado com outros códigos é normalizado (some o `outro`)."""
    cl = obj.get("evento_classe")
    if cl is None or _erros_schema(validador_classe, cl):
        return None, None, "fallback_outro"
    codigos, origem = list(cl["codigos"]), "llm"
    if CODIGO_OUTRO in codigos and len(codigos) > 1:
        codigos, origem = [c for c in codigos if c != CODIGO_OUTRO], "normalizada"
    descricao_outro = cl.get("descricao_outro") if CODIGO_OUTRO in codigos else None
    return codigos, descricao_outro, origem


def _ler(bruto: str, v_evid: Draft202012Validator, v_classe: Draft202012Validator | None):
    """(obj, erros das evidências, erros da classe). `v_classe=None` = resposta de reparo (sem classe)."""
    try:
        obj = _json_da_resposta(bruto)
    except json.JSONDecodeError as exc:
        return None, [f"JSON inválido ({exc})"], []
    if not isinstance(obj, dict):
        return None, ["a resposta não é um objeto JSON"], []
    erros_ev = _erros_schema(v_evid, obj["evidencias"]) if "evidencias" in obj else ["falta o campo 'evidencias'"]
    erros_cl = []
    if v_classe is not None:
        erros_cl = _erros_schema(v_classe, obj["evento_classe"]) if "evento_classe" in obj else ["falta 'evento_classe'"]
    return obj, erros_ev, erros_cl


def extrair(llm: ClienteLLM, mensagens: list[dict], taxonomia: Taxonomia, textos_paginas: list[str], *,
            max_tentativas_formato: int = 3, max_reparos: int = 1) -> ResultadoExtracao:
    """Chama o LLM, valida e repara. Levanta RespostaInvalida se as EVIDÊNCIAS não vierem em formato utilizável.
    Classe do evento inválida após as tentativas não derruba nada: vira ["outro"] (origem `fallback_outro`)."""
    schema = schema_resposta(taxonomia)
    v_evid = Draft202012Validator(schema["properties"]["evidencias"])
    v_classe = Draft202012Validator(schema["properties"]["evento_classe"])
    historico = list(mensagens)
    tentativas, obj, erros_ev, erros_cl = 0, None, ["sem resposta"], []
    for tentativas in range(1, max_tentativas_formato + 1):
        bruto = llm.completar(historico, schema)
        obj, erros_ev, erros_cl = _ler(bruto, v_evid, v_classe)
        if not erros_ev and not erros_cl:
            break
        if tentativas < max_tentativas_formato:
            motivo = "; ".join(erros_ev + erros_cl)
            historico += [{"role": "assistant", "content": bruto},
                          {"role": "user", "content": REFORMATAR.format(erro=motivo)}]
    if erros_ev:
        raise RespostaInvalida(f"resposta do LLM inválida após {tentativas} tentativas: {'; '.join(erros_ev)}")

    codigos, descricao_outro, origem = _classe(obj, v_classe) if not erros_cl else (None, None, "fallback_outro")
    finais: list[EvidenciaBruta] = []
    pendentes, rejeitadas, reparos = list(obj["evidencias"]), [], 0
    while True:
        falhas = []
        for item in pendentes:
            ev, erros = validar_evidencia(item, textos_paginas)
            if ev:
                finais.append(ev)
            else:
                falhas.append((item, erros))
        if not falhas or reparos >= max_reparos:
            rejeitadas = [{"descricao": it["descricao"][:160], "erros": er} for it, er in falhas]
            break
        reparos += 1
        lista = "\n".join(f"- evidência cuja descrição começa com {it['descricao'][:80]!r}: " + " | ".join(er)
                          for it, er in falhas)
        historico += [{"role": "assistant", "content": json.dumps({"evidencias": [it for it, _ in falhas]},
                                                                  ensure_ascii=False)},
                      {"role": "user", "content": REPARO.format(lista=lista)}]
        novo, erros_reparo, _ = _ler(llm.completar(historico, schema_reparo()), v_evid, None)
        if erros_reparo:
            rejeitadas = [{"descricao": it["descricao"][:160], "erros": er + ["o reparo veio inválido"]}
                          for it, er in falhas]
            break
        pendentes = list(novo["evidencias"])
    finais.sort(key=lambda e: (e.segmentos[0].pagina, e.segmentos[0].char_inicio))
    return ResultadoExtracao(finais, codigos or [CODIGO_OUTRO], origem, descricao_outro, rejeitadas, tentativas, reparos)
