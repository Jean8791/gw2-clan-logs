# Provisionar a VM Oracle Ampere A1 pelo GitHub Actions

Tenta criar **uma** VM `VM.Standard.A1.Flex` (2 OCPU, 12 GB, Ubuntu 24.04 ARM64, Always Free) a cada ~30 minutos, sem depender de máquina ligada. Não migra o site e não mexe na VM atual (1 GB).

Para tentar também a partir da sua máquina, com a mesma trava, veja [scripts/oracle/README.md](../../scripts/oracle/README.md).

## Desligado por padrão

| Situação | Resultado |
|---|---|
| Agendado, sem a Variable `PROVISION_ENABLED` | o job nem começa |
| Agendado, `PROVISION_ENABLED=true` | tentativa real |
| Manual, `dry_run` marcado (padrão do botão) | **só lê** a Oracle, mesmo desligado |
| Manual, `dry_run` desmarcado, sem `PROVISION_ENABLED=true` | o script sai sem tocar na Oracle |
| Manual, `dry_run` desmarcado, `PROVISION_ENABLED=true` | tentativa real |

Só o texto exato `true` liga. Faltar variável, Secret ou valor nunca autoriza criar nada.

## Como funciona

```
cron (minutos 17 e 47) ──► workflow (PROVISION_ENABLED=true?) ──► provision.py (um ciclo, sem laço)
   ├─ região da conta == OCI_REGION (região principal)?            não ► CRÍTICO
   ├─ pré-verificação (só leitura): compartimento, sub-rede pública, imagem Ubuntu 24.04 aarch64,
   │      shape compatível, Availability Domains                    falhou ► CRÍTICO
   ├─ instâncias da automação (nome OU tag gerenciado-por): >1 ► CRÍTICO; 1 ► não cria;
   │      se RUNNING e ainda não avisada ► Discord + tag notificado=sim
   ├─ pedido anterior pendente (issue) e nenhuma VM visível         sim ► CRÍTICO (nada é pedido)
   ├─ consumo da conta toda: A1 (OCPU/RAM, inclusive paradas) e volumes (boot + bloco, inclusive soltos)
   │      não cabe, ou não deu para medir ► CRÍTICO (nada é criado)
   ├─ dry-run? ► só informa e sai (nenhuma escrita, nenhum Discord)
   ├─ anota "pendente" na issue (não conseguiu ► CRÍTICO, nada é pedido)
   ├─ LaunchInstance com token estável por janela de 30 min
   │      sem capacidade (500 "Out of host capacity") ► libera e tenta a próxima combinação/AD; no fim sai OK
   │      outra recusa definitiva (400/401/403/404/429/limite) ► libera
   │      timeout / 5xx / 409 (inconclusivo) ► reconcilia: relê a lista 4× (20 s); não apareceu ► fica pendente
   └─ aceito ► espera até 5 min a VM ligar ► valida ► Discord ► tag notificado=sim
          ► relê a lista: a VM aparece ► libera; não aparece ► fica pendente
```

### Duplicidade e consistência eventual
- **Dono da VM:** a VM criada recebe a tag `gerenciado-por=provision-a1`. A automação a reconhece pela tag **ou** pelo nome, então renomear à mão não libera uma segunda criação. Mais de uma VM da automação é erro crítico.
- **Pedido em andamento (issue):** antes de cada `LaunchInstance` o workflow grava `estado: pendente` numa issue aberta pelo `github-actions[bot]` (ou pelo dono do repositório, no caso da execução local) com o título `provision-a1: pedido de criação na Oracle (feche esta issue para liberar)`. Ela volta a `estado: livre` só quando a Oracle recusa o pedido em definitivo ou quando a VM aparece na listagem. **Um `LaunchInstance` aceito não basta:** a listagem pode atrasar, então o pedido segue pendente até a VM ser vista nela, na mesma execução ou numa seguinte. **Enquanto estiver pendente e sem VM visível, nenhum pedido novo sai** (job vermelho). Se a issue não puder ser lida ou gravada, nada é pedido; com a VM já visível, essa falha não impede o aviso. Issues de outros autores são ignoradas. A primeira criação da issue notifica quem acompanha o repositório; as edições do corpo não.
- **Liberar à mão:** confira no console da Oracle (*Compute > Instances*, no compartimento `gw2-a1`, e os *Boot volumes*) que **não há VM ativa nem em criação, nem boot volume sobrando**, e só então **feche a issue**. A próxima execução abre outra quando for pedir. Vale também quando a Oracle aceitou o pedido e encerrou a VM antes de ela ser vista na listagem: a issue fica pendente até você fechá-la.
- **Token (`opc-retry-token`):** a Oracle o descreve como forma de repetir um pedido após timeout ou erro de servidor sem executá-lo duas vezes, válido por 24 h e invalidável por operações conflitantes. A Oracle **não documenta** o comportamento do token depois de uma falha de capacidade nem de uma VM apagada. Por isso o token é **estável por janela de 30 minutos** (para a mesma combinação compartimento, nome, AD, OCPU, RAM): repetir um pedido na mesma janela devolve a VM já criada em vez de criar outra, e um token "queimado" não trava as execuções seguintes. Entre janelas, a proteção é a issue do pedido em andamento e a leitura da lista de instâncias (tag/nome) no começo de cada execução.
- **Resposta inconclusiva** nunca leva a outro pedido, nem na mesma execução nem nas seguintes. Mais de uma VM encontrada, inclusive na reconciliação, é erro crítico.

### Gratuidade
- O script **não usa os "limites de serviço"** da OCI como prova de gratuidade (são tetos da conta, não a franquia Always Free). Ele soma, em **todos os compartimentos da conta** (`access_level=ANY`, inclusive os que estão em exclusão): OCPU/RAM de todas as instâncias A1 não terminadas (ligadas ou paradas) e GB de boot volumes (inclusive soltos) e volumes de bloco não terminados. Só cria se `A1 usado + pedido ≤ 2 OCPU / 12 GB` e `armazenamento + 50 GB ≤ 200 GB`.
- Se não conseguir medir (falta permissão de leitura em algum compartimento, ou volume sem tamanho informado), **bloqueia** a criação. Um compartimento em exclusão que a Oracle não deixe ler também bloqueia, até a exclusão terminar.
- Valores (página Always Free Resources da Oracle, consultada em 2026-12-02, e confirmados pelo dono da conta): A1 com 2 OCPU e 12 GB no total (o antigo 4/24 acabou), 200 GB de armazenamento em bloco/boot (mínimo de 47 GB por boot volume), só na região principal. Fontes secundárias divergem na data da mudança: **revalide em *Governance > Limits, Quotas and Usage* na sua conta**. Errar para menos só bloqueia mais.
- Shape fixo `VM.Standard.A1.Flex`, boot de 50 GB. Alternativas 1×12, 1×8, 1×6 só com `ALLOW_FALLBACK=true` (se a Oracle recusar a proporção, passa para a próxima).
- **O script não impede cobrança** e não habilita Pay As You Go. Verificação manual obrigatória no console (*Governance > Cost Analysis*): confira que a conta é *Always Free*/trial sem upgrade, que nada fora do gratuito foi criado (IP reservado, tráfego de saída, backups de volume além de 5, Load Balancer, NAT Gateway), e o consumo de cada compartimento. Alerta de orçamento não bloqueia gasto.

## Configurar

### 1. Compartimento exclusivo e usuário IAM (Oracle)
1. Crie o compartimento `gw2-a1` (filho do raiz), **separado do servidor em produção**, e nele uma VCN com sub-rede **pública** (portas 80/443/22 liberadas na security list). Assim as permissões de escrita nunca tocam a produção.
2. Crie o grupo e o usuário `gha-provision` (sem senha de console, sem administrador; a Oracle exige um e-mail para criar o usuário) e gere a API key **no seu computador** (privada em arquivo 600 fora de repositório; só a pública vai para o console). Anote a *fingerprint*.
3. Política sugerida (**valide no construtor de políticas e com o dry-run; não presuma que está completa**):
```
# escrita: só no compartimento novo; sem apagar nada
allow group gha-provision to manage instances in compartment gw2-a1 where any {request.permission='INSTANCE_CREATE', request.permission='INSTANCE_READ', request.permission='INSTANCE_UPDATE'}
allow group gha-provision to use virtual-network-family in compartment gw2-a1
allow group gha-provision to use volume-family in compartment gw2-a1
# leitura: para medir o consumo gratuito em todos os compartimentos
allow group gha-provision to read instance-family in tenancy
allow group gha-provision to read volume-family in tenancy
allow group gha-provision to inspect compartments in tenancy
allow group gha-provision to inspect tenancies in tenancy
```
`inspect compartments in tenancy` é o que permite o `access_level=ANY` e a listagem dos Availability Domains (não existe o tipo `availability-domains`: a Oracle recusa a política com *No permissions found*).

Sem permissão de excluir instância, volume ou rede, e nada de escrita no compartimento da VM atual. Se a Oracle exigir `manage instance-family` para o `LaunchInstance`, a VM nova passa a poder ser apagada pela automação (a atual, não): mantenha o compartimento exclusivo e confira. Se a leitura tenancy-wide for negada, o script bloqueia a criação em vez de arriscar.

### 2. GitHub Secrets (*Settings > Secrets and variables > Actions > Secrets*)
`OCI_TENANCY_OCID`, `OCI_USER_OCID`, `OCI_FINGERPRINT`, `OCI_PRIVATE_KEY` (conteúdo completo), `OCI_COMPARTMENT_OCID` (o `gw2-a1`), `OCI_SUBNET_OCID`, `OCI_SSH_PUBLIC_KEY` (formato `ssh-ed25519 AAAA...`, validado), `DISCORD_WEBHOOK` (opcional).

### 3. GitHub Variables
| Variável | Padrão | Uso |
|---|---|---|
| `PROVISION_ENABLED` | **desligado** | `true` autoriza criar. Pausa: apague ou ponha `false` |
| `OCI_REGION` | obrigatória | região **principal**, ex. `sa-saopaulo-1` |
| `OCI_AVAILABILITY_DOMAIN` | todos | restringe a um AD |
| `INSTANCE_NAME` | `gw2-a1` | nome da instância |
| `ALLOW_FALLBACK` | `false` | permite 1×12, 1×8, 1×6 |
| `NOTIFY_PUBLIC_IP` | `false` | inclui o IP no aviso (o Discord guarda a mensagem) |

### 4. Webhook do Discord (opcional)
No canal: *Editar canal > Integrações > Webhooks > Novo webhook*. O script só aceita `https://discord.com/api/webhooks/...` (sem porta, sem usuário na URL) e **não segue redirecionamentos**. Sem webhook o aviso vira só log; o sucesso continua visível na aba *Actions*. <!-- segredo-ok: só o prefixo -->

## Operar
- **Testar sem criar:** *Actions > Provisionar Oracle Ampere A1 > Run workflow* com `dry_run` marcado. Funciona com `PROVISION_ENABLED` desligado. Lê: região principal, compartimento, sub-rede, imagem Ubuntu 24.04 aarch64, shape, ADs, consumo A1 e de volumes, e a issue do pedido. **Não escreve nada e não manda Discord.** O dry-run **não prova** que as permissões de criar estão certas: `INSTANCE_CREATE`, criação da VNIC/IP público, volume de boot e uso da imagem só se confirmam numa criação real (um erro 404/403 nela vira aviso crítico).
- **Testar a trava (antes de ativar):** *Run workflow* com `testar_trava=gravar` e, depois de terminar, outra vez com `testar_trava=conferir`. A segunda precisa dizer "Teste OK". Usa uma issue própria (`provision-a1: teste da trava (pode fechar)`), não toca na Oracle nem na trava de verdade; feche a issue depois.
- **Ativar:** crie a Variable `PROVISION_ENABLED=true`. **Parar:** apague a variável (ou *Disable workflow*).
- **Acompanhar:** aba *Actions*; OCIDs aparecem como `ocid1.***`. Códigos de saída: 0 normal/sem vaga, 1 crítico (job vermelho e e-mail do GitHub), 2 resposta inconclusiva.
- **Intervalo:** edite o `cron` do workflow (30 min = `17,47 * * * *`; 1 h = `17 * * * *`).
- **Depois do sucesso:** a existência da VM (tag) bloqueia novas criações e o aviso sai uma vez. **O workflow continua rodando** (só lê) até você agir: defina `PROVISION_ENABLED=false`. O workflow não se desativa sozinho para não dar `actions: write` ao token; a mensagem do Discord pede essa ação.
- **RUNNING não é pronto:** o aviso diz só que a Oracle mostra a VM ligada. SO inicializado e SSH **não** são verificados: teste `ssh` antes de migrar.
- **Avisos críticos:** nas execuções agendadas vão ao Discord só nas execuções das 12h UTC (**até 2 por dia**, sujeito a atraso do cron do GitHub); manuais sempre. O job vermelho e o e-mail do GitHub continuam a cada execução até você corrigir ou pausar.

## Consumo do GitHub Actions
Repositório público: `ubuntu-latest` padrão é **gratuito e sem limite de minutos**. Cada execução leva ~1 min (até ~7 min se a Oracle aceitar a VM). Se o repositório virar privado, conta na franquia (2.000 min/mês no Free): o `uptime.yml` já usa ~1.500, então o intervalo teria de subir para 2 h ou mais.

## Segurança e dependências
- Segredos só em GitHub Secrets; a chave privada vai direto para o SDK (`key_content`), nunca para arquivo, log, cache ou artefato. `permissions: contents: read` e `issues: write` (só para a issue do pedido; o token vale apenas durante o job), checkout sem credencial persistida, sem `actions/cache`. O repositório é público: logs sem OCID, IP ou nome de conta.
- **Actions fixadas por SHA completo** (`checkout` v4.3.1, `setup-python` v5.6.0). Atualize trocando o SHA e a tag no comentário.
- **Dependências com hash:** `scripts/oracle/requirements.in` → `requirements.txt` (`pip-compile --generate-hashes`), instalado com `pip install --require-hashes`. `pip-audit` na data da geração: nenhuma vulnerabilidade conhecida. Para atualizar: edite o `.in`, recompile e rode `pip-audit -r scripts/oracle/requirements.txt`.
- Trocar a chave: gere outra, suba a pública, atualize os Secrets, remova a antiga. Vazou algo? Apague a API key no console e o Secret.

## Testes
`python3 -m unittest discover -s tests/oracle -v`. Os de lógica (`test_provision.py`) rodam sem rede e sem a lib `oci`; os do gateway (`test_gateway.py`) usam o SDK real com clientes simulados (instale com `pip install --require-hashes -r scripts/oracle/requirements.txt`; sem a lib são pulados; o CI roda tudo). Nenhum cria recurso na Oracle.

## Limitações conhecidas
- Quem tem escrita no repositório pode fechar ou editar a issue do pedido e, com isso, liberar a trava.
- Se a gravação de "livre" falhar depois de uma recusa definitiva, a issue fica pendente à toa: feche-a.
- O limite exato dos nomes e permissões da Oracle só se confirma na conta real (dry-run e primeira criação).
- Backups de volume, IP reservado, tráfego de saída e demais serviços não são medidos.
- Timeout ou resposta inconclusiva no pedido de criação deixam o job vermelho (código 2) mesmo sem erro da sua parte: é de propósito, o resultado é desconhecido.
- O único estado fora da Oracle é a issue do pedido: o aviso crítico diário é por horário, não por memória.
