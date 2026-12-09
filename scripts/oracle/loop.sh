#!/usr/bin/env bash
# Repete o provision.py (uma tentativa por execução) até você parar o container.
# Lê os segredos de $SEGREDOS a cada ciclo, então corrigir um arquivo não exige reiniciar.
#   INTERVALO       segundos entre tentativas (padrão 300)
#   VARIACAO        até quantos segundos somar ao intervalo, ao acaso (padrão 60)
#   ESPERA_CRITICO  segundos de espera depois de um erro crítico, para não repetir o aviso (padrão 21600)
#   CICLOS          para depois de N ciclos; 0 = sem fim (padrão), útil para testar
#   PROVISION_CMD   comando de uma tentativa (padrão: python provision.py)
set -u
SEGREDOS="${SEGREDOS:-/run/segredos}"
INTERVALO="${INTERVALO:-300}"
VARIACAO="${VARIACAO:-60}"
ESPERA_CRITICO="${ESPERA_CRITICO:-21600}"
CICLOS="${CICLOS:-0}"
PROVISION_CMD="${PROVISION_CMD:-python provision.py}"

log() { printf '%s loop: %s\n' "$(date -u +%FT%TZ)" "$*"; }

SEM_CONFIG=70  # código próprio de "configuração incompleta"; o provision.py só devolve 0, 1 ou 2

# oci.env é lido como dado (NOME=valor, sem aspas, sem executar nada) e só aceita estes nomes.
carregar_oci_env() {
  local linha nome
  while IFS= read -r linha || [ -n "$linha" ]; do
    linha="${linha%$'\r'}"
    case "$linha" in ''|'#'*) continue ;; esac
    nome="${linha%%=*}"
    case "$nome" in
      OCI_*|PROVISION_ENABLED|GITHUB_REPOSITORY|INSTANCE_NAME|ALLOW_FALLBACK|NOTIFY_PUBLIC_IP)
        [[ "$nome" =~ ^[A-Z][A-Z0-9_]*$ && "$linha" == *=* ]] && export "$nome=${linha#*=}" ;;
      *) log "variável de oci.env ignorada: ${nome%% *}" ;;
    esac
  done < "$SEGREDOS/oci.env"
}

carregar_segredos() {
  local arquivo
  for arquivo in oci.env oci_api_key.pem github.token; do
    [ -e "$SEGREDOS/$arquivo" ] || { log "falta $SEGREDOS/$arquivo"; return 1; }
    [ -r "$SEGREDOS/$arquivo" ] || { log "sem permissão de leitura em $SEGREDOS/$arquivo"; return 1; }
  done
  carregar_oci_env
  OCI_PRIVATE_KEY="$(cat "$SEGREDOS/oci_api_key.pem")"
  GITHUB_TOKEN="$(cat "$SEGREDOS/github.token")"
  export OCI_PRIVATE_KEY GITHUB_TOKEN
  if [ -r "$SEGREDOS/discord.url" ]; then
    DISCORD_WEBHOOK="$(cat "$SEGREDOS/discord.url")"
    export DISCORD_WEBHOOK
  elif [ -e "$SEGREDOS/discord.url" ]; then
    log "sem permissão de leitura em $SEGREDOS/discord.url; sigo sem avisar no Discord"
  fi
}

# Numa subshell: o que um ciclo carrega não sobra no seguinte.
tentar() {
  carregar_segredos || return "$SEM_CONFIG"
  exec $PROVISION_CMD
}

ciclo=0
while :; do
  ciclo=$((ciclo + 1))
  espera=$((INTERVALO + RANDOM % (VARIACAO + 1)))
  ( tentar )
  codigo=$?
  if [ "$codigo" -eq 1 ]; then
    log "erro crítico (código 1); espero $((ESPERA_CRITICO / 60)) min antes de tentar de novo"
    espera="$ESPERA_CRITICO"
  elif [ "$codigo" -eq "$SEM_CONFIG" ]; then
    log "configuração incompleta; tento de novo em ${espera}s"
  fi
  [ "$CICLOS" -gt 0 ] && [ "$ciclo" -ge "$CICLOS" ] && break
  sleep "$espera"
done
