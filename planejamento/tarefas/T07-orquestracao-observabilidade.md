# T07 — Orquestrar os agentes e registrar as execuções

- **Status:** A FAZER
- **Prioridade:** P0
- **Dependências:** T04, T05, T06

## Objetivo

Integrar os três agentes e as ferramentas em uma máquina de estados observável, reproduzível e resistente a falhas.

## Trabalho

- [ ] Definir estados: recebido, contextualizado, analisado, cenarizado, verificado, aprovado, abstido e falhou.
- [ ] Implementar transições, timeout, limite de tentativas e política de retorno.
- [ ] Persistir entradas, saídas, versões, seeds, duração, tokens, custos e exceções.
- [ ] Garantir idempotência por evento, data de corte, snapshot e configuração.
- [ ] Congelar a decisão aprovada antes de enviar o caso ao avaliador.
- [ ] Permitir execução simulada com fixtures antes de ligar modelos locais.
- [ ] Criar testes de contrato, integração, recuperação e concorrência.
- [ ] Expor métricas e rastreamento por `run_id`.

## Entregáveis

- workflow executável;
- armazenamento de estado e trilha de execução;
- painéis ou relatórios operacionais;
- testes ponta a ponta.

## Critérios de aceite

- Um evento percorre a cadeia até aprovação, abstenção ou falha explicada.
- Loops são limitados e nenhuma etapa esconde a falha anterior.
- Uma execução pode ser reproduzida com as versões registradas.
- O preço posterior ao evento permanece inacessível até a decisão ser congelada.
