"""Extrator de evidências com LLM: o modelo lê o documento INTEIRO e escreve as evidências (só descrições).

O LLM NÃO cita trechos: devolve, para cada evidência, `papeis` e uma `descricao` autossuficiente (a etapa seguinte
não lê o documento), e a classe do evento. O código confere a descrição (todo número e toda data dela precisa existir
no texto do documento), acha os trechos de apoio (apoio.py) e rejeita o que não fechar. Número financeiro nunca vem
do modelo sem conferência.

Saída controlada (modelos pequenos repetem e estouram o limite de tokens): no máximo `MAX_EVIDENCIAS` evidências, cada
descrição com no máximo `MAX_DESCRICAO` caracteres, tudo no schema da resposta; `max_tokens` proporcional ao documento;
e, se a resposta vier CORTADA por tamanho, a nova tentativa pede uma resposta menor em vez de repetir o mesmo pedido.

Fluxo: chamada única com o documento inteiro -> validação do formato (JSON Schema) -> conferência das descrições ->
no máximo `max_reparos` chamadas pedindo SÓ as evidências rejeitadas corrigidas -> o que continuar inválido é
descartado e registrado no diagnóstico (nunca vai ao contrato). A ordem das evidências é a que o LLM devolveu (da mais
importante para a menos importante).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from jsonschema import Draft202012Validator

from . import apoio, segment
from .llm import ClienteLLM
from .taxonomia import CODIGO_OUTRO, Taxonomia

PAPEIS = ["fato_evento", "quantificacao", "impacto_declarado", "mitigacao", "condicao_ou_incerteza", "prazo"]
MAX_EVIDENCIAS = 12          # limite do schema; o prompt manda escolher as mais importantes, não as primeiras
DESCRICAO_ALVO = 400         # pedido no prompt (~4 linhas, 1 a 3 frases)
MAX_DESCRICAO = 500          # teto no schema (folga para o modelo terminar a frase)
MAX_EVIDENCIAS_REDUZIDO = 6  # pedido da nova tentativa quando a resposta foi cortada por tamanho
DESCRICAO_REDUZIDA = 250
CARACTERES_POR_TOKEN = 3     # estimativa grosseira para português
MIN_MAX_TOKENS = 600
FOLGA_TOKENS = 300


def max_tokens_para(total_caracteres: int) -> int:
    """Saída máxima pedida para um documento: proporcional ao tamanho dele (a resposta é um resumo, nunca maior que
    o documento). O cliente ainda respeita o teto `max_tokens` da config."""
    return max(MIN_MAX_TOKENS, total_caracteres // CARACTERES_POR_TOKEN + FOLGA_TOKENS)


def sistema(max_evidencias: int = MAX_EVIDENCIAS, descricao_alvo: int = DESCRICAO_ALVO) -> str:
    return f"""Você é o agente de EVIDÊNCIAS do RiskLens CVM. Você lê UM documento público de companhia aberta \
(Fato Relevante etc.) e escreve as evidências que a etapa seguinte, de análise financeira, vai usar. IMPORTANTE: a \
etapa seguinte NÃO lê o documento; ela lê só as suas descrições. Você NÃO interpreta risco, NÃO avalia se algo é bom \
ou ruim, NÃO calcula e NÃO recomenda nada.

COMO TRABALHAR
1. Leia o documento INTEIRO antes de responder.
2. Separe o que é mais importante para entender o evento e medir o seu tamanho: o que aconteceu, foi decidido ou \
anunciado; valores, percentuais e quantidades; datas e prazos; condições e incertezas; efeitos declarados sobre \
operação, ativos ou resultado; medidas para conter o problema.
3. Crie no máximo {max_evidencias} evidências. Se o documento tiver mais informação do que isso, escolha as mais \
importantes e reúna informações do mesmo assunto numa só evidência. Não pare nas primeiras informações que aparecerem: \
o documento todo conta.
4. Liste as evidências da MAIS importante para a MENOS importante.

O QUE É UMA EVIDÊNCIA
Um dado ou fato do documento, escrito por você. Cada evidência tem:
- "papeis": de 1 a 3 papéis (o primeiro é o principal), entre: fato_evento (o que aconteceu, foi decidido ou \
anunciado), quantificacao (o TAMANHO do evento ou do impacto, financeiro ou físico: R$, %, toneladas, linhas \
paradas, dias), impacto_declarado (informa ou nega efeito sobre operação, ativos ou resultado), mitigacao (ações \
para conter o problema), condicao_ou_incerteza (depende de algo, está pendente, é "eventual" ou sujeito a aprovação), \
prazo (quando, até quando, por quanto tempo). Papel é navegação, não conclusão: nenhum papel diz se é bom ou ruim.
- "descricao": texto AUTOSSUFICIENTE de até {descricao_alvo} caracteres (de 1 a 3 frases, no máximo 4 linhas), com as \
suas palavras, que reúne tudo o que importa daquele ponto do documento: quem (empresa, segmento, ativo), o quê, quanto \
(números e unidades), quando (datas e períodos) e condições. A etapa seguinte só tem esta descrição: não deixe de fora \
número, data ou condição relevante e diga a que empresa, segmento, período ou tabela cada número se refere. Regras: \
(a) NUNCA copie frases ou parágrafos inteiros do documento: resuma; \
(b) só reformule, sem avaliar, comparar ou concluir (nada de "abaixo da faixa", "piora", "risco", "relevante"); \
(c) copie números e datas EXATAMENTE como aparecem no documento ("34,0%", "R$ 4.100,0 milhões", "16 de dezembro de \
2024"); não invente, converta nem arredonde número; não escreva dígito que não esteja no documento (escreva "primeiro \
semestre" por extenso, não "1º semestre"); \
(d) escreva faixas como "de X a Y" ou "entre X e Y"; \
(e) para tabelas use a LEITURA ALINHADA (fornecida como apoio) para associar rótulos e números corretamente; \
(f) escreva somente em português (nunca a versão em inglês).

O QUE NÃO VIRA EVIDÊNCIA
Avisos legais, declarações prospectivas genéricas, perfil da empresa, contatos, assinaturas e dados de rodapé ou de \
cadastro (CNPJ, NIRE, endereço). Na dúvida sobre a relevância de um dado do evento, crie a evidência com o papel \
fato_evento.

CLASSE DO EVENTO
Classifique o EVENTO que o documento reporta usando a taxonomia fornecida (de 1 a 3 códigos; o primeiro é o \
principal). Se nenhuma classe descreve razoavelmente o evento, use "outro" (não force um encaixe e não combine \
"outro" com outros códigos). Só quando usar "outro", preencha "descricao_outro" com uma frase curta (até 80 \
caracteres) dizendo que evento foi.

Responda SOMENTE com um objeto JSON no formato pedido, sem texto antes ou depois."""


SISTEMA = sistema()

REPARO = """Algumas evidências da sua resposta foram REJEITADAS pelo código:
{lista}

Reemita SOMENTE essas evidências, corrigidas, no mesmo formato ({{"evidencias": [...]}}). Se a descrição trouxe \
número ou data que não está no texto do documento, reescreva a descrição só com números e datas que aparecem no \
documento, exatamente como aparecem (ou tire o número). Se uma evidência não puder ser corrigida, omita-a."""

REFORMATAR = """Sua resposta não pôde ser usada: {erro}
Responda de novo, SOMENTE com o objeto JSON no formato pedido."""

REDUZIR = """Sua resposta anterior foi CORTADA por ser grande demais. Responda de novo, mais curta: no máximo \
{max_evidencias} evidências (as mais importantes, da mais para a menos importante), cada descrição com no máximo \
{descricao} caracteres, sem repetir frases. Responda SOMENTE com o objeto JSON no formato pedido."""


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
    segmentos: list[SegmentoLocalizado]   # trechos de APOIO achados por código (apoio.py); podem ser vazios


@dataclass
class ResultadoExtracao:
    evidencias: list[EvidenciaBruta]
    evento_classe: list[str]
    classe_origem: str                  # llm | normalizada | fallback_outro
    descricao_outro: str | None = None  # só log/harness (decisão 29): nunca vai ao contrato
    rejeitadas: list[dict] = field(default_factory=list)
    tentativas: int = 0
    reparos: int = 0
    respostas_cortadas: int = 0         # respostas que pararam por tamanho (finish_reason = length)


# ------------------------------------------------------------------------------------------------ schemas
def schema_resposta(taxonomia: Taxonomia, max_evidencias: int = MAX_EVIDENCIAS,
                    max_descricao: int = MAX_DESCRICAO) -> dict:
    return {
        "type": "object", "additionalProperties": False, "required": ["evento_classe", "evidencias"],
        "properties": {
            "evento_classe": {
                "type": "object", "additionalProperties": False, "required": ["codigos"],
                "properties": {
                    "codigos": {"type": "array", "minItems": 1, "maxItems": 3, "uniqueItems": True,
                                "items": {"enum": taxonomia.codigos}},
                    "descricao_outro": {"type": "string", "maxLength": 120}}},
            "evidencias": {"type": "array", "maxItems": max_evidencias, "items": _schema_evidencia(max_descricao)}}}


def schema_reparo() -> dict:
    return {"type": "object", "additionalProperties": False, "required": ["evidencias"],
            "properties": {"evidencias": {"type": "array", "maxItems": MAX_EVIDENCIAS,
                                          "items": _schema_evidencia(MAX_DESCRICAO)}}}


def _schema_evidencia(max_descricao: int = MAX_DESCRICAO) -> dict:
    return {
        "type": "object", "additionalProperties": False, "required": ["papeis", "descricao"],
        "properties": {
            "papeis": {"type": "array", "minItems": 1, "maxItems": 3, "uniqueItems": True, "items": {"enum": PAPEIS}},
            "descricao": {"type": "string", "minLength": 1, "maxLength": max_descricao}}}


# ------------------------------------------------------------------------------------------------ prompt
def montar_mensagens(taxonomia: Taxonomia, textos_paginas: list[str], categoria: str | None, assunto: str | None,
                     tabelas_layout: list[tuple[int, str]] | None = None) -> list[dict]:
    """Mensagens do prompt. `textos_paginas[i]` é o texto normalizado da página i+1; `tabelas_layout` =
    [(pagina, texto alinhado)] só como apoio de leitura."""
    partes = [f"Categoria: {categoria or 'não informada'}\nAssunto declarado pela companhia: {assunto or 'não informado'}",
              "TAXONOMIA DE EVENTOS (use exatamente estes códigos)\n" + taxonomia.texto_para_prompt(),
              "DOCUMENTO (texto das páginas; escreva as descrições SOMENTE com o que está aqui)"]
    for n, texto in enumerate(textos_paginas, 1):
        partes.append(f"=== PÁGINA {n} ===\n{texto}")
    if tabelas_layout:
        partes.append("LEITURAS ALINHADAS DE TABELAS (apenas apoio de leitura para entender linhas e colunas; NÃO "
                      "copie linhas deste bloco: números e datas valem como estão no texto das páginas acima)")
        for n, layout in tabelas_layout:
            partes.append(f"[Tabela na página {n}]\n{layout}")
    return [{"role": "system", "content": SISTEMA}, {"role": "user", "content": "\n\n".join(partes)}]


def prompt_hash(taxonomia: Taxonomia) -> str:
    """Hash das partes ESTÁTICAS do prompt (instruções, taxonomia e schema): muda se qualquer uma mudar."""
    base = json.dumps({"sistema": SISTEMA, "reparo": REPARO, "reduzir": REDUZIR, "taxonomia": taxonomia.id,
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


def validar_evidencia(item: dict, candidatos: list[segment.Segmento],
                      textos_paginas: list[str] | None = None) -> tuple[EvidenciaBruta | None, list[str]]:
    """Confere a descrição (todo número e toda data dela existem no texto do documento) e acha os trechos de apoio.
    Devolve (evidência, erros); erros vazio = ok."""
    trechos, erros = apoio.localizar_apoio(item["descricao"], candidatos, textos_paginas)
    if erros:
        return None, erros
    segmentos = [SegmentoLocalizado(c.pagina, c.char_inicio, c.char_fim, c.trecho) for c in trechos]
    return EvidenciaBruta(list(item["papeis"]), item["descricao"].strip(), segmentos), []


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


def _pedido_reduzido(mensagens: list[dict]) -> list[dict]:
    """Nova tentativa depois de uma resposta CORTADA: o pedido original mais a instrução de responder menos. A
    resposta quebrada NÃO volta na conversa (seria um monte de tokens de lixo na entrada)."""
    pedido = REDUZIR.format(max_evidencias=MAX_EVIDENCIAS_REDUZIDO, descricao=DESCRICAO_REDUZIDA)
    return list(mensagens[:-1]) + [{"role": mensagens[-1]["role"], "content": mensagens[-1]["content"] + "\n\n" + pedido}]


def extrair(llm: ClienteLLM, mensagens: list[dict], taxonomia: Taxonomia, candidatos: list[segment.Segmento], *,
            textos_paginas: list[str] | None = None, max_tentativas_formato: int = 3, max_reparos: int = 1,
            max_tokens: int | None = None) -> ResultadoExtracao:
    """Chama o LLM, valida e repara. `candidatos` = frases e tabelas do corpo em português (segment.segmentar), de
    onde saem os trechos de apoio; `textos_paginas` = texto de todas as páginas (onde o número da descrição pode existir fora do corpo). Levanta RespostaInvalida se as EVIDÊNCIAS não vierem em formato utilizável.
    Classe do evento inválida após as tentativas não derruba nada: vira ["outro"] (origem `fallback_outro`)."""
    schema = schema_resposta(taxonomia)
    v_evid = Draft202012Validator(schema["properties"]["evidencias"])
    v_classe = Draft202012Validator(schema["properties"]["evento_classe"])
    limite = {"max_tokens": max_tokens} if max_tokens else {}
    historico, schema_atual = list(mensagens), schema
    tentativas, obj, erros_ev, erros_cl, cortadas = 0, None, ["sem resposta"], [], 0
    for tentativas in range(1, max_tentativas_formato + 1):
        bruto = llm.completar(historico, schema_atual, **limite)
        cortada = getattr(llm, "ultimo_finish_reason", None) == "length"
        obj, erros_ev, erros_cl = _ler(bruto, v_evid, v_classe)
        if not erros_ev and not erros_cl:
            break
        cortadas += cortada
        if tentativas < max_tentativas_formato:
            if cortada:
                historico = _pedido_reduzido(mensagens)
                schema_atual = schema_resposta(taxonomia, MAX_EVIDENCIAS_REDUZIDO, DESCRICAO_REDUZIDA)
            else:
                motivo = "; ".join(erros_ev + erros_cl)
                historico += [{"role": "assistant", "content": bruto},
                              {"role": "user", "content": REFORMATAR.format(erro=motivo)}]
    if erros_ev:
        raise RespostaInvalida(f"resposta do LLM inválida após {tentativas} tentativas: {'; '.join(erros_ev)}")

    codigos, descricao_outro, origem = _classe(obj, v_classe) if not erros_cl else (None, None, "fallback_outro")
    total = len(obj["evidencias"])
    finais: list[tuple[int, EvidenciaBruta]] = []     # (posição na resposta = ordem de importância, evidência)
    pendentes, rejeitadas, reparos = list(enumerate(obj["evidencias"])), [], 0
    while True:
        falhas = []
        for pos, item in pendentes:
            ev, erros = validar_evidencia(item, candidatos, textos_paginas)
            if ev:
                finais.append((pos, ev))
            else:
                falhas.append((pos, item, erros))
        if not falhas or reparos >= max_reparos:
            rejeitadas = [{"descricao": it["descricao"][:160], "erros": er} for _, it, er in falhas]
            break
        reparos += 1
        lista = "\n".join(f"- evidência cuja descrição começa com {it['descricao'][:80]!r}: " + " | ".join(er)
                          for _, it, er in falhas)
        historico += [{"role": "assistant", "content": json.dumps({"evidencias": [it for _, it, _ in falhas]},
                                                                  ensure_ascii=False)},
                      {"role": "user", "content": REPARO.format(lista=lista)}]
        novo, erros_reparo, _ = _ler(llm.completar(historico, schema_reparo(), **limite), v_evid, None)
        if erros_reparo:
            rejeitadas = [{"descricao": it["descricao"][:160], "erros": er + ["o reparo veio inválido"]}
                          for _, it, er in falhas]
            break
        posicoes = [pos for pos, _, _ in falhas]   # a i-ésima corrigida volta à posição da i-ésima rejeitada
        pendentes = [(posicoes[k] if k < len(posicoes) else total + k, item) for k, item in enumerate(novo["evidencias"])]
    finais.sort(key=lambda par: par[0])
    return ResultadoExtracao([ev for _, ev in finais], codigos or [CODIGO_OUTRO], origem, descricao_outro, rejeitadas,
                             tentativas, reparos, cortadas)
