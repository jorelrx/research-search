# Consolidação da confiabilidade do Acervo

Escopo autorizado: executar as melhorias da revisão arquitetural de 19/10/2026,
preservando dados locais e a separação de camadas. Execução nesta conversa, sem
mudança de arquitetura, migração destrutiva ou regeneração automática de gabaritos.

- [x] Recuperar do histórico os gabaritos e snapshots removidos em `0393798`;
  comparar com os HTMLs disponíveis, sem atualizar as referências.
- [x] Testar e corrigir a reutilização de vetores: conferir identidade do modelo,
  entradas reais e metadados, além da quantidade e dos índices das janelas.
  Pontos legados sem identidade serão recodificados na próxima ingestão executada.
- [x] Substituir o texto por uma transação, sem apagar previamente o livro;
  separar `allow_low_coverage` de `reingest` e testar falhas antes do commit.
  Postgres e Qdrant continuam com consistência eventual, sem transação distribuída.
- [x] Dar às estratégias um prazo global de espera e limites nos adaptadores;
  manter resultados rápidos e limitar tarefas pendentes entre chamadas.
- [x] Entregar notas de rodapé mediante opção explícita da busca HTTP.
- [x] Isolar a seleção de testes `live`, impedir avaliação com gabarito vazio,
  fortalecer o fingerprint do cache e alinhar dependências/documentação.
- [x] Executar testes isolados, contratos, snapshots históricos e revisão do diff;
  registrar separadamente verificações que exigem bancos e modelos reais.
