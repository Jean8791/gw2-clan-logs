# Provisionar a VM Oracle Ampere A1 pelo GitHub Actions

Tenta criar **uma** VM `VM.Standard.A1.Flex` (2 OCPU, 12 GB, Ubuntu 24.04 ARM64, Always Free) a cada ~30 minutos, sem depender de máquina ligada. Não migra o site e não mexe na VM atual (1 GB).

## Como funciona

```
cron (minutos 17 e 47) ──► workflow provision-oracle-ampere
   │ PROVISION_ENABLED = false? ──► nada roda
   ▼
provision.py (um ciclo, sem laço)
   ├─ região da conta == OCI_REGION (região principal)?  não ► CRÍTICO
   ├─ já existe instância com o nome (PROVISIONING/RUNNING/STOPPED…)? sim ► não cria; se RUNNING e ainda
   │      não avisada ► Discord "criada" + tag notificado=sim
   ├─ limites livres (OCPU/RAM do A1) e boot volumes (≤ 200 GB)? não ► CRÍTICO
   ├─ dry-run? ► só informa e sai
   ├─ LaunchInstance (token novo por tentativa) ► sem vaga: sai com sucesso, sem aviso
   └─ aceito ► espera até 5 min ficar RUNNING ► valida ► Discord
```

- **Sem duplicidade:** a trava é a existência da instância (nome + estados vivos) e `concurrency` do workflow. Timeout após o pedido: a próxima execução lista as instâncias antes de qualquer nova tentativa.
- **Sem vaga** (HTTP 500 "Out of host capacity") não é falha e não gera aviso. Erros de autenticação, permissão, configuração, limite gratuito e região geram aviso no Discord e falham o job. 429: para e tenta na próxima. Rede/timeout: tenta na próxima. Resposta inesperada: sai com código 2 (job falha), sem recriar.
- **Shape fixo** `VM.Standard.A1.Flex`, no máximo 2 OCPU e 12 GB (limite Always Free vigente; confirme em *Governance > Limits, Quotas and Usage*). Boot volume de 50 GB (mínimo da Oracle: 47; total gratuito: 200).
- **Alternativas** 1×12, 1×8 e 1×6 só com `ALLOW_FALLBACK=true`. Uma instância menor continua gratuita, mas aumentar depois exige redimensionar à mão.

## Configurar

### 1. Usuário IAM dedicado (Oracle)
1. Crie o grupo `gha-provision` e o usuário `gha-provision` (sem senha de console, sem permissão de administrador) e coloque o usuário no grupo.
2. Em *API Keys*, gere um par de chaves **no seu computador** (guarde a privada em arquivo 600, fora de repositório) e envie só a pública. Anote a *fingerprint*.
3. Política (no compartimento usado; **valide no console** se o `where` aceita todas as permissões abaixo, pois a lista exata depende da Oracle):
```
allow group gha-provision to manage instances in compartment <compartimento> where any {request.permission='INSTANCE_CREATE', request.permission='INSTANCE_READ', request.permission='INSTANCE_UPDATE'}
allow group gha-provision to read instance-images in compartment <compartimento>
allow group gha-provision to use virtual-network-family in compartment <compartimento>
allow group gha-provision to read volume-family in compartment <compartimento>
allow group gha-provision to read vnic-attachments in compartment <compartimento>
allow group gha-provision to read limits in tenancy
allow group gha-provision to inspect tenancies in tenancy
allow group gha-provision to inspect availability-domains in tenancy
```
A intenção é **não** conceder `INSTANCE_DELETE`/terminar instância. Se a Oracle exigir `manage instance-family`, o usuário passa a poder apagar: nesse caso mantenha o compartimento exclusivo para esta VM.

### 2. GitHub Secrets (*Settings > Secrets and variables > Actions > Secrets*)
`OCI_TENANCY_OCID`, `OCI_USER_OCID`, `OCI_FINGERPRINT`, `OCI_PRIVATE_KEY` (conteúdo completo da chave privada), `OCI_COMPARTMENT_OCID`, `OCI_SUBNET_OCID` (sub-rede pública com portas 80/443 liberadas), `OCI_SSH_PUBLIC_KEY`, `DISCORD_WEBHOOK`.

### 3. GitHub Variables (não sensíveis)
| Variável | Padrão | Uso |
|---|---|---|
| `OCI_REGION` | obrigatória | região **principal** da conta, ex. `sa-saopaulo-1` |
| `OCI_AVAILABILITY_DOMAIN` | todos | restringe a um AD |
| `INSTANCE_NAME` | `gw2-a1` | nome da instância |
| `ALLOW_FALLBACK` | `false` | permite 1×12, 1×8, 1×6 |
| `NOTIFY_PUBLIC_IP` | `false` | inclui o IP no aviso (o Discord guarda a mensagem) |
| `PROVISION_ENABLED` | ligado | `false` pausa o agendamento |

### 4. Webhook do Discord
No canal: *Editar canal > Integrações > Webhooks > Novo webhook*, copie a URL para o Secret. O script só aceita URLs `https://discord.com/api/webhooks/...`. <!-- segredo-ok: só o prefixo -->

## Operar
- **Testar sem criar:** *Actions > Provisionar Oracle Ampere A1 > Run workflow* com `dry_run` marcado. Valida credenciais, região, limites e boot volumes. Se `free_ocpus` falhar com 404/400, o nome do limite (`standard-a1-core-count`) não vale na conta: ajuste antes de ativar.
- **Rodar de verdade:** o mesmo botão com `dry_run` desmarcado.
- **Acompanhar:** aba *Actions*; cada log termina com uma linha de resultado. OCIDs aparecem como `ocid1.***`.
- **Intervalo:** edite a linha `cron` do workflow (30 min = `17,47 * * * *`; 1 h = `17 * * * *`).
- **Depois do sucesso:** execuções seguintes veem a instância, não criam nada nem avisam. Para encerrar de vez, defina `PROVISION_ENABLED=false` ou *Actions > ... > Disable workflow*. Reativar: apague a variável (ou `true`) e *Enable workflow*. O workflow não se desativa sozinho para não dar `actions: write` ao token.
- **Conferir:** console Oracle > *Compute > Instances* (nome, shape, 2 OCPU/12 GB, estado *Running*).

## Consumo do GitHub Actions
Repositório público: runner `ubuntu-latest` padrão é **gratuito e sem limite de minutos**. Cada execução leva cerca de 30 s a 1 min (até 6 min se a Oracle aceitar e a VM demorar a subir); 48 execuções/dia ≈ 25–50 min/dia. Se o repositório virar privado, conta na franquia (2.000 min/mês no plano Free): o `uptime.yml` (15 min) já usa ~1.500, então o intervalo teria de subir para 2 h ou mais.

## Limitações e riscos
- **Gratuidade não é garantida pelo script.** Ele confere shape, teto 2 OCPU/12 GB, limites livres e boot volumes **do compartimento**; **valide no console**: boot volumes de outros compartimentos, volumes de bloco, IP reservado e tráfego de saída. Alerta de orçamento não bloqueia cobrança. Conta **Pay As You Go** pode cobrar se algo passar do gratuito: não faça upgrade sem conferir.
- Acima do limite gratuito a Oracle desativa as instâncias A1 e apaga em 30 dias.
- Aviso crítico repete a cada execução (sem estado entre elas): ao receber um, corrija ou pause com `PROVISION_ENABLED=false`.
- Agendamentos de repositório sem atividade por 60 dias são desativados pelo GitHub; o `cron` só vale na branch padrão.
- A Oracle não documenta o comportamento do `opc-retry-token` após falha de capacidade; por isso cada tentativa usa token novo e a proteção contra duplicidade é a listagem.
- A trava contra duplicidade é o **nome** da instância: renomear a VM à mão ou mudar `INSTANCE_NAME` depois de criada permite uma segunda tentativa (o limite livre de OCPU/RAM do A1 ainda a barra).
- As actions usam tag (`@v4`, `@v5`), não SHA, e as dependências transitivas do `oci` não têm lockfile com hashes: risco de cadeia de suprimentos aceito por simplicidade.
- O código de acesso à Oracle (`OciGateway`) não é coberto pelos testes (que são sem rede): o dry-run é o teste dele.

## Segurança
Segredos só em GitHub Secrets; a chave privada vai direto para o SDK (`key_content`), nunca para arquivo, log, cache ou artefato (checkout sem credencial persistida, sem `actions/cache`). `permissions: contents: read`. Para trocar a chave: gere outra, suba a pública, atualize os Secrets e remova a antiga. Vazou algo? Apague a API key no console Oracle e o Secret.

## Testes
`python3 -m unittest discover -s tests/oracle -v` (sem rede e sem a lib `oci`; roda no CI).
