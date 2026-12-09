# Tentar criar a VM A1 na sua máquina (Docker)

Roda o `provision.py` a cada ~5 minutos num container, em paralelo ao workflow do GitHub. Os dois usam a **mesma trava** (a issue "pedido de criação", que vale se aberta pelo `github-actions[bot]` ou pelo dono do repositório), e a exclusão é por melhor esforço: a trava é lida e depois gravada, sem atomicidade, então numa coincidência de segundos os dois poderiam pedir. O `provision.py` ainda confere o consumo A1 da conta antes de pedir. Não feche a issue da trava (`provision-a1: pedido de criação na Oracle`) a não ser para liberar à mão. Detalhes do script em [docs/infrastructure/ORACLE_AMPERE_PROVISIONING.md](../../docs/infrastructure/ORACLE_AMPERE_PROVISIONING.md).

## Segredos (pasta `~/.config/gw2-provision/`, modo 700, arquivos 600, fora do repositório)

Crie a pasta **antes** de subir o container (`mkdir -p ~/.config/gw2-provision && chmod 700 ~/.config/gw2-provision`). Se ela não existir, o Docker a cria como root e o container não consegue ler nada.

| Arquivo | Conteúdo |
|---|---|
| `oci.env` | uma linha `NOME=valor` por variável (modelo abaixo) |
| `oci_api_key.pem` | a chave privada da API da Oracle |
| `github.token` | token fine-grained só deste repositório, só com *Issues: Read and write* |
| `discord.url` | URL do webhook do Discord (opcional) |

Modelo do `oci.env` (os mesmos valores dos Secrets e Variables do GitHub). Uma linha `NOME=valor` por variável, **sem aspas**: o texto depois do `=` vale como está, com espaços e `$`. Só valem os nomes do modelo e, opcionais, `INSTANCE_NAME`, `ALLOW_FALLBACK` e `NOTIFY_PUBLIC_IP`; qualquer outro é ignorado e o nome aparece no log. O dry-run vem só do ambiente (`DRY_RUN=true` ao subir o compose), nunca do arquivo.

```
OCI_TENANCY_OCID=
OCI_USER_OCID=
OCI_FINGERPRINT=
OCI_REGION=sa-saopaulo-1
OCI_COMPARTMENT_OCID=
OCI_SUBNET_OCID=
OCI_SSH_PUBLIC_KEY=
GITHUB_REPOSITORY=dono/repositorio
PROVISION_ENABLED=true
```

Os arquivos são relidos a cada ciclo: corrigir um deles não exige reiniciar.

## Usar

```
docker compose -f scripts/oracle/docker-compose.yml up -d --build   # sobe e passa a subir junto com o Docker
docker logs -f provision-a1                                         # acompanha
docker compose -f scripts/oracle/docker-compose.yml down            # para
```

- **Testar sem criar nada:** `DRY_RUN=true docker compose -f scripts/oracle/docker-compose.yml up --build` (só lê a Oracle).
- **Usuário do container:** precisa ler os arquivos 600. Se o seu `id -u` não for 1000, suba com `PROVISION_UID=$(id -u)`.
- **Intervalo:** `INTERVALO=600` (segundos) muda de 5 para 10 minutos.

## Cuidados

- **Só para repositório de usuário.** O "dono" da trava é o prefixo de `GITHUB_REPOSITORY`. Em repositório de organização esse nome é o da organização, e a issue aberta pelo seu token pessoal não seria reconhecida.
- **Quando a VM for criada** (aviso no Discord ou no log), **pare o container** e pause o workflow (`PROVISION_ENABLED=false` nas Variables).
- **Máquina desligada = sem tentativas locais.** O workflow continua cobrindo.
- **Erro crítico** (credencial errada, variável faltando no `oci.env`, limite, e também uma falha passageira do GitHub ao ler a trava): o loop espera 6 h antes de tentar de novo, para não repetir o aviso. Corrigiu o arquivo e quer tentar já? `docker restart provision-a1`.
- **O token do GitHub expira** (sugestão: 90 dias). Expirado, a trava falha, o script não pede nada e conta como erro crítico (aviso no Discord com o motivo, espera de 6 h). Gere outro, troque o arquivo e rode `docker restart provision-a1`.
