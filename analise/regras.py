"""Regras garantidas por código (seção 4.1.2, 4.7, 4.9 de analise-financeira.md): nunca decididas pelo LLM/heurística."""

from __future__ import annotations

from datetime import date

# Mapeamento código CVM (poc/contratos/taxonomia_evento.json) -> grupo_severidade interno.
# Proposta própria, ainda não validada por quem calibra o motor quantitativo/T07 (analise-financeira.md, seção 9, item 1).
GRUPO_POR_CODIGO: dict[str, str] = {
    "transferencia_controle_contrato": "societario_governanca",
    "mudanca_controle": "societario_governanca",
    "acordo_acionistas": "societario_governanca",
    "ingresso_saida_socio": "societario_governanca",
    "cancelamento_registro": "societario_governanca",
    "transformacao_ou_dissolucao": "societario_governanca",
    "reorganizacao_societaria": "m_and_a",
    "mudanca_composicao_patrimonio": "financeiro",
    "mudanca_criterios_contabeis": "financeiro",
    "resultado_ou_proventos": "financeiro",
    "modificacao_projecoes": "financeiro",
    "renegociacao_dividas": "divida_liquidez",
    "autorizacao_negociacao_valores": "valores_mobiliarios",
    "plano_opcao_acoes": "valores_mobiliarios",
    "alteracao_direitos_valores": "valores_mobiliarios",
    "desdobramento_grupamento_bonificacao": "valores_mobiliarios",
    "recompra_ou_alienacao_acoes_proprias": "valores_mobiliarios",
    "celebracao_ou_extincao_contrato": "operacional",
    "projeto_aprovacao_alteracao_atraso": "operacional",
    "paralisacao_ou_retomada_operacao": "operacional",
    "tecnologia_ou_recursos": "operacional",
    "recuperacao_judicial_falencia_litigio": "juridico_regulatorio",
    "outro": "outro",
}

# Horizontes padrão por grupo_severidade (dias), usados só quando nenhuma evidência com papel
# "prazo" traz uma data aproveitável. Valores hardcoded, a validar (seção 9, item 4).
HORIZONTE_PADRAO_DIAS: dict[str, int] = {
    "societario_governanca": 20,
    "m_and_a": 30,
    "financeiro": 15,
    "divida_liquidez": 20,
    "valores_mobiliarios": 10,
    "operacional": 10,
    "juridico_regulatorio": 30,
    "outro": 10,
}

LACUNA_POR_PAPEL = {
    "quantificacao": "sem_quantificacao",
    "prazo": "sem_prazo_ou_duracao",
    "impacto_declarado": "sem_impacto_declarado",
    "mitigacao": "sem_mitigacao",
    "condicao_ou_incerteza": "sem_condicao_ou_incerteza",
}


def grupo_severidade(codigos: list[str]) -> tuple[str, list[str]]:
    """(grupo do código principal, grupos dos demais códigos quando diferentes do principal)."""
    principal = GRUPO_POR_CODIGO.get(codigos[0], "outro")
    secundarios = []
    for codigo in codigos[1:]:
        grupo = GRUPO_POR_CODIGO.get(codigo, "outro")
        if grupo != principal and grupo not in secundarios:
            secundarios.append(grupo)
    return principal, secundarios


def horizonte_dias(evidencias: list[dict], data_corte: str) -> tuple[int, bool]:
    """(horizonte em dias, usou_padrao). Usa a data futura mais próxima citada por uma evidência
    com papel "prazo"; sem isso, cai no padrão hardcoded por grupo (chamador decide o grupo)."""
    corte = date.fromisoformat(data_corte)
    candidatas = []
    for ev in evidencias:
        if "prazo" not in ev["papeis"]:
            continue
        for d in ev["datas"]:
            if d["posterior_ao_corte"]:
                candidatas.append(date.fromisoformat(d["iso"]))
    if not candidatas:
        return 0, True
    mais_proxima = min(candidatas)
    return (mais_proxima - corte).days, False


def limites_de(lacunas: list[str], extras: list[str]) -> list[str]:
    vistos: list[str] = []
    for item in [*lacunas, *extras]:
        if item not in vistos:
            vistos.append(item)
    return vistos


def ids_validos(afirmacoes: list[dict], ids_conhecidos: set[str]) -> list[str]:
    """Ids citados em `afirmacoes[].evidencias` que não existem na saída de evidências. Vazio = ok."""
    erros = []
    for a in afirmacoes:
        for eid in a["evidencias"]:
            if eid not in ids_conhecidos:
                erros.append(f"afirmação {a['texto']!r} cita evidência inexistente: {eid}")
    return erros
