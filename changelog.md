# Changelog do fork

Histórico das melhorias de `TheViniAlmeida/session-migrate`. As datas usam
UTC−03:00 (America/Belem). A integração é registrada pelo dia do merge na
branch `next`; desenvolvimento e integração podem ocorrer em dias diferentes.

O histórico do projeto original está em [CHANGELOG.md](CHANGELOG.md).
Versões `.dev` são pré-releases do fork: integração na `next` não significa
publicação no PyPI nem atualização automática das instalações existentes.

## Não integrado — OpenCode 2.5.1 e regravação de resume do Claude 2.1.293

- OpenCode 2.5.1 passa a ser cliente validado exato: detecção de versão,
  `--target-cli-version 2.5.1`, identidade do servidor conectado (OpenChamber),
  auditoria, uso e prova de título nativo. A série 2.3/2.4 continua recusada.
- Exports da 2.5.1 com `parentID`, `time.busy` e contexto `synthetic` são lidos e
  auditados como na 2.2.5. O export frio da 2.5.1 devolve o transfer da 2.2.5 com
  as mesmas mensagens; as duas versões descartam na importação os marcadores de
  runtime `time.busy` e `time.completed` da compactação; filhos são provados pelo export exato, porque a lista
  do CLI só devolve raízes. Escrever pai, contexto nativo do Claude, portabilidade
  revisada e publicação em árvore continuam presos à 2.2.5.
- O limite de tamanho do executável vinculado à operação subiu de 256 MiB para
  512 MiB: o ELF oficial da 2.5.1 tem cerca de 274 MB.
- Novo seletor nativo `opencode-v25` no instalador, no runner e no CI.
- Transcript do Claude 2.1.293 com bloco regravado depois de um resume deixa de
  ser recusado quando cada cópia é a mesma mensagem (mesmos `uuid`, `parentUuid`,
  `type`, `timestamp`, `message` e demais campos), difere só em `slug`, `promptId`,
  `cwd` e `toolUseResult`, e a sequência física repete os originais em ordem.
  Cada cópia omitida é contada como `opaque:duplicate_resume_rewrite_envelope`,
  sem conteúdo; qualquer outra divergência continua erro. Cobertura permanece
  UNKNOWN e a 2.1.293 não ganha autoridade de escrita ou auditoria.
- Sem novos comandos, endpoints ou dependências. Instalação é uma etapa separada.

## 06/11/2026 — DEV22

- Acrescentado suporte revisado ao carrier Claude 2.1.309 `nested_memory` do tipo
  `Project`, com validação fechada do payload e renderização histórica capturada.
- Variantes rendered, cached e raw são preservadas como dados históricos distintos;
  caminhos não são lidos e instruções não viram memória/configuração ativa do destino.
- Preview declara a representação como dados e a ausência de reconciliação entre
  variantes. Seleção compactada comprovada, confirmação separada e arquivo privado
  continuam obrigatórios; cobertura permanece UNKNOWN/PARTIAL.
- Documentada a rota existente `tree review --mode single --no-reviewed-portability`
  para revisar arquivamento parcial de uma chamada aberta sem seleção compactada.
  Ela exige proveniência do inventário; não autoriza fabricar raiz nem executar apply.
- Sem novos comandos, endpoints ou dependências. Instalação é uma etapa separada.

## 06/11/2026 — DEV21

- Corrigida a recusa de catálogo causada por alterações em diretórios irmãos de
  ancestrais de sistema não alteráveis pelo chamador. A exceção de ctime exige
  prova de identidade e ausência de privilégios; arquivos do catálogo, diretórios
  privados e processos com privilégios continuam sob a verificação estrita.
- Sem novos comandos, endpoints ou dependências. Testes de publicação cobrem
  a interferência em `/tmp` sem duplicar importações.
- [Versão, compatibilidade, comandos e limites](docs/dev21-release.md).

## 06/11/2026 — DEV20

- Integrado pela PR23: PNG inline em resultados de ferramenta no modo revisado, com
  preservação dos bytes e vínculo no histórico nativo e política específica.
- Preview deve explicitar que Chat desloca a imagem para USER sem call_id na
  parte de imagem; Responses mantém o vínculo explícito no output.
- PNG inválido, formatos não suportados, animação e erro com imagem permanecem
  recusados. A DEV19 operacional e as sessões funcionais não são modificadas.
- CI: 39 verificações aprovadas após repetição controlada de dois jobs no mesmo
  commit; as falhas iniciais foram preservadas para investigação.
- O fluxo autorizado confirmou 15 novas conversas funcionais (14 DEV19 e uma
  DEV20) e uma conversa anterior preservada. A cópia de teste visual reconheceu
  nove cores fictícias sem ferramentas; a imagem histórica manteve bytes/vínculo.

## 06/11/2026 — DEV19

- Implementada [portabilidade revisada](docs/reviewed-portability.md), opt-in
  com preview de diferenças, confirmação separada e arquivo privado da captura
  original; não equivale a restaurar o runtime Claude no OpenCode.
- Recuperação delimitada de lotes e ferramentas ligados por parent, com folha
  original e proveniência explícita; política v2 nos novos caminhos.
- Controles comprovadamente eliminados pela compactação deixam de bloquear a
  leitura. Controles ativos continuam recusados.
- Corrigida a aceitação indevida de reordenação de chamadas/resultados pela projeção;
  guardas adicionais para mídia, truncamento e ordem de blocos não comprovados.
- No modo estrito, as cinco reproduções ainda param em controles ativos. No modo
  revisado, passaram preparação, importação e retomada em clientes stock com
  provider local roteirizado; isso não certifica o runtime ou as fontes privadas.
- CLI, TUI, dashboard e árvores exibem diferenças e exigem confirmação separada.
  A retomada de árvore preserva o modo e revalida o arquivo histórico de nós
  concluídos; arquivo ausente, alterado ou inseguro bloqueia sem reimportação.
- Integrada pela PR22 com 39 verificações CI aprovadas. API unitária validada
  também em candidatas reais pelo fluxo privado, sem alegar restauração integral
  do runtime ou autorizar mudanças em sessões já funcionais.
- [Escopo, limitações e proposta de próximos passos](docs/claude309-cross-chain-recovery.md).

## 06/11/2026 — DEV18

- Acrescentado contrato fechado de contexto nativo Claude 2.1.309, com seleção
  imutável, carriers tipados e recusa de controles/autoridade sem prova.
- A summary original e os contextos suportados são transportados como mensagens
  sintéticas históricas, sem criar resumo ou checkpoint que corte contexto anterior.
- Árvores novas usam sessões independentes/editáveis por padrão; mapa organizacional
  fica separado de parentID. Modo native-subagent é opt-in; resume legado não muda modo.
- TUI/web validam e vinculam publication_mode. Provas de UI stock, fork público e
  recusa de comunicação entre peers são separadas das provas de API e histórico.
- As cinco fontes privadas de compactação não estão certificadas; faltam shapes
  do recorte ativo. Falha do runtime real de schema continua não reproduzida no stock.
- Entrega do contrato validado autorizada com o diagnóstico real registrado como
  pendência; essa decisão preserva as recusas de entradas não comprovadas.
- Validação local final: 1.372 testes selecionados passaram com pytest 9.1.1 do lock,
  sem falhas/erros/skips; gates nativos e browser executados separadamente.
  Revisões independentes aprovadas no contrato fechado; instalação segue separada.
- [Contrato, comandos, provas e limites](docs/native-claude-context.md).

## 05/11/2026 — DEV17

- Adicionado [contrato limitado de leitura Claude Desktop 2.1.309](docs/claude-desktop-309.md)
  para migração individual e árvore, sem alterar versões nos arquivos nem
  certificar emissão nativa, completude ou uso de tokens nessa versão.
- Cópias de mensagens/attachments e system/stop_hook_summary com conteúdo
  e ancestrais idênticos admitem
  diferenças apenas em cwd/slug/promptId/toolUseResult. Cada envelope omitido
  fica contabilizado; o hash e a contagem físicos são preservados.
- Cópias tardias não rebobinam a mensagem final. Cwd conflitante exige destino
  explícito; ancestrais ausentes, ciclos e conteúdo/vínculos conflitantes são recusados.
- Mantida cobertura UNKNOWN com fidelidade parcial para envelopes omitidos;
  preparado registro de projeção/ledger para essa origem sem promovê-la a FULL.
- Validação local: 668 testes selecionados passaram, incluindo dois gates nativos
  OpenCode 2.2.5 em isolamento e revisão independente. Os cinco casos com
  compactação não reconstruída continuam explicitamente recusados.
- Adicionada prova versionada para arquivamento de chamadas realmente abertas
  em árvores revisadas para OpenCode 2.2.5. Valida erro ImportedIncompleteTool
  bruto e relação gerada independente, exige confirmação de perdas e conserva
  UNKNOWN/PARTIAL sem certificado/FULL. A política padrão continua estrita;
  órfãos, duplicidades e identidades conflitantes continuam recusados.
- Nenhum comando ou endpoint novo; o fluxo de árvore existente usa a versão
  real 2.1.309 e exige confirmação das limitações. A atualização da instalação
  é separada da publicação desta versão.

## 05/11/2026 — DEV16

- Consolidada a [referência da atualização](docs/dev16-release.md) com versão,
  compatibilidade, comandos, endpoints HTTP, campos e limites; README e guia
  do dashboard atualizados.

- DEV15 foi um candidato preparado, sem ativação; a entrega final inclui a
  aceitação de versões Claude conhecidas misturadas, preservando UNKNOWN.

- Implementada migração de árvores persistentes para OpenCode 2.2.5: seleção de
  sessão/subárvore/árvore, IDs novos estáveis, títulos e importação pai antes das filhas.
- Adicionados CLI `tree`, árvore visual na TUI via Ctrl+T e fluxo opcional no
  dashboard com `--allow-tree --allow-publish`, usando o mesmo núcleo.
- Criados diário coordenador e operações por nó no ledger, com confirmação única,
  cancelamento observável e retomada explícita de nós comprovadamente não iniciados.
- Fortalecida a retomada: confere origem, opções, artefato e destino no ledger real;
  revalida nós publicados durante toda a operação e registra hashes de cada tentativa.
- Adicionada leitura Codex `.jsonl.zst` e `history_base`, incluindo arquivo físico
  de revert, forks e attached, com limites de expansão, raiz e captura consistente.
- Catálogo, descoberta, inspeção, prévia, auditoria e handoff usam os mesmos bytes
  materializados. JSON ambíguo e fonte fora do root são recusados antes da projeção.
- Mantido UNKNOWN para contexto privado ancestral fora do escopo; parentID
  organizacional e cobertura parcial não promovem prova de fork, FULL ou update.
- Publicados guia de uso, schema e exemplo do inventário compacto. Vínculos Claude
  não persistidos são declarados explicitamente, sem heurística de texto ou título.

- Integrada a [PR #19](https://github.com/TheViniAlmeida/session-migrate/pull/19)
  após revisão independente e **38 checks de CI aprovados**. O job Python 3.11
  foi repetido após `proof_unavailable` em um teste antigo de catálogo; passou
  sem alterar as guardas.
- Instalada a DEV16 primeiro no operador e depois na compartilhada, com backups
  verificados, 91 arquivos conferidos e as mesmas 15 dependências/pip preservados.
- QA instalado: 533 casos únicos validados em cada prefixo. Em cada rodada,
  532 passaram e um caso da TUI expirou; o mesmo caso passou isoladamente, com
  o mesmo código e limite. As evidências iniciais foram preservadas.
- Sete contas passaram em 42 verificações CLI, sete imports e 14 versões efetivas;
  revisão independente pós-instalação aprovada. Candidato DEV15 não foi ativado.

## 05/11/2026 — DEV14

- Adicionado suporte ao OpenCode 2.2.5 na migração e nas APIs públicas,
  preservando os contratos 2.0/2.1 e a auditoria conservativa de campos privados.
- Validados import/export standalone e conectado, autenticação, identidade do
  backend, listagem de sessões/mensagens e retomada de filha persistente.
- Adicionados Claude Code 2.1.317/2.1.318 e Codex 0.166.0 às versões exatas
  comprovadas, mantendo as versões e os escritores anteriores.
- Corrigida a classificação de contexto tipado do Codex com metadata de
  proveniência; ele não vira mensagem do usuário. Uso permanece separado por
  escopo, com campos desconhecidos explícitos.
- Mantidas as limitações do leitor offline Codex para rollouts comprimidos e
  históricos dependentes de `history_base`; os testes do cliente nativo não
  promovem esses formatos a fontes suportadas pelo migrador.
- Acrescentados gates atuais ao CI e OpenCode 2.2.5 à matriz nativa da TUI.
- Documentados esquema e plano para árvores de sessões persistentes,
  prioritariamente Claude → OpenCode, com vínculos comprovados ou declaração
  manual explícita. A migração automática de árvores ainda não está habilitada.

- Instalada a DEV14 primeiro no operador e depois na instalação compartilhada,
  com backup verificado e revisão independente pós-instalação aprovada.
- QA do pacote instalado: 295 testes passaram no operador; na compartilhada,
  294 passaram e um teste da TUI expirou. O mesmo caso passou isoladamente,
  sem alteração do aplicativo ou do limite de espera; evidência inicial preservada.
- Validadas sete contas: 42 verificações CLI, sete imports e 14 versões efetivas.
  Conferidos 84 arquivos; 15 dependências, pip e links globais preservados.
- Integrada a [PR #18](https://github.com/TheViniAlmeida/session-migrate/pull/18)
  após **38 checks de CI aprovados**. O worker do teste de API passou a usar
  um interpretador disponível dentro do isolamento do runner.

## 21/10/2026 — DEV13

- Adicionado suporte testado a Claude Code 2.1.303/2.1.306 e Codex 0.163.0,
  preservando os contratos e as provas das versões anteriores.
- Corrigido o leitor Codex para distinguir contexto interno tipado de mensagem
  do usuário ao retomar histórico legacy com cliente recente; texto XML
  legítimo do usuário permanece intacto.
- Corrigida a seleção Claude que podia atravessar uma conversa de subagente
  quando indicada por `last-prompt`; agora a operação recusa essa seleção.
- Alinhadas versões aceitas em projeções, emissão USER e extração de uso.
  Cache de escrita usa contador explícito e os escopos permanecem separados.
- Imagens Codex referenciadas somente por `file_id` geram perda explícita.
  Contextos privados e campos desconhecidos continuam sob auditoria conservativa.
- Publicação Claude com namespace customizado é recusada antes da escrita,
  pois a prova nativa não confirmou persistência retomável nesse modo.
- Adicionados gates nativos separados para clientes atuais, sem flags de
  bypass, em repositórios e diretórios descartáveis com provedor simulado.

- Instalada a DEV13 primeiro no operador e depois na instalação compartilhada;
  **194 testes passaram em cada instalação**, sem skips, usando o wheel final.
- Validadas sete contas: 42 verificações CLI, sete imports de core/TUI/web e
  14 versões efetivas. Backups conferidos; 15 dependências, shared pip e links
  globais preservados. Revisão independente pós-instalação aprovada.
- Validados 18 casos nativos históricos/atuais e 897 regressões isoladas;
  um oracle OpenCode não configurado ficou explicitamente pulado nessa suíte.
- Corrigido o runner isolado do CI para conservar a seleção pública do Python
  pelo uv, mantendo ambiente limpo e execução offline com lockfile.
- Integrada a [PR #17](https://github.com/TheViniAlmeida/session-migrate/pull/17)
  após revisão independente e **34 checks de CI aprovados**.

## 21/10/2026 — DEV12

- Adicionado suporte ao OpenCode 2.1.1 em origem e destino, com seleção do
  contrato 2.0/2.1 pelo cliente e bloqueio de séries desconhecidas.
- Adaptada a leitura de `native`, `metadata.keepID` e `metadata.recent`.
  Compactações com referência ausente preservam o histórico; janelas privadas
  de replay não são promovidas a resumos portáteis.
- Mantida a escrita antiga de 2.0; o contrato 2.1 não emite `recent` legado.
  Artefatos preparados para outra série são recusados antes da importação.
- Adicionado gate de título nativo exato 2.1.1 e auditoria conservativa da nova
  gramática. Resultados parciais e dados desconhecidos continuam explícitos.
- Validados importação/exportação/retomada nativas, títulos, ferramentas,
  compactações 2.1 e dez testes da TUI/continuidade com dados sintéticos.
- CI mantém OpenCode 2.0.23 e acrescenta 2.1.1, inclusive no fluxo TUI.
  Atualização no mesmo ID, elegibilidade de retorno/handoff e accounting
  continuam sujeitos às provas específicas já existentes.

- Instalada a DEV12 primeiro no operador e depois na instalação compartilhada;
  **85 testes passaram em cada instalação**, sem skips, usando o código empacotado.
- Validadas sete contas: 42 verificações CLI, sete imports de core/TUI/web e
  14 versões efetivas. Backups conferidos; 15 dependências, shared pip e links
  globais preservados, com revisão independente pós-instalação aprovada.
- Na instalação, foram conferidos o template real do PipScriptMaker,
  os hashes e permissões dos launchers e a vinculação à QA antes da ativação.
  O estágio interrompido foi concluído sem reinstalar pacotes.
- Integrada a [PR #16](https://github.com/TheViniAlmeida/session-migrate/pull/16)
  após revisão independente e **32 checks de CI aprovados**.

## 14/10/2026 — DEV11

- Compatível com servidor existente ligado a wildcard, acessado somente por
  origem loopback, com socket/PID/usuário/banco provados e listener único.
  O migrador não altera portas ou exposição da instância.
- Corrigido o diagnóstico da falha de listagem: regras legadas de permissão,
  e não campos nulos de agente/modelo. A conversão de dados exige aprovação
  específica e não acontece automaticamente.

## 14/10/2026 — DEV10

- Adicionado destino explícito `openchamber` na CLI, TUI e perfis do dashboard,
  reutilizando o formato OpenCode e o servidor conectado ao OpenChamber.
- Importação e exportação conectadas via `--server`, com conferência local de
  socket, PID, usuário, banco e versão antes de autenticar/publicar; mudança de
  backend interrompe a operação. Não há fallback silencioso para standalone.
- Colisão verificada pelo ID exato, descoberta paginada após importação e erros
  posteriores tratados como resultado parcial que não deve ser reimportado.
- Perfis antigos mantêm JSON e fingerprints; servidor e credenciais não são
  aceitos como campos arbitrários da API web. Credenciais ficam em runtime.
- Verificado título nativo no OpenCode 2.0.27 sem ampliar as provas de
  handoff/retorno/update. Perfis OpenChamber nesta entrega são destinos apenas.
- Observada separadamente falha de listagem de sessões legadas no
  OpenCode 2.0.27. A presença no backend não é apresentada
  como garantia de exibição na UI; nenhuma sessão antiga é reparada automaticamente.

## 11/10/2026

- Adicionado este histórico datado das melhorias do fork, com referências às
  PRs, versões, validações e limitações.
- Adicionado link para este arquivo no README.
- Instalada e validada a `0.12.0.dev9` com extras `tui` e `web`, primeiro no
  usuário operador em ambiente isolado e depois na instalação compartilhada.
- Instalação do operador: 16 distribuições e 83 arquivos conferidos,
  **197 testes passaram sem skips**, além do fluxo de navegador privado.
- Instalação compartilhada: **sete contas validadas**, com 42 verificações de
  CLI, sete imports de core/TUI/web, `pip check`, migração e recuperação
  sintéticas, TUI por teclado e fluxo de navegador. Os nove runtimes anteriores
  e o pip compartilhado permaneceram intactos; somente seis dependências web
  foram acrescentadas.
- Corrigida a validação dos executáveis internos declarados pelos wheels
  `idna` e `uvicorn`: caminhos relativos do RECORD passaram a ser normalizados.
  A etapa parcial foi concluída com backup do estado real e sem reinstalar
  pacotes, mudar suas permissões ou apagar o journal da tentativa anterior.
  Esses executáveis internos não foram publicados como comandos globais extras.
- Backups restaurados para conferência, revisão independente pós-instalação
  aprovada e servidores de teste encerrados. Nenhum perfil, autenticação ou
  conversa real dos harnesses foi usado nos testes.

## 10/10/2026 — integração das melhorias

| PR | O que foi entregue | Versão de desenvolvimento |
| --- | --- | --- |
| [#1](https://github.com/TheViniAlmeida/session-migrate/pull/1) | Integração da spec e do plano de implementação das fases 2–6, escritos em 09/10. | — |
| [#2](https://github.com/TheViniAlmeida/session-migrate/pull/2) | Core compartilhado de operações, preparação e execução de migrações. | — |
| [#3](https://github.com/TheViniAlmeida/session-migrate/pull/3) | Correções do adapter OpenCode 2: ordenação de ferramentas/resultados e validação dos campos nativos. | — |
| [#4](https://github.com/TheViniAlmeida/session-migrate/pull/4) | Perfis isolados de origem/destino e capabilities por harness. | — |
| [#5](https://github.com/TheViniAlmeida/session-migrate/pull/5) | TUI opcional para escolher perfis, sessões e destino, visualizar a conversa e confirmar a migração. | `0.12.0.dev1` |
| [#6](https://github.com/TheViniAlmeida/session-migrate/pull/6) | Correção da corrida entre edição/cancelamento da TUI e publicação: conservação do resultado e do recibo quando a publicação já começou. | `0.12.0.dev2` |
| [#7](https://github.com/TheViniAlmeida/session-migrate/pull/7) | Nome de destino nativo quando comprovadamente suportado, alias local explícito e propostas de uso único revalidadas na confirmação. | `0.12.0.dev3` |
| [#8](https://github.com/TheViniAlmeida/session-migrate/pull/8) | Ledger privado e durável de migrações, locks e registros de linhagem. | `0.12.0.dev4` |
| [#9](https://github.com/TheViniAlmeida/session-migrate/pull/9) | Checkpoints exatos e capturas imutáveis da origem, com hashes e evidências para comparação. | `0.12.0.dev5` |
| [#10](https://github.com/TheViniAlmeida/session-migrate/pull/10) | Integração dos registros duráveis à migração e verificação dos imports após o reconhecimento nativo. | `0.12.0.dev6` |
| [#11](https://github.com/TheViniAlmeida/session-migrate/pull/11) | Avaliação de continuidade e recuperação explícita de operações incertas, sem repetir automaticamente o import. | `0.12.0.dev7` |
| [#12](https://github.com/TheViniAlmeida/session-migrate/pull/12) | Handoff editável e retorno em nova sessão pela CLI/TUI, vinculados à origem atual e à transferência anterior. | `0.12.0.dev8` |
| [#13](https://github.com/TheViniAlmeida/session-migrate/pull/13) | Dashboard web opcional, observações de uso, handoff/retorno, inspeção de operações e serviços de recuperação habilitados explicitamente. | `0.12.0.dev9` |

### Handoff e retorno

- Seleção explícita de trechos, edição integral do documento e conferência de
  SHA-256, sem cortar ou normalizar o texto aceito.
- Handoff registrado como contexto fornecido pelo usuário, com proveniência
  derivada, sem alegar preservação integral do histórico.
- Retorno usa a sessão atual, incluindo trabalho realizado depois da migração,
  e cria uma nova identidade vinculada à transferência anterior.
- Provas nativas executadas com Claude Code `2.1.209`, Codex `0.144.4` e
  OpenCode `2.0.22`/`2.0.23`, em ambientes privados com dados sintéticos.

### Dashboard opcional

- Seleção de perfis, sessões e projetos, previews literais, nome de destino,
  revisão e confirmação da transferência.
- Edição de handoff, retorno em nova sessão e acompanhamento das operações.
- Observações de tokens com proveniência; valores não comprovados de totais,
  custo e percentual de contexto permanecem desconhecidos.
- Autenticação limitada à execução, listener em loopback e modo somente
  leitura por padrão. Publicação, handoff, retorno, adoção de baseline,
  reconciliação e cancelamento de operações READY exigem habilitação explícita.
- Propostas vinculadas à execução e confirmação idempotente; guards nativos
  permanecem ativos após o início da publicação.
- Assets HTML/CSS/JavaScript empacotados e dependências web opcionais, mantendo
  o core sem dependências de runtime.
- Testes de TUI ajustados para aguardar o carregamento real dos perfis antes
  de enviar Ctrl+H. O bloqueio do produto durante trabalho pendente foi mantido.

### Validações registradas na entrega DEV9

- Suíte integrada local: **3.753 testes passaram**, com **82 testes pulados**
  por falta dos pré-requisitos de clientes externos nessa rodada.
- Pacote instalado: **104 testes passaram**, sem falhas ou skips.
- CI da PR13: **30 checks aprovados**, incluindo web em Python 3.11, 3.12 e 3.13.
- Navegador privado com sandbox: transferência, handoff editável, publicação,
  uso, inspeção de operações, logout, rejeição de replay e layout móvel.
- Wheel conferido contra os **83 arquivos de código e assets** da versão
  revisada e da árvore final integrada.

### Limites da DEV9

- Atualização da mesma identidade de sessão permanece desabilitada. As provas
  de concorrência em Claude Code `2.1.209` e Codex `0.144.4` mostraram que o
  lock privado do migrador não impede escritas de outro processo nativo;
  exclusão ou CAS seguro não foram demonstrados nos caminhos testados.
- Handoff para OpenCode `2.0.22`/`2.0.23` tem cobertura de destino **PARTIAL**,
  pois o importer adiciona uma variante de modelo. Retorno integral para
  OpenCode é bloqueado antes de criar uma nova operação READY.
- A entrega não habilita envio de documentos para modelos externos pelo
  dashboard nem inventa custos, totais nativos ou janela de contexto.
- Preparação e revisão do instalador não equivalem à atualização compartilhada:
  aplicação exige autenticação de administrador, backup recente verificado e
  validação da instalação efetiva. A inclusão do extra web é opcional.

## 09/10/2026 — início do fork

- Implementado suporte versionado às transferências de sessões OpenCode 2,
  mantendo o adapter legado e os controles de dry-run e não sobrescrita.
  Referência: commit
  [662976e](https://github.com/TheViniAlmeida/session-migrate/commit/662976e).
  A correção também foi encaminhada ao upstream na
  [PR17](https://github.com/xhluca/session-migrate/pull/17).
- Escritas a [spec](docs/specs/interactive-migration.md) e o
  [plano de implementação](docs/plans/interactive-migration-implementation.md)
  das fases 2–6, antes da implementação. Referência: commit
  [d161bfd](https://github.com/TheViniAlmeida/session-migrate/commit/d161bfd),
  integrado em 10/10 pela PR1. A instalação da fase 1 ficou fora desses documentos.
