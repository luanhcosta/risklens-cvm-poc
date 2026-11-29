"""Trechos de apoio: o CÓDIGO acha, no texto do documento, onde estão os números e as datas de uma descrição.

O LLM devolve só a `descricao` (sem citar trechos). Para a evidência continuar rastreável, o código procura, entre
as frases e tabelas do corpo em português, os trechos que contêm os números e as datas que a descrição menciona.
Primeiro entram os trechos que CONFIRMAM os valores e as datas da descrição (`rules.valores_da_evidencia` e
`datas_da_evidencia` sobre o corpo todo: o texto explícito de uma frase vem antes de um número nu de tabela); depois,
uma cobertura gulosa completa os números que ainda não têm trecho (a cada passo, o trecho que cobre mais itens ainda
descobertos; empate = o primeiro do documento).
Os trechos são literais (vêm do texto das páginas), mas são APOIO achado por código, não a citação escolhida pelo
modelo: uma descrição sem número nem data não tem apoio (`segmentos` vazio) e um número comum (por exemplo, um ano)
pode casar com uma frase vizinha do mesmo assunto.

Se algum número ou data da descrição não existe em lugar nenhum do documento, a descrição é inválida (o LLM inventou
ou reescreveu o número): devolve o erro, e o extrator pede uma correção. Número que existe no documento mas fora do
corpo em português (assinatura, cabeçalho, versão em inglês: a data do documento costuma estar só na assinatura) é
aceito, só que sem trecho de apoio.
"""

from __future__ import annotations

from . import rules
from .segment import Segmento

CORTE_FICTICIO = "9999-12-31"  # só para reconhecer datas; o aviso de data futura é outra etapa


def itens_da_descricao(descricao: str) -> list[tuple[str, str]]:
    """Números (token inteiro) e datas por extenso que a descrição menciona, sem repetição."""
    itens = [("numero", t) for t in dict.fromkeys(rules.tokens_numericos(descricao))]
    itens += [("data", d["texto"]) for d in rules.extrair_datas(descricao, CORTE_FICTICIO)]
    return list(dict.fromkeys(itens))


def _casa(item: tuple[str, str], trecho: str) -> bool:
    tipo, valor = item
    return rules.contem_numero(trecho, valor) if tipo == "numero" else valor.casefold() in trecho.casefold()


def localizar_apoio(descricao: str, candidatos: list[Segmento],
                    textos_documento: list[str] | None = None) -> tuple[list[Segmento], list[str]]:
    """(trechos de apoio em ordem de documento, erros). `erros` lista cada número ou data da descrição que não
    aparece em nenhum trecho candidato e, se `textos_documento` (texto de todas as páginas) for dado, nem no
    documento inteiro."""
    itens = itens_da_descricao(descricao)
    cobre = [{i for i, item in enumerate(itens) if _casa(item, c.trecho)} for c in candidatos]
    trechos = [c.trecho for c in candidatos]
    confirmam = {v["segmento"] for v in rules.valores_da_evidencia(descricao, trechos)}
    confirmam |= {d["segmento"] for d in rules.datas_da_evidencia(descricao, trechos, CORTE_FICTICIO)}
    escolhidos = sorted(confirmam)
    faltam = set(range(len(itens))).difference(*(cobre[k] for k in escolhidos))
    while faltam:
        melhor = max(range(len(candidatos)), key=lambda k: (len(cobre[k] & faltam), -k), default=None)
        if melhor is None or not cobre[melhor] & faltam:
            break
        escolhidos.append(melhor)
        faltam -= cobre[melhor]
    erros = []
    documento = " ".join(textos_documento) if textos_documento is not None else None
    for i in sorted(faltam):
        if documento is not None and _casa(itens[i], documento):
            continue        # existe no documento, fora do corpo em português: vale, mas sem trecho de apoio
        tipo, valor = itens[i]
        rotulo = "o número" if tipo == "numero" else "a data"
        erros.append(f"{rotulo} {valor!r} da descrição não aparece no texto do documento")
    apoio = sorted((candidatos[k] for k in escolhidos), key=lambda c: (c.pagina, c.char_inicio))
    return apoio, erros
