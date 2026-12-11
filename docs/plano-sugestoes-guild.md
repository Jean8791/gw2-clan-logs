# Plano: sugestões da guild (cards, boons no grupo, skills de cura)

Análise feita sobre o código da `development` em 28/11/2026 (commit `81b9602`). **Nenhum código foi escrito, nenhuma branch foi criada e nada foi commitado.** Este arquivo é a única coisa criada.

Legenda de confiança: **[lido]** = conferi no código; **[fonte]** = conferi no código-fonte do Elite Insights (EI) no GitHub, mas não num log real; **[estimativa]** = conta minha, não medida; **[não verificado]** = precisa ser confirmado antes de implementar.

---

## 1. Resumo

| # | Sugestão | Já existe? | Falta | Dado novo? |
|---|---|---|---|---|
| 1a | Cards configuráveis na Visão geral | O ranking completo já chega na tela com **todas** as métricas | Seletor por card, 5º card, link, generalizar a conta do top | Não (só tela) |
| 1b | Top 10 de cada mês guardado | Nada. A retenção de 30 dias apaga as lutas antes de o mês fechar | Arquivo diário + tela "Meses anteriores" | **Sim, e tem prazo** (ver 3.1) |
| 2 | Uptime do boon no grupo | Uptime **do próprio jogador** e geração (volume) para squad/grupo/si | Uptime médio do **grupo** do jogador + seletor de boon e métrica | Não: dá para calcular do que já está no banco, inclusive o passado |
| 3 | Skills de cura por jogador | Só dano por skill | Cura (e barreira) por skill: captura, tabela, tela, comparação | **Sim**: só vale para logs enviados depois |
| 4 | % de cada skill no total | **Dano: já existe** (coluna "% do dano" no perfil) | Cura/barreira (depende da 3); conferir a coluna na tela | Cura: sim |

### Ordem sugerida das entregas (PRs pequenos, todos para a `development`)

| Ordem | Entrega | Por quê nessa posição |
|---|---|---|
| 1 | **E1** Arquivo diário (dados, sem tela) | Cada dia sem ele perde histórico para sempre. **Tem prazo: ver 3.1** |
| 2 | **E2** Captura de cura/barreira por skill (dados, sem tela) | Mesma lógica: só vale para logs futuros. Pequena, mas começa com uma conferência (passo 0) |
| 3 | **E3** Cards configuráveis | Maior valor para a guild, sem migração e sem risco de dado |
| 4 | **E4** Uptime no grupo + seletor de boon/métrica | Calcula do que já existe, inclusive o passado |
| 5 | **E5** Tela "Meses anteriores" | Precisa da E1 com alguns dias de dado |
| 6 | **E6** Skills de cura: tela, % e comparação | Precisa da E2 com alguns dias de dado |

---

## 1.1 Decisões do Jean (28/11/2026): prevalecem sobre qualquer recomendação deste documento

| # | Pergunta | Decisão |
|---|---|---|
| 1 | Prazo do arquivo mensal | **12 meses**, com aviso na tela e no README. Ainda aberto: como alguém pede remoção (ver risco 2) |
| 2 | Cards da Visão geral | **5 cards fixos, um por grupo do Ranking** (Dano, Suporte, Boons, Uptime e tag, Defesa); o seletor de cada card lista as métricas do grupo (`statsOfGroup`) |
| 2b | Padrão de cada card | Dano → **Dano**; Suporte → **Cura**; Boons → **Estabilidade** (alcance squad); Uptime e tag → **% Estabilidade**; Defesa → **Esquivas** |
| 3 | Tempo mínimo no ranking do mês | **2 min**, igual ao diário (diferente da minha recomendação de 60 min). O seletor 0/2/5/15/60 continua disponível |
| 4 | Lembrar a escolha no navegador | **Sim** (a URL sempre vence) |
| 5 | Filtro de função na Visão geral | **Sim**, reaproveitando o do Ranking |
| 6 | Cura + barreira | **Métrica própria** no seletor do card Suporte (derivada, `healing + barrier`, sem coluna nova) |
| 7 | Métricas "menos é melhor" (Defesa) | **Menor primeiro, com a nota "menos é melhor"**; quem tem zero fica fora do top |
| 8 | "Meses anteriores" | **Seção na Visão geral**; página própria só se ficar grande |
| 9 | Passo 0 da cura por skill | **Autorizado** (EI numa log real do zip da pasta Downloads, só leitura, só nomes de campos) |
| 10 | Cópia do banco de 28/11 | **O Jean guarda** à parte, fora do ciclo de 30 dias, até a E1 reconstruir novembro |
| 11 | Cabeçalho do card | **Título = nome do grupo, seletor = métrica**; `Detalhar` no rodapé do card |

Efeitos nas entregas: **E3** passa a ter 5 cards por grupo (seção 4), com seletor, rodapé "Detalhar", `cards=` com um valor por grupo, escolha lembrada no navegador, filtro de função e opção "Cura + barreira"; **E5** usa 2 min como corte padrão do mês; a pergunta sobre `/u/:id` (3.5) segue sem se aplicar.

---

## 2. Análise por sugestão

### 2.1 Cards configuráveis (sugestão 1, parte "cards")

**O que já existe [lido]**
- `apps/web/src/pages/Overview.tsx:15` `BOARDS`: 4 cards fixos (dano, strips, cleanses, cura), e `:133` a grade `xl:grid-cols-4`.
- `Overview.tsx:25` `Leaderboard` (top 5) e `:64` `BoardDetail` (top 10 com total, por minuto, por segundo, lutas e tempo). `:23` `MIN_ACTIVE_MS = 120_000`.
- `packages/shared/src/index.ts:608` `topByRate`: ordena por **valor por minuto** de qualquer chave.
- `useRanking(filters)` (`lib/api.ts:86`) chama `/api/ranking` (`server.ts:304`), que devolve **todas** as linhas com **todas** as `STAT_KEYS` (`queries.ts:226`), mais `baseline` e `referenceMs` para o ajuste por tempo. A Visão geral já usa essa resposta. **Por isso os cards não precisam de endpoint nem de dado novo.**
- Lista de métricas: `STAT_KEYS`, `STAT_META` (grupo, `format`, `higherIsBetter`), `STAT_GROUPS`, `statsOfGroup` (`shared/index.ts:20-250`); rótulos por idioma em `statText`.
- Barreira já existe: `barrier`, `barrierGroup`, `barrierSelf`, `downedHealing`. **Cura + barreira somada não existe** como métrica.
- Filtros por link: `useFilters` (`lib/hooks.ts:9`) guarda só as chaves de `FILTER_KEYS` na URL. Chaves de fora, como um `cards=`, **não são apagadas** quando o filtro muda. Vale o padrão de `parseFilters` (descarta o inválido).
- Colunas do Ranking: `statColumns` (`components/statColumns.tsx:14`) e `ColumnPicker` (esconde colunas, guardado no navegador em `lib/columns.ts`). **O `ColumnPicker` esconde colunas da tabela; não escolhe métrica de card.** Não serve para isto.
- Atenção: no Ranking, grupo, escopo, modo (total/min/seg) e tempo mínimo são `useState` (`Ranking.tsx:18-21`), **não vão para a URL**. "Como os filtros do Ranking" vale só para os filtros de verdade.

**O que reaproveitar**
`statValue`, `statRate`, `uptimeValue`, `perMinute`, `TimeAdjust`, `stat()` de `lib/format.ts` (formata % / volume / por minuto), `STAT_GROUPS` (para agrupar o seletor), `Segmented`/`Select` de `components/ui`, o botão "Copiar link" do Ranking (`Ranking.tsx:86`).

**O que falta**
1. Trocar `topByRate` por uma função que respeite o tipo da métrica (ver tabela abaixo). Hoje ela divide **tudo** por minuto, o que está **errado** para boon (já é média ponderada pelo tempo) e uptime (já é %).
2. Um seletor de métrica por card (agrupado por `STAT_GROUPS`), o 5º card e a grade de 5.
3. `cards=a,b,c,d,e` na URL, com validação (lista branca = `STAT_KEYS` permitidas, no máximo 5, inválido cai no padrão do card).
4. Botão de copiar link na Visão geral. **Cuidado:** sem filtro na URL a Visão geral abre no "último dia de batalha" de quem abre (`overviewDefaults`); o link copiado precisa levar o `day=` explícito, senão quem recebe pode ver outro dia.
5. Textos: hoje o título é fixo (`overview.board.*`); passa a ser montado com o nome da métrica.

**Quais métricas fazem sentido "por minuto"**

| Grupo | Métricas | Por minuto? | Como o card mostra |
|---|---|---|---|
| Dano | dano, físico, condição, contribuição em downs, abates, downs, CC, interrupções | Sim | `valor/min` (`stat(k, v, true)`) |
| Suporte | strips, cleanses, cura (total/grupo/si), barreira (total/grupo/si), cura em caídos, ressurreições, quebras de atordoamento | Sim | `valor/min`. Ressurreição e quebra de atordoamento dão números minúsculos por minuto: mostrar 2 casas |
| Boons (volume Out/Group/Self) | estabilidade, rapidez… | **Não.** O valor já é a média ponderada pelo tempo ativo | Número com 2 casas, sem "/min"; ajustado pelo tempo jogado (`adjust`), igual ao Ranking |
| Uptime e tag | `*Up`, pilhas de poder, % perto da tag | **Não.** É % do tempo ativo (ou média de pilhas) | `xx,x%` (ou número); ajustado pelo tempo. `tagDist` é "menos é melhor" e só existe em log com replay |
| Defesa | dano recebido, mortes, vezes derrubado | "Menos é melhor" | **Fora do seletor na primeira versão** (ver pergunta 7). Esquivas, bloqueios, evitados e dano absorvido entram como "por minuto" |
| Cura + barreira | soma | Sim | Métrica **derivada** (`healing + barrier`), calculada na tela; ver pergunta 6 |

**Retroativo?** Sim: usa só o que já está no banco.

---

### 2.2 Leaderboard mensal guardado (sugestão 1, parte "mensal")

**O que já existe [lido]**
- Dia de batalha 06:00 a 06:00 (Brasília, UTC-3): `battleDay` e `BATTLE_DAY_SHIFT_HOURS = 9` (`shared/index.ts:453`); no SQL, `BATTLE_DAY` (`queries.ts:29`).
- O filtro `day` aceita até **62 dias** de uma vez (`parseFilters`, `shared/index.ts:501`). Então "um mês" já é expressável como filtro, **enquanto as lutas existirem**.
- Retenção: `RETENTION_DAYS` padrão **30** no Compose (`docker-compose.yml:33`); `purgeOldFights` (`retention.ts:7`) roda ao subir e a cada hora (`index.ts:29-32`) e apaga a luta, e com ela `player_stats` e `player_skills` (cascata).
- O log enviado é apagado depois de processado (`worker.ts:143`) e o JSON do EI também não fica: **não dá para reprocessar**.
- O backup diário do banco para o Drive guarda 30 dias de cópias (`scripts/backup-drive.sh`, `BACKUP_DIAS`).

**O problema central.** Com retenção de 30 dias, **um mês nunca existe inteiro no banco quando fecha**: no dia 30 ou 31, as lutas do dia 1 já foram apagadas. "Guardar o top 10 quando o mês fecha" falha. O dado precisa ser guardado **durante** o mês.

**Por que não guardar só o top 10.** Top 10 de um dia não soma em top 10 do mês (quem é 11º todo dia pode ser 3º no mês). Guardar **soma por jogador por dia** soma certo.

**Desenho proposto: `day_stats`**
- Uma linha por (dia de batalha, modo, conta, classe, função, guilda), com as mesmas somas de `player_stats` (todas as `STAT_KEYS`), `fights` (contagem), `active_ms`, `dist_cover_ms`, `near_cover_ms`.
- Boon em volume é média ponderada pelo tempo (`aggColumn`, `queries.ts:153`): guardar `Σ(valor × tempo)` e `Σ tempo`, para a soma de vários dias dar a mesma média. Uptime e o resto são somas simples.
- Guardar **todas** as métricas (não uma lista fixa) deixa o seletor da tela mensal livre e muda o limite de tempo sem recalcular nada.
- Chave com `''` no lugar de `NULL` (em SQLite chave composta com `NULL` não deduplica).
- Quando gerar: **a cada rodada do job horário, antes do `purgeOldFights`** (e também ao subir). Reconstrói os dias ainda "abertos" a partir das lutas que existem. Um dia vira **congelado** na primeira rodada em que a retenção passa a tocá-lo: a última reconstrução acontece com todas as lutas ainda presentes, e daí em diante o dia nunca mais é refeito. Isso resolve também o log reenviado depois: dentro do prazo ele entra na próxima reconstrução; depois de congelado, é ignorado (e uma luta reenviada com mais de 30 dias seria apagada pela retenção na hora, de qualquer jeito).
- Deduplicação: o resumo usa as mesmas condições de `fightConditions` (inclusive a regra do log mais completo), então a mesma luta gravada por duas pessoas conta uma vez.
- Leitura: soma dos dias do mês, com a mesma fórmula do Ranking, e top 10 por qualquer métrica.

**Tamanho [estimativa]:** ~100 jogadores/dia × ~1,3 (divisão por classe/função) × ~95 colunas × 8 bytes ≈ 100 KB/dia, ~3 MB/mês, ~36 MB/ano. O banco hoje tem ~27 MB (cópia do Drive de 28/11) e é copiado inteiro todo dia: dá para viver, mas pede um prazo de guarda (pergunta 1).

**Retroativo?** Só de agora em diante, mais o que ainda está no banco quando a E1 entrar (no máximo 30 dias, reconstruídos na primeira rodada).

---

### 2.3 Boons pelo uptime no grupo (sugestão 2)

**O que já existe [lido]**
- Boons em **volume gerado**, por alcance: `stabOut` (squad), `stabGroup` (grupo), `stabSelf` (si), de `squadBuffVolumes` / `groupBuffVolumes` / `selfBuffVolumes[].buffVolumeData[0].outgoing` (`ingest.ts:53-61, 270-275`). É a "geração" que a guild reclama: quem aplica tudo de uma vez soma muito volume.
- **Uptime recebido pelo próprio jogador** (`stabUp`…`regenUp`, `mightStacks`), de `buffUptimesActive`, guardado em ms com o boon (`ingest.ts:255-267`).
- O grupo do jogador **já é guardado**: `player_stats.grp` (`db.ts:82`), e `mergeSameAccount` preserva.
- Telas: Ranking tem as abas Suporte, Boons (com escolha do alcance squad/grupo/si) e "Uptime e tag" (`statColumns.tsx`, `GroupTabs`).

**O que falta:** o uptime **médio do grupo** do jogador. Não existe coluna, mas **dá para calcular do que já está no banco**: para cada luta e `grp`, `Σ(xxUp dos membros) ÷ Σ(active_ms dos membros)`.

**Atribuição.** Para o jogador X, vale "o uptime do boon B no grupo de X, nas lutas que X jogou", ponderado pelo tempo ativo de X (mesma convenção das outras métricas de uptime: guardar `% × tempo ativo` em ms, para a conta `Σ ms ÷ Σ tempo` continuar valendo).

**Ressalvas que a tela deve deixar claras**
1. Mede o **resultado do grupo**, não a contribuição de X: dois suportes no mesmo grupo recebem o mesmo número, e os DPS do grupo também. Por isso a métrica só faz sentido filtrada em suporte (`role=support`). O nome na tela deve dizer "uptime no grupo".
2. `grp` nulo (sem grupo no log) fica sem valor.
3. Supervelocidade não tem uptime guardado (só volume); entraria com extração nova.
4. A contribuição direta de X no uptime do grupo é o campo `generation` de `groupBuffs` do EI. **Não é guardado hoje e [não verificado]** como vem no JSON desta versão do EI: ficaria como melhoria futura, só para logs novos.

**Desenho.** Seguir a convenção do código (uma `StatKey` = uma coluna): 12 chaves novas, nome sugerido `<boon>GroupUp` (o sufixo `Group` sozinho já é o volume por alcance), grupo "uptime". Na extração, calcular a soma do grupo depois do `mergeSameAccount`. Para o passado: **migração única** que preenche as colunas a partir das linhas existentes, usando uma tabela temporária de somas por (luta, grupo) e `UPDATE … FROM` (**não** subconsulta correlacionada: já aprendemos que ela roda por linha e deixa o SQLite lento, ver aprendizados globais).

**Seletor "qual boon e qual métrica".** Na aba Boons, um seletor de boon (estabilidade, rapidez…) e de métrica (geração squad, geração grupo, geração própria, uptime próprio, uptime no grupo). Com o boon escolhido, a tabela mostra as colunas dele lado a lado, ordenada por uptime no grupo.

**Retroativo?** Sim, para tudo que tem `*_up` e `grp` no banco (as lutas anteriores à coluna de uptime têm `0`, e ficam sem valor).

---

### 2.4 Skills de cura por jogador (sugestão 3)

**O que já existe [lido]**
- Dano por skill: tabelas `skills` e `player_skills` (`db.ts:106-116`), extração `skillDamage` (`ingest.ts:363`, soma alvos inimigos e minions), consulta `playerSkills` (`queries.ts:276`), rota `GET /api/players/:account/skills` (`server.ts:322`), tabela no perfil (`Player.tsx:100-128`, top 25, `:332`).
- Cura total, em caídos, no grupo e em si, e barreira equivalente: extraídas de `extHealingStats.outgoingHealing` e `extBarrierStats.outgoingBarrier` (`ingest.ts:234-245`). **Só existem se quem gravou o log usa o addon Healing Stats.**
- A comparação (`Compare.tsx`) compara estatísticas; **não tem habilidades**.

**O JSON do EI traz cura por skill? [fonte]** Sim, conferido no código do EI (`GW2EIJSON/JsonExtensions`, branch `master`):
- `extHealingStats.totalHealingDist[fase][]`: `{ id, totalHealing, totalDownedHealing, hits, min, max, indirectHealing }`. Se `indirectHealing` for verdadeiro, o `id` é um **buff** (não uma skill): o nome vem do `buffMap`, como o código de dano já faz (`ingest.ts:373`).
- `extBarrierStats.totalBarrierDist[fase][]`: `{ id, totalBarrier, hits, min, max, indirectBarrier }`.
- Por aliado: `alliedHealingDist` e `alliedBarrierDist` (jogador × fase × skill). **Não usar:** é grande e não é preciso.
- Minions: o EI também tem `totalHealingDist` por minion, mas **a cura dos minions não entra no total do jogador** (conferido no passo 0, ver E2): a E2 **não** deve somá-los.
- **[medido]** no passo 0 (EI 3.32.0.0, 4 logs reais com Healing Stats): os campos e a igualdade "soma das skills = total guardado" foram confirmados. Detalhes na E2.

**O que falta:** captura, tabela, consulta, tela e comparação.
- Tabela nova (sugestão): `player_support_skills (fight_id, account, skill_id, kind 'heal'|'barrier', amount, downed_amount, hits, indirect)`. Reaproveita `skills` para o nome. `indirect` serve para escolher o ícone (buff × skill).
- Tela: no perfil, o seletor da tabela de habilidades ganha "Dano | Cura | Barreira".
- Comparar "um healer com dificuldade com os melhores da mesma classe": a `Compare` ganha uma seção de habilidades com uma coluna por jogador (total e %), e a pessoa escolhe os melhores no Ranking filtrado por classe e função. Um "benchmark automático da classe" (média dos 5 melhores) fica para depois.

**Retroativo?** **Não.** O JSON é apagado: só vale para logs enviados depois da E2 ir para produção, e só dos que usam o addon.

---

### 2.5 Participação de cada skill (sugestão 4)

**Dano: já existe [lido].** `PlayerSkill.pct` (`shared/index.ts:373`), calculado em `queries.ts:290-291` e mostrado como "% do dano" com barra em `Player.tsx:114-125`. Detalhes que talvez expliquem o pedido:
- O percentual é sobre a **soma das skills listadas**, que pode diferir um pouco do `damage` total do jogador (aparece só o top 25, mas a conta usa todas).
- Só está no **perfil**; não na luta nem na comparação.
- **Não vi a tela funcionando**; vale confirmar com a guild se é isto que falta antes de mexer.

**Cura/barreira:** entra junto com a E6, com a mesma conta.

---

## 3. Pontos de decisão (com recomendação)

### 3.1 Leaderboard mensal × retenção
- **Quais métricas:** todas (a E1 guarda todas). O seletor mensal usa a mesma lista dos cards. *Recomendo todas, sem lista fixa.*
- **Como e quando gerar:** job horário antes do purge; dia congelado quando a retenção o toca (seção 2.2). *Recomendo isto; descartei "ao fechar o mês" (falha com 30 dias de retenção) e "na primeira visita do mês" (mesmo problema, e deixa a tela lenta).*
- **Lutas que chegam depois do fechamento:** entram até o dia ser congelado; depois, ignoradas. A tela diz "dados até DD/MM".
- **PRAZO.** Pelo prazo de 30 dias, as lutas de 01/11 deixam de existir em 01/12 e daí por diante o mês de novembro vai ficando incompleto, um dia por dia. A E1 precisa estar **na produção** antes disso para guardar novembro inteiro. Se não der, **plano B:** os backups diários do Drive guardam 30 dias de cópias do banco: a cópia mais antiga ainda contém as lutas mais antigas. **Ação imediata, fora do código:** guardar à parte (fora do ciclo de 30 dias) a cópia do banco de hoje, 28/11, até a E1 reconstruir novembro. É uma cópia de dados reais do clã: guardar só onde as outras cópias já ficam.
- **Quanto tempo guardar o arquivo:** ver pergunta 1 e a seção 6.

### 3.2 Tempo mínimo ativo para entrar no ranking do mês
- Hoje: 2 min (`MIN_ACTIVE_MS`, Visão geral) e 2 min por padrão no Ranking (opções 0/2/5/15/60).
- *(Decidido: 2 min, ver 1.1.) Minha recomendação original era maior no mês: **60 min de tempo ativo** por padrão, com o mesmo seletor do Ranking (0/2/5/15/60) para a pessoa mudar. Como as somas ficam guardadas, o limite é aplicado na leitura e pode mudar depois sem recalcular.

### 3.3 Cura e cleanse só para quem jogou de suporte?
- O projeto classifica a função (`classifyRoles`, `ingest.ts:389`), mas é uma **heurística**: o Untamed apontado pelo clã mostra que ela erra, e jogadores híbridos (Firebrand com cleanse) existem.
- *Recomendo **não** filtrar à força nos cards.* Em vez disso, oferecer o filtro de função (que já existe no Ranking) também na Visão geral (`FilterBar fields` hoje é `period, day, guild, size`) e manter a função na chave do arquivo mensal, para a tela mensal poder filtrar "só suporte" quando a guild quiser.

### 3.4 Fuso e dia de batalha na virada do mês
- *Recomendo o mês do **dia de batalha**:* uma luta às 00:30 de 01/12 (Brasília) é do dia de batalha 30/11 e conta em novembro. Mês = `substr(dia, 1, 7)`. Usa a mesma regra que o resto do site e não cria um segundo relógio.
- Premissa: Brasília fixo em UTC-3 (sem horário de verão hoje). Se voltar, `BATTLE_DAY_SHIFT_HOURS` já é o único lugar a mudar.

### 3.5 Leaderboard por espaço de usuário (`/u/:id`)
- **Não se aplica mais [lido]:** não existe rota `/u/:id` em `ROUTES` (`shared/routes.ts`) e as consultas **não filtram por dono** (`owner_id` só serve para a fila de envio do próprio usuário, `queries.ts:206`, e para o histórico de função, `store.ts:20`). Desde o conjunto único existe **um** ranking para todos.
- *Recomendo um só leaderboard,* com filtro de guilda (já existe). Se a pergunta era "quem vê o quê", o que vira decisão é a privacidade do arquivo permanente (seção 6).

### 3.6 Cura + barreira
- *Recomendo **métrica própria** no seletor, "Cura + barreira" (derivada: `healing + barrier`, calculada na tela, sem coluna nova),* e **não** um modo "somar" separado. Motivo: a soma já é o critério da função suporte (`classifyRoles`) e é o que o pessoal quer comparar; uma opção "somar" cria um segundo conceito de UI para um caso só. Funciona também retroativamente.

### 3.7 (extra) Métricas "menos é melhor" nos cards
- Mortes, vezes derrubado, dano recebido e distância da tag dariam um "top" de quem mais morre, e `topByRate` sempre ordena do maior. *Recomendo ficar fora na primeira versão* e decidir depois com a guild (invertido, "menos é melhor", ou fora).

---

## 4. Entregas

Todas seguem o fluxo do README: branch `DDMMAAAAHHMM` a partir da `development`, PR para a `development`, commits só com o autor Jean8791, sem `Co-Authored-By` e sem menção ao Claude nos commits e nos PRs. Cada entrega termina com `verificar.sh` (tipos e testes).

### E1: Arquivo diário (dados, sem tela)
**História.** *Como* membro do clã, *quero* que o site guarde o resumo de cada dia de batalha, *para* o ranking mensal existir mesmo depois de as lutas serem apagadas pela retenção.

**Aceite (Dado / Quando / Então)**
1. Dado lutas em 3 dias de batalha, quando o job roda, então `day_stats` tem uma linha por (dia, modo, conta, classe, função, guilda) com as mesmas somas que o Ranking daria para aquele dia.
2. Dado um dia com a mesma luta gravada por duas pessoas, quando o job roda, então ela conta uma vez (regra do log mais completo).
3. Dado o job rodando duas vezes seguidas, então o resultado é idêntico (idempotente).
4. Dado um dia que a retenção está prestes a tocar, quando o purge roda, então o dia é reconstruído por último com todas as lutas, congelado, e as linhas continuam depois de as lutas serem apagadas.
5. Dado um dia congelado, quando um log antigo é reenviado, então o dia não muda.
6. Dado um banco antigo sem `day_stats`, quando sobe, então a tabela é criada e o primeiro job reconstrói os dias que existem (backfill, no máximo 30 dias).

**Arquivos:** `apps/api/src/db.ts` (tabelas `day_stats` e `day_snapshots`; as colunas de métrica seguem o mesmo laço de `ALTER TABLE` das `STAT_KEYS`, para as chaves novas das próximas entregas), novo `apps/api/src/archive.ts` (reconstrução e congelamento), `apps/api/src/queries.ts` (exportar o que o resumo reutiliza de `fightConditions`), `apps/api/src/index.ts` (chamar antes do `purgeOldFights`, ao subir e na rodada horária), README (dado guardado além da retenção).
**Migração:** sim, só `CREATE TABLE IF NOT EXISTS` (padrão de `db.ts`).
**Testes:** novo `arquivo-diario.test.ts` (padrões de `retention.test.ts`, `luta-mais-completa.test.ts`, `days.test.ts`); caso em `db-migracao.test.ts` (banco antigo sobe e cria a tabela).
**Impacto no servidor [estimativa]:** uma consulta agrupada por dia por rodada, sobre milhares de linhas: dezenas de milissegundos; sem leitura de JSON, sem EI. Memória desprezível. Disco: ~3 MB/mês.

### E2: Captura de cura e barreira por skill (dados, sem tela)
**História.** *Como* healer, *quero* que o site comece a guardar quanto cada skill minha curou e protegeu, *para* depois comparar meu perfil com o de outros da mesma classe.

**Passo 0: FEITO em 28/11/2026** (EI **3.32.0.0**, a versão da imagem, com o addon Healing Stats; 4 logs de 2 a 4 MB do zip da pasta Downloads, 181 jogadores; os dados reais foram apagados depois). Resultado **[medido]**:
- `extHealingStats.totalHealingDist[0][]` existe, com `{ id, totalHealing, totalDownedHealing, hits, min, max, indirectHealing }`. `extBarrierStats.totalBarrierDist[0][]` também existe. Os dois já estão em todos os jogadores de um log com o addon.
- **A soma das skills do jogador bate exatamente com o total que o site já guarda** (`outgoingHealing.healing`) nos **181 de 181** jogadores; o mesmo vale para a cura em caídos (`downedHealing`) e para a barreira (`outgoingBarrier.barrier`) nos 48 jogadores conferidos em detalhe. Então o `% por skill` de cada jogador fecha em 100%.
- **Minions: a cura deles NÃO entra no total.** Nos 2 jogadores dos 4 logs cujos minions curam, `healing` é igual à soma das skills do jogador, sem os minions. **A E2 não deve somar os minions** (somar quebraria o 100% e o total). Foram só 2 casos: vale conferir de novo quando houver mais logs. Isso também mostra que a dica de `STAT_META.healing` ("inclui minions") está imprecisa; sugiro corrigir o texto junto com a E2 (não alterei nada).
- Skills indiretas: 6 de 19 numa amostra eram buffs (`indirectHealing`); **todos os 329 ids de cura** da log conferida tinham nome em `skillMap`/`buffMap`. Falta só decidir o ícone (buff × skill) na tela.
- Não conferido: se os jogadores sem Healing Stats aparecem com esses campos vazios (o log de teste tinha o addon em todos os 48).

**Aceite**
1. Dado um log com Healing Stats, quando processado, então `player_support_skills` tem uma linha por (luta, conta, skill, tipo) com o total, o total em caídos e os acertos.
2. Dado uma skill indireta (id de buff), então o nome vem do `buffMap` e `indirect = 1`.
3. Dado o mesmo jogador com duas instâncias na luta, então as skills se somam (como `mergeSameAccount` faz com dano).
4. Dado um log sem Healing Stats, então nada é gravado e a luta processa como hoje.
5. Dado a soma das skills de cura de um jogador, então ela bate com `healing` do jogador (ou a diferença é explicada nos testes).

**Arquivos:** `apps/api/src/ingest.ts` (função nova ao lado de `skillDamage`; `ExtractedPlayer.supportSkills`; soma em `mergeSameAccount`), `apps/api/src/db.ts` (tabela), `apps/api/src/store.ts` (apagar e inserir junto com `player_skills`).
**Migração:** sim, tabela nova.
**Testes:** `healing.test.ts` e `fixture.ts` (que já têm `extHealingStats`) ganham a distribuição por skill; `ingest.test.ts`.
**Impacto no servidor [estimativa]:** lê um array pequeno que já está em memória (o JSON já foi lido inteiro); ~10 skills × poucos curandeiros por luta ≈ dezenas de linhas por luta. O gargalo continua sendo o EI. Nenhum impacto em memória do EI. **Não** liga nenhuma opção nova do EI.

### E3: Cards configuráveis da Visão geral
**História.** *Como* membro do clã, *quero* escolher a métrica de cada um dos 5 cards da Visão geral e mandar o link no Discord, *para* destacar o que importa para o grupo naquele dia.

**Aceite**
0. Dado qualquer card, então o seletor da métrica fica no cabeçalho e o botão "Detalhar" no rodapé do card.
1. Dado o primeiro acesso, sem `cards` na URL, quando abro a Visão geral, então vejo 5 cards nos padrões e a URL não muda.
2. Dado o card "Uptime e tag", quando escolho "% Estabilidade" no seletor, então o card mostra o top 5 em % (sem "por minuto"), a URL ganha o valor daquele grupo em `cards=` e o detalhe abre o top 10 dessa métrica. O seletor de cada card só oferece as métricas do próprio grupo.
3. Dado `cards=offense:damage,support:xxx`, então o valor inválido (ou de outro grupo) cai no padrão daquele card e a página não quebra.
4. Dado o botão "Copiar link" que já existe no topo da tela (copia o endereço da página), então o endereço carrega `cards=` mesmo quando a escolha veio do navegador (a tela a coloca no endereço), e quem abrir vê os mesmos cards. *(Decidido na implementação: sem botão novo e sem `overviewQuery`. O `day=` padrão continua fora do endereço, como já era.)*
5. Dado um boon ou uptime, então o valor é ajustado pelo tempo jogado, igual ao Ranking.
6. Dado o card Suporte com "Cura + barreira" escolhida (métrica derivada, opção extra do grupo), então o card soma `healing + barrier` por minuto.

**Layout pedido pelo Jean (esboço sobre a tela atual, 28/11):** o botão **Detalhar sai do cabeçalho e desce para o rodapé de cada card** (abaixo da lista do top 5), e **no lugar dele, no cabeçalho, entra o seletor da métrica**. Hoje o `Detalhar` está em `Overview.tsx:32-40` (propriedade `action` do `Card`) e passa a ser um rodapé do próprio card; o `BoardDetail` continua abrindo embaixo da grade, como já abre. Dúvida de desenho (pergunta 11): como o seletor mostra o nome da métrica, o título fixo à esquerda ("Dano por minuto") ficaria repetido. Opção recomendada: o **seletor ocupa o lugar do título** (o valor escolhido é o título, com o estilo do título atual); alternativa: manter o título e deixar o seletor só com um rótulo curto ("Trocar").

**Decisão do Jean (pergunta 2, 28/11): os 5 cards são os 5 grupos do Ranking.** Dano, Suporte, Boons, Uptime e tag, Defesa (`STAT_GROUPS`, `shared/index.ts:197`), um card por grupo. O seletor de cada card lista **só as métricas do grupo** (`statsOfGroup(grupo)`), exatamente as colunas da aba correspondente do Ranking. Exemplo: o card Dano oferece Dano, Físico, Condi, Contribuição em downs, Kills, Downs, CC e Interrupções. Consequências:
- Os 4 cards atuais (dano, strips, cleanses, cura) deixam de existir como cards separados: strips, cleanses e cura viram opções do seletor do card **Suporte**.
- O "5º card" deixa de ser uma pergunta (o 5º é Defesa). O padrão de cada card é a primeira escolha razoável do grupo (ver pergunta 2).
- A lista de cada seletor já existe pronta (`statsOfGroup`); nada de lista nova para manter. Em **Boons**, a lista tem 30 chaves (volume por alcance squad/grupo/si): o card usa o alcance squad por padrão e um segundo seletor de alcance, como a aba do Ranking (`ScopeToggle`).
- **Defesa** tem métricas "menos é melhor" (dano recebido, mortes, vezes derrubado): ver pergunta 7.
- A URL passa a carregar **uma métrica por grupo**, não uma lista de 5 posições: `cards=` com um valor por grupo (por exemplo `offense:damage,support:healing,...`), validado contra o `statsOfGroup` do respectivo grupo.

**Arquivos:** `apps/web/src/pages/Overview.tsx` (cards, seletor, grade de 5, detalhe), `packages/shared/src/index.ts` (padrão dos cards, lista de métricas permitidas, `parseCards`, função do top que respeita o tipo da métrica; `topByRate` fica ou é substituída), `apps/web/src/lib/hooks.ts` (ler/gravar `cards` na URL sem mexer nos filtros), `packages/shared/src/i18n.ts` (títulos montados e textos do seletor, pt e en).
**Migração:** não. **Endpoint novo:** não.
**Testes:** `top.test.ts` (já cobre `topByRate`) ganha o caso por tipo de métrica; novo teste de `parseCards`; `i18n.test.ts` (chaves nos dois idiomas); `visao-geral-padrao.test.ts` se o padrão mudar.
**Impacto [estimativa]:** nenhum no servidor; no navegador, ordenar até 5 listas de algumas centenas de linhas.
**Fica de fora:** guardar a escolha no navegador (extra simples, pergunta 4); métricas "menos é melhor".

### E4: Uptime no grupo + seletor de boon e métrica
**História.** *Como* líder de squad, *quero* ver o uptime de estabilidade (e dos outros boons) no grupo de cada suporte, *para* avaliar quem mantém o grupo coberto e não só quem aplica muito volume.

**Aceite**
1. Dado uma luta com 2 grupos, quando processada, então `stabGroupUp` de cada jogador é o `% de estabilidade` médio **do grupo dele**, ponderado pelo tempo ativo, guardado na convenção "ms com o boon".
2. Dado jogador sem grupo (`grp` nulo), então não há valor (traço na tela).
3. Dado lutas já gravadas, quando o banco sobe com a versão nova, então a migração única preenche as colunas a partir de `*_up` e `grp`, e rodar de novo não muda nada.
4. Dado a aba Boons, quando escolho o boon "Estabilidade" e a métrica "Uptime no grupo", então a tabela mostra as colunas daquele boon (geração squad, grupo, própria, uptime próprio, uptime no grupo), ordenada pelo uptime no grupo.
5. Dado o filtro de função "suporte", então só suportes aparecem; a tela explica que o número é do grupo, não só do jogador.

**Arquivos:** `packages/shared/src/index.ts` (12 chaves `*GroupUp` em `STAT_KEYS`/`BASE_META`; ver `boons.ts` para não colidir com o sufixo `Group` do volume), `apps/api/src/ingest.ts` (soma por grupo depois do `mergeSameAccount`), `apps/api/src/db.ts` (colunas pelo laço existente e a migração de preenchimento com tabela temporária e `UPDATE … FROM`), `apps/web/src/components/statColumns.tsx` e `Ranking.tsx` (seletor de boon e de métrica), `i18n.ts`.
**Migração:** sim (colunas e preenchimento). Atualizar `SCHEMA_VERSION` não ajuda (o JSON não existe): a migração precisa ser por SQL.
**Testes:** `uptime.test.ts` (padrão), `boons-por-tempo.test.ts`, `boonscope.test.ts`, `db-migracao.test.ts` (preenchimento em banco antigo), `columns.test.ts`.
**Impacto [estimativa]:** a extração soma poucas dezenas de números por luta (desprezível). A migração percorre todas as linhas uma vez; **medir com banco sintético em volume** (como nos aprendizados) antes de subir, para não segurar o início do servidor.

### E5: Tela "Meses anteriores"
**História.** *Como* membro do clã, *quero* consultar o top 10 de cada métrica nos meses passados, *para* acompanhar meu desempenho e ter uma meta.

**Aceite**
1. Dado meses com `day_stats`, quando abro "Meses anteriores", então vejo a lista de meses (o atual marcado "em andamento") e escolho um.
2. Dado um mês e uma métrica, então vejo o top 10 pela mesma fórmula do Ranking, com o tempo mínimo padrão de 2 min (decisão 3; seletor 0/2/5/15/60).
3. Dado o link da tela, então mês, métrica e filtros vão na URL.
4. Dado o mês em que a E1 entrou, então a tela avisa que ele começa em DD/MM.
5. Dado nenhum mês arquivado, então a tela explica que o arquivo começou em DD/MM/AAAA.

**Arquivos:** `apps/api/src/queries.ts` e `server.ts` (rota nova de leitura sobre `day_stats`; mesma fórmula de `aggColumn`), `apps/web/src/pages/` (página nova ou seção na Visão geral; popup ou área, a decidir), `lib/api.ts`, `shared/routes.ts`, `i18n.ts`, `RetentionNotice`/README (o arquivo guarda além da retenção).
**Migração:** não. **Testes:** novo `arquivo-mensal.test.ts`; `routes.test.ts`.
**Impacto [estimativa]:** soma de ≤ 31 dias de `day_stats` (poucos milhares de linhas): milissegundos.

### E6: Skills de cura: tela, % e comparação
**História.** *Como* healer com dificuldade, *quero* ver quanto cada skill minha curou e comparar com os melhores da mesma classe, *para* saber o que mudar.

**Aceite**
1. Dado o perfil de um healer com dados da E2, quando troco para "Cura", então a tabela lista as skills por total curado, com `% da cura`, acertos e média por acerto.
2. Dado "Barreira", idem com `% da barreira`.
3. Dado a comparação com 2 a 4 jogadores, então uma seção "Habilidades" mostra, por skill, o total e o % de cada jogador lado a lado.
4. Dado jogador sem dado de cura (sem Healing Stats ou log anterior à E2), então a tela diz isso em vez de mostrar tabela vazia.

**Arquivos:** `apps/api/src/queries.ts` e `server.ts` (nova consulta no estilo de `playerSkills`, e a rota), `shared/index.ts` (tipo novo), `apps/web/src/pages/Player.tsx`, `Compare.tsx`, `lib/api.ts`, `i18n.ts`.
**Migração:** não (a tabela é da E2). **Testes:** `skills.test.ts` (padrão), `jogador.test.ts`.
**Impacto [estimativa]:** consulta por jogador sobre `player_support_skills`, igual à de dano.

---

## 5. Priorização (RICE simples)

Alcance (1 a 10 = quanto do clã usa), Impacto (0,25 a 3), Confiança (%), Esforço (pessoa-dias). Números são **julgamento meu**, não medida: serve para discutir a ordem, não para decidir sozinho.

| Entrega | Alcance | Impacto | Confiança | Esforço | RICE | Observação |
|---|---|---|---|---|---|---|
| E3 Cards | 10 | 2 | 90% | 3 | **6,0** | Maior valor imediato, sem dado novo |
| E1 Arquivo diário | 8 | 2 | 80% | 3 | **4,3** | Sem tela, mas **tem prazo** e evita perda de dado |
| E5 Meses anteriores | 8 | 2 | 70% | 3 | **3,7** | Depende da E1 |
| E4 Uptime no grupo | 6 | 2 | 70% | 4 | **2,1** | Dá para fazer retroativo |
| E2 Captura da cura | 3 | 1 | 90% (passo 0 feito) | 1,5 | **1,8** | Barata e urgente pelo mesmo motivo da E1 |
| E6 Skills de cura | 3 | 1 | 60% | 3 | **0,6** | Depende da E2 |

**Por que a ordem não segue o RICE puro.** A E3 vale mais, mas **não perde nada se esperar**. As E1 e E2 só gravam dado daqui para a frente: cada dia de atraso é histórico perdido (E1) ou cura por skill que nunca será vista (E2). Por isso elas vão primeiro, e a E3 em seguida.

---

## 6. Riscos e o que pode ficar para depois

**Riscos**
1. **Prazo do mês de novembro** (3.1): a E1 precisa chegar na produção antes de 01/12, ou o plano B é a cópia do banco do Drive.
2. **Dado guardado além da retenção.** O site diz que os logs são temporários (`RetentionNotice`, README: "o site não é um arquivo de logs"). O arquivo mensal guarda, por tempo indeterminado, **o nome da conta GW2 e o desempenho** de cada pessoa. É uma mudança de promessa: precisa de aviso na tela e no README, e de um **prazo de guarda** (pergunta 1). Além disso, as contas GW2 do arquivo **não estão ligadas** aos usuários do Discord (`users`), então o "Apagar minha conta" do site (`auth-routes.ts`) **não apagaria** essas linhas. Sem um jeito de a pessoa pedir remoção, o prazo de guarda e uma regra de anonimização precisam ser decididos antes da E5 (a E1 já grava).
3. **Migração da E4 em banco grande** pode atrasar o início do servidor: medir antes (aprendizado de SQLite sobre subconsulta correlacionada).
4. ~~Campos do EI da E2 não conferidos~~ **Conferidos no passo 0** (EI 3.32.0.0). Resta conferir os minions em mais logs (só 2 casos vistos) e o comportamento sem o addon.
5. **Uptime no grupo mal interpretado** como mérito individual: texto da tela e filtro de suporte mitigam.
6. **Heurística de função errada** (Untamed, híbridos): por isso não filtrar cura e cleanse à força.
7. **Mudança de escopo dos cards:** 5 cards na grade `xl:grid-cols-4` pede ajustar a grade (provavelmente `2xl:grid-cols-5` e 3 colunas no `xl`).
8. **Uma das coisas que não consegui avaliar:** não abri o site no navegador nesta análise. Tudo sobre tela veio da leitura do código.

**Fica para depois**
- Benchmark automático da classe (média dos 5 melhores) nas skills de cura.
- Contribuição direta ao uptime do grupo (`groupBuffs[].generation`), só para logs novos.
- Uptime de supervelocidade.
- Cards "menos é melhor" (mortes, dano recebido).
- Guardar a escolha dos cards no navegador.
- Skills por luta (a página da luta não tem skills hoje).
- Cache das consultas pesadas, se o arquivo e o ranking crescerem (já há pendência de desempenho).

---

## 7. Perguntas para você responder antes de implementar

| # | Pergunta | Minha recomendação |
|---|---|---|
| 1 | **Por quanto tempo guardar o arquivo mensal?** (e o que dizer ao clã) | 12 meses, com aviso na tela e no README; decidir antes da E5 como alguém pede remoção |
| 2 | ~~O 5º card por padrão~~ **Resolvida pelo Jean:** os 5 cards são os 5 grupos do Ranking (Dano, Suporte, Boons, Uptime e tag, Defesa), e o seletor de cada um lista as métricas do grupo. Fica a pergunta do **padrão de cada card** | Dano: Dano. Suporte: Cura. Boons: Estabilidade. Uptime e tag: % Estabilidade. Defesa: ver pergunta 7 |
| 3 | **Tempo mínimo do mês** | 60 min, com o seletor do Ranking |
| 4 | **Lembrar a escolha dos cards no navegador, além da URL?** | Sim, é pequeno; a URL sempre vence |
| 5 | **A Visão geral ganha o filtro de função?** | Sim (já existe no Ranking) |
| 6 | **Cura + barreira como métrica própria?** | Sim (3.6) |
| 7 | **Card Defesa: como tratar as métricas "menos é melhor"** (dano recebido, mortes, vezes derrubado)? | Mostrar no mesmo seletor, ordenadas do **menor para o maior**, com a nota "menos é melhor", e o padrão do card em uma métrica "mais é melhor" (esquivas) |
| 8 | **"Meses anteriores": página própria ou popup na Visão geral?** | Seção na Visão geral que abre uma lista de meses; página própria se ficar grande |
| 9 | **Posso rodar o passo 0 da E2 (EI numa log real do zip da pasta Downloads, só leitura) antes de começar?** | Sim |
| 10 | **A cópia do banco de 28/11 fica guardada à parte até a E1 ir para produção?** | Sim, é o seguro mais barato |
| 11 | **Nos cards, o seletor substitui o título ou os dois ficam?** (o `Detalhar` já decidido: vai para o rodapé do card) | O seletor no lugar do título, para o nome não aparecer duas vezes |
