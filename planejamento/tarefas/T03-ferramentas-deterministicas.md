# T03 — Implementar recuperação e cálculos determinísticos

- **Status:** A FAZER
- **Prioridade:** P0
- **Dependências:** T00, T01

## Objetivo

Fornecer aos agentes ferramentas confiáveis para buscar dados e calcular indicadores sem delegar operações numéricas ao modelo de linguagem.

## Trabalho

- [ ] Criar adaptador point-in-time para documentos, DFP, ITR, FCA, CDA, informes, BCB e preços.
- [ ] Calcular indicadores financeiros com fórmula e unidade explícitas.
- [ ] Calcular exposição de fundos com competência e defasagem visíveis.
- [ ] Calcular retorno ajustado, volatilidade, volume e benchmarks.
- [ ] Implementar calendário de pregões e regra para eventos fora do horário de mercado.
- [ ] Preservar entradas, fórmulas, versão e arredondamento de cada cálculo.
- [ ] Tratar moeda, dado ausente, ajuste corporativo e cobertura insuficiente.
- [ ] Criar testes unitários, de propriedade e reconciliação com a camada bruta.

## Entregáveis

- biblioteca ou serviços de ferramentas;
- contratos de entrada e saída;
- suíte de testes;
- relatório de reconciliação e exceções.

## Critérios de aceite

- Casos conhecidos têm erro numérico zero dentro da precisão definida.
- A mesma entrada e versão geram o mesmo resultado.
- Toda saída mostra fonte, data válida, unidade e fórmula.
- Nenhuma ferramenta consulta dados posteriores a `as_of` durante a inferência.
