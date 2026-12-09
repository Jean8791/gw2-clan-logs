#!/usr/bin/env python3
"""Tenta criar UMA instância Oracle Ampere A1 (Always Free) por execução.

Roda no GitHub Actions. Um ciclo e sai, sem laço infinito.
Só cria algo com PROVISION_ENABLED=true e DRY_RUN desligado; o dry-run só lê.
Códigos de saída: 0 = nada a fazer / sem vaga / tentar depois; 1 = erro crítico
(autenticação, permissão, configuração, consumo gratuito); 2 = resposta inconclusiva.
"""
import hashlib
import json
import os
import re
import socket
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone

SHAPE = "VM.Standard.A1.Flex"  # fixo de propósito: outro shape poderia gerar cobrança
MAX_OCPUS, MAX_MEMORY_GB = 2, 12  # Always Free do A1, somando todas as instâncias da conta
BOOT_VOLUME_GB = 50  # mínimo da Oracle é 47
STORAGE_TOTAL_GB = 200  # boot volumes + volumes de bloco da conta toda
ATTEMPTS = [(2, 12), (1, 12), (1, 8), (1, 6)]  # só a primeira vale sem ALLOW_FALLBACK
LIVE_STATES = {"PROVISIONING", "STARTING", "RUNNING", "STOPPING", "STOPPED"}
DEAD_STATES = {"TERMINATING", "TERMINATED"}  # qualquer outro estado (ex.: MOVING) ainda é uma VM existente
TAG_KEY, TAG_VALUE = "gerenciado-por", "provision-a1"
POLL_SECONDS, POLL_LIMIT_SECONDS = 15, 300
RECONCILE_TRIES, RECONCILE_WAIT = 4, 20
EXIT_OK, EXIT_CRITICAL, EXIT_INCONCLUSIVE = 0, 1, 2
OFF, DRY, REAL = "desligado", "dry-run", "real"
BOT = "github-actions[bot]"
STATE_TITLE = "provision-a1: pedido de criação na Oracle (feche esta issue para liberar)"
TEST_TITLE = "provision-a1: teste da trava (pode fechar)"
FREE, PENDING = "estado: livre", "estado: pendente"

CAPACITY, LIMIT, AUTH, PERMISSION, CONFIG, RATE, INCONCLUSIVE = (
    "capacity", "limit", "auth", "permission", "config", "rate", "inconclusive")

SSH_KEY = re.compile(r"(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)) [A-Za-z0-9+/]+={0,3}( \S.*)?")


class ApiError(Exception):
    def __init__(self, status, code, message=""):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message = status, code, message


class NetworkError(Exception):
    """Rede ou timeout: o resultado da chamada é desconhecido."""


class ConfigError(Exception):
    pass


class StateError(Exception):
    """Não deu para ler ou gravar a anotação do pedido em andamento."""


def redact(text):
    """O repositório é público: OCIDs não vão para o log."""
    return re.sub(r"ocid1\.[A-Za-z0-9._-]+", "ocid1.***", str(text))


def log(msg):
    print(redact(msg), flush=True)


def _flag(env, nome):
    return env.get(nome, "").strip().lower() == "true"


def mode_from_env(env):
    """Sem PROVISION_ENABLED=true nada é criado; o dry-run manual sempre pode ler."""
    if _flag(env, "DRY_RUN"):
        return DRY
    return REAL if _flag(env, "PROVISION_ENABLED") else OFF


@dataclass
class Config:
    region: str
    compartment: str
    subnet: str
    ssh_key: str
    tenancy: str = ""
    user: str = ""
    fingerprint: str = ""
    private_key: str = ""
    name: str = "gw2-a1"
    availability_domain: str = ""
    enabled: bool = False
    allow_fallback: bool = False
    notify_ip: bool = False
    dry_run: bool = False

    @classmethod
    def from_env(cls, env):
        obrigatorias = {"OCI_TENANCY_OCID": "tenancy", "OCI_USER_OCID": "user", "OCI_FINGERPRINT": "fingerprint",
                        "OCI_PRIVATE_KEY": "private_key", "OCI_REGION": "region",
                        "OCI_COMPARTMENT_OCID": "compartment", "OCI_SUBNET_OCID": "subnet",
                        "OCI_SSH_PUBLIC_KEY": "ssh_key"}
        faltando = [k for k in obrigatorias if not env.get(k, "").strip()]
        if faltando:
            raise ConfigError("variáveis ausentes: " + ", ".join(faltando))
        nome = env.get("INSTANCE_NAME", "").strip() or "gw2-a1"
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", nome):
            raise ConfigError("INSTANCE_NAME inválido")
        if not SSH_KEY.fullmatch(env["OCI_SSH_PUBLIC_KEY"].strip()):
            raise ConfigError("OCI_SSH_PUBLIC_KEY não parece uma chave SSH pública")
        return cls(**{campo: env[k].strip() for k, campo in obrigatorias.items()}, name=nome,
                   availability_domain=env.get("OCI_AVAILABILITY_DOMAIN", "").strip(),
                   enabled=_flag(env, "PROVISION_ENABLED"), allow_fallback=_flag(env, "ALLOW_FALLBACK"),
                   notify_ip=_flag(env, "NOTIFY_PUBLIC_IP"), dry_run=_flag(env, "DRY_RUN"))


def build_attempts(allow_fallback):
    return ATTEMPTS[:] if allow_fallback else ATTEMPTS[:1]


def classify(err):
    texto = f"{err.code} {err.message}".lower()
    if err.status == 401:
        return AUTH
    if err.status == 403 or err.code == "NotAuthorizedOrNotFound":
        return PERMISSION
    if err.status == 429:
        return RATE
    if err.code == "LimitExceeded":
        return LIMIT
    if err.status == 500 and "capacity" in texto:
        return CAPACITY  # única rejeição definitiva: a Oracle disse que não criou
    if err.status == 400:
        return CONFIG
    return INCONCLUSIVE  # 409, outros 5xx: pode ter criado


def retry_token(cfg, ad, ocpus, memory, agora):
    """Estável por janela de 30 min: repetir um pedido inconclusivo na mesma janela devolve a VM já
    criada em vez de criar outra. Janela curta de propósito: um token "queimado" por falha de capacidade
    (caso que a Oracle não documenta) ou uma VM já apagada não travam as execuções seguintes. Entre
    execuções, quem impede a duplicata é a anotação do pedido (IssueState) e a lista de instâncias."""
    janela = f"{agora:%Y%m%d%H}{agora.minute // 30}"
    return hashlib.sha256(f"{cfg.compartment}|{cfg.name}|{ad}|{ocpus}|{memory}|{janela}".encode()).hexdigest()[:40]


# ---------- avisos no Discord ----------

def valid_webhook(url):
    u = urllib.parse.urlparse(url)
    return (u.scheme == "https" and u.hostname == "discord.com" and u.port is None and u.username is None
            and u.path.startswith("/api/webhooks/"))  # segredo-ok: só o prefixo


class _SemRedirecionar(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _abrir(req):
    return urllib.request.build_opener(_SemRedirecionar).open(req, timeout=10)


def post_discord(url, text):
    if not valid_webhook(url):
        log("Webhook do Discord recusado: precisa ser https, discord.com e /api/webhooks/.")
        return False
    req = urllib.request.Request(
        url, data=json.dumps({"content": text[:1900]}).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "provision-a1"})
    try:
        _abrir(req).close()
        return True
    except Exception as e:  # o aviso nunca derruba a execução
        log(f"Falha ao avisar no Discord ({type(e).__name__}).")
        return False


def _so_log(kind, text):
    log(f"dry-run: aviso '{kind}' não enviado ao Discord: {text}")
    return True


def make_notifier(url, event="", dry_run=False, now=None):
    """Discord é opcional (sem URL, vale o log). Crítico agendado: só nas execuções das 12h UTC (até 2 por dia)."""
    if dry_run:
        return _so_log

    def notify(kind, text):
        agora = now or datetime.now(timezone.utc)
        if kind == "critico" and event == "schedule" and agora.hour != 12:
            log("Aviso crítico agendado fora da janela diária (12h UTC); vale o log e o e-mail do GitHub.")
            return True
        if not url:
            log("DISCORD_WEBHOOK não definido; vale o log.")
            return True
        return post_discord(url, text)
    return notify


def success_text(cfg, inst, ip):
    linhas = [
        f"✅ Instância **{cfg.name}** criada: a Oracle a mostra como {inst['state']}.",
        "Ainda não verificado: SO inicializado e SSH. Teste o acesso antes de migrar o site.",
        f"Região: {cfg.region} | AD: {inst['ad']}",
        f"Shape: {inst['shape']} | Arquitetura: ARM64 (aarch64)",
        f"OCPUs: {inst['ocpus']} | RAM: {inst['memory']} GB | SO: Ubuntu 24.04",
    ]
    if cfg.notify_ip and ip:
        linhas.append(f"IP público: {ip}")
    linhas.append(f"Horário: {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC")
    linhas.append(f"Console: https://cloud.oracle.com/compute/instances/{inst['id']}?region={cfg.region}")
    linhas.append("Novas criações estão bloqueadas, mas o agendamento continua rodando: "
                  "AÇÃO MANUAL: defina PROVISION_ENABLED=false ou desative o workflow.")
    return "\n".join(linhas)


# ---------- anotação do pedido em andamento ----------

def _github(token, method, path, body=None):
    req = urllib.request.Request(
        "https://api.github.com" + path, method=method, data=json.dumps(body).encode() if body else None,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json", "User-Agent": "provision-a1"})
    try:
        with _abrir(req) as resposta:
            return json.load(resposta)
    except Exception as e:  # sem a anotação nada é pedido, então todo erro bloqueia
        raise StateError(f"GitHub {method}: {type(e).__name__} {getattr(e, 'code', '')}".strip()) from None


class IssueState:
    """A Oracle pode demorar a listar uma VM criada por um pedido sem resposta. Por isso o pedido é
    anotado numa issue ANTES de sair e só é liberado com recusa definitiva ou com a VM na listagem.
    Só valem issues abertas pelo bot (workflow) ou pelo dono do repositório (execução local), pois o
    repositório é público; fechar a issue libera à mão."""

    def __init__(self, repo, token, send=_github, title=STATE_TITLE):
        self.repo, self.token, self.send, self.title = repo, token, send, title
        self.autores = (BOT.lower(), repo.split("/")[0].lower())
        self.numero = None

    def _issues(self):
        for autor in self.autores:
            pagina = 1
            while True:
                lote = self.send(self.token, "GET", f"/repos/{self.repo}/issues?state=open&per_page=100"
                                 f"&creator={urllib.parse.quote(autor)}&page={pagina}")
                yield from (i for i in lote if i["title"] == self.title and "pull_request" not in i
                            and i["user"]["login"].lower() in self.autores)
                if len(lote) < 100:
                    break
                pagina += 1

    def pending(self):
        """Número da issue com pedido pendente, ou None. Corpo irreconhecível conta como pendente."""
        for issue in self._issues():
            self.numero = issue["number"]
            if not (issue["body"] or "").startswith(FREE):
                return self.numero
        return None

    def _gravar(self, estado):
        corpo = (f"{estado}\n\nAtualizado em {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC pelo workflow ou pela execução local. "
                 "Pendente: só feche depois de confirmar no console que não há VM ativa nem em criação, nem boot volume sobrando.")
        if self.numero:
            self.send(self.token, "PATCH", f"/repos/{self.repo}/issues/{self.numero}", {"body": corpo})
        else:
            self.numero = self.send(self.token, "POST", f"/repos/{self.repo}/issues",
                                    {"title": self.title, "body": corpo})["number"]

    def mark(self):
        self._gravar(PENDING)

    def clear(self):
        self._gravar(FREE)


def testar_trava(estado, etapa):
    """Prova, no GitHub real e sem a Oracle, que uma execução enxerga o que a anterior anotou."""
    try:
        pendente = estado.pending()
        if etapa == "gravar":
            estado.mark()
            log(f"Teste: anotação gravada na issue #{estado.numero}. Rode 'conferir' em outra execução.")
            return EXIT_OK
        if not pendente:
            log("Teste FALHOU: a anotação da execução anterior não foi encontrada.")
            return EXIT_CRITICAL
        estado.clear()
        log(f"Teste OK: a issue #{pendente} persistiu entre as execuções e foi liberada.")
        return EXIT_OK
    except StateError as e:
        log(f"Teste FALHOU: não consegui ler ou gravar a issue ({e}).")
        return EXIT_CRITICAL


# ---------- fluxo ----------

def run(cfg, gw, notify, *, state, sleep=time.sleep, clock=lambda: datetime.now(timezone.utc)):
    if cfg.dry_run:
        notify = _so_log
    elif not cfg.enabled:
        log("Provisionamento desabilitado (PROVISION_ENABLED não é 'true'). Nada foi feito.")
        return EXIT_OK
    try:
        return _run(cfg, gw, notify, state, sleep, clock)
    except StateError as e:
        return _critico(notify, f"não consegui ler ou gravar a anotação do pedido ({e}); nada novo é pedido")
    except NetworkError as e:
        log(f"Rede/timeout ({e}). Nada foi criado nesta execução; a próxima reconcilia.")
        return EXIT_OK
    except ApiError as e:
        return _tratar(notify, classify(e), e)


def _critico(notify, motivo):
    log(f"CRÍTICO: {motivo}")
    notify("critico", f"🛑 Provisionamento Oracle A1 interrompido: {motivo}\n"
                      "Corrija ou pause com PROVISION_ENABLED=false (o agendamento não se desativa sozinho).")
    return EXIT_CRITICAL


def _tratar(notify, categoria, e):
    if categoria == AUTH:
        return _critico(notify, "autenticação falhou (usuário, fingerprint ou chave inválidos)")
    if categoria == PERMISSION:
        return _critico(notify, "permissão insuficiente ou OCID incorreto (404/403)")
    if categoria == LIMIT:
        return _critico(notify, "limite de serviço atingido; nada será criado")
    if categoria == CONFIG:
        return _critico(notify, f"configuração rejeitada pela Oracle ({e.code})")
    if categoria == RATE:
        log("Limite de requisições (429). Parando por hoje; tenta na próxima execução.")
        return EXIT_OK
    log(f"Resposta inconclusiva da Oracle ({e.status} {e.code}). Nada será recriado antes de reconciliar.")
    return EXIT_INCONCLUSIVE


def _run(cfg, gw, notify, state, sleep, clock):
    if gw.home_region() != cfg.region:
        return _critico(notify, "OCI_REGION não é a região principal da conta (Always Free só nela)")

    problemas = gw.preflight()
    if problemas:
        return _critico(notify, "pré-verificação falhou: " + "; ".join(problemas))

    existentes = gw.find_instances(cfg.name)
    if len(existentes) > 1:
        return _varias(notify)
    if existentes:
        if not cfg.dry_run:
            _liberar_com_vm(state, so_se_pendente=True)
        return _existente(cfg, gw, notify, existentes[0])
    pendente = state.pending()  # só importa sem VM: a anotação existe para impedir um novo pedido
    if pendente:
        return _critico(notify, f"um pedido anterior (issue #{pendente}) ainda não tem VM na listagem; nada será "
                                "criado. Para liberar, só feche depois de confirmar no console que não há VM ativa nem em criação, nem boot volume sobrando")

    ads = [cfg.availability_domain] if cfg.availability_domain else gw.availability_domains()
    if not ads:
        return _critico(notify, "nenhum Availability Domain encontrado")

    try:
        ocpus_usadas, memoria_usada = gw.a1_usage()
        armazenado = gw.storage_gb()
    except ApiError as e:
        return _critico(notify, f"não consegui medir todo o consumo gratuito da conta ({e.status} {e.code}); "
                                "criação bloqueada")
    if armazenado + BOOT_VOLUME_GB > STORAGE_TOTAL_GB:
        return _critico(notify, f"{armazenado} GB em volumes + {BOOT_VOLUME_GB} GB passariam de "
                                f"{STORAGE_TOTAL_GB} GB gratuitos")
    tentativas = [(o, m) for o, m in build_attempts(cfg.allow_fallback)
                  if ocpus_usadas + o <= MAX_OCPUS and memoria_usada + m <= MAX_MEMORY_GB]
    if not tentativas:
        return _critico(notify, f"A1 já usa {ocpus_usadas} OCPU/{memoria_usada} GB: não cabe no gratuito")

    if cfg.dry_run:
        log(f"dry-run: tentaria {tentativas} em {len(ads)} AD(s). Nada foi criado. Permissões de criação "
            "(instância, VNIC) só se confirmam numa criação real.")
        return EXIT_OK

    for i, (ocpus, memory) in enumerate(tentativas):
        for ad in ads:
            state.mark()
            try:
                inst = gw.launch(ad, ocpus, memory, retry_token(cfg, ad, ocpus, memory, clock()))
            except NetworkError:
                return _inconclusivo(cfg, gw, notify, state, sleep)
            except ApiError as e:
                categoria = classify(e)
                if categoria == INCONCLUSIVE:
                    return _inconclusivo(cfg, gw, notify, state, sleep)
                state.clear()  # as demais categorias são recusas: a Oracle não criou
                if categoria == CAPACITY:
                    log(f"Sem capacidade para {ocpus} OCPU/{memory} GB. Próxima combinação.")
                    sleep(2)
                    continue
                if categoria == CONFIG and i > 0:
                    log(f"A Oracle recusou {ocpus} OCPU/{memory} GB; indo para a próxima.")
                    break
                return _tratar(notify, categoria, e)
            log(f"Pedido de criação aceito ({ocpus} OCPU/{memory} GB). Aguardando a VM ligar.")
            codigo = _aguardar(cfg, gw, notify, inst, sleep)
            _liberar_se_listada(cfg, gw, state, inst["id"])
            return codigo
    log("Sem capacidade agora. Tenta na próxima execução.")
    return EXIT_OK


def _varias(notify):
    return _critico(notify, "há mais de uma instância da automação; nada será criado")


def _liberar_com_vm(state, so_se_pendente=False):
    """Com a VM criada, falha na anotação não pode impedir a espera nem o aviso."""
    try:
        if not so_se_pendente or state.pending():
            state.clear()
    except StateError as e:
        log(f"A VM existe, mas não liberei a anotação ({e}); a próxima execução tenta de novo.")


def _liberar_se_listada(cfg, gw, state, ocid):
    """O aceite não basta: enquanto a listagem não mostrar a VM, outra execução poderia pedir outra."""
    try:
        listada = any(i["id"] == ocid for i in gw.find_instances(cfg.name))
    except (NetworkError, ApiError):
        listada = False
    if listada:
        _liberar_com_vm(state)
    else:
        log("A VM ainda não foi confirmada na listagem; o pedido continua pendente.")


def _inconclusivo(cfg, gw, notify, state, sleep):
    """O pedido pode ter criado a VM. Nada novo é pedido antes de olhar a Oracle de novo."""
    log("Resposta inconclusiva ao pedido de criação. Reconciliando antes de qualquer nova tentativa.")
    for tentativa in range(RECONCILE_TRIES):
        try:
            achadas = gw.find_instances(cfg.name)
        except (NetworkError, ApiError) as e:
            motivo = f"{e.status} {e.code}" if isinstance(e, ApiError) else e  # sem a mensagem: o log é público
            log(f"Não consegui ler as instâncias na reconciliação ({motivo}).")
            achadas = []
        if len(achadas) > 1:
            return _varias(notify)
        if achadas:
            _liberar_com_vm(state)
            return _aguardar(cfg, gw, notify, achadas[0], sleep)
        if tentativa < RECONCILE_TRIES - 1:
            sleep(RECONCILE_WAIT)
    log("A instância não apareceu. O pedido fica anotado como pendente: nada novo será pedido.")
    return EXIT_INCONCLUSIVE


def _aguardar(cfg, gw, notify, inst, sleep):
    esperado = 0
    while esperado <= POLL_LIMIT_SECONDS:
        try:
            inst = gw.get_instance(inst["id"])
        except (NetworkError, ApiError) as e:
            if isinstance(e, ApiError) and e.status != 404:
                raise
            log("Leitura da instância recém-criada ainda não disponível; tentando de novo.")
        if inst["state"] == "RUNNING":
            return _concluir(cfg, gw, notify, inst)
        if inst["state"] not in LIVE_STATES:
            log(f"Estado inesperado após a criação: {inst['state']}.")
            return EXIT_INCONCLUSIVE
        sleep(POLL_SECONDS)
        esperado += POLL_SECONDS
    log("Ainda criando. A próxima execução confirma o estado e avisa.")
    return EXIT_OK


def _problemas(inst):
    achados = []
    if inst["shape"] != SHAPE:
        achados.append("shape diferente de A1.Flex")
    if inst["ocpus"] > MAX_OCPUS or inst["memory"] > MAX_MEMORY_GB:
        achados.append("acima do limite gratuito (2 OCPU/12 GB)")
    return achados


def _ip_publico(gw, ocid):
    try:
        return gw.public_ip(ocid)
    except (NetworkError, ApiError):
        log("Não consegui ler o IP público; o aviso sai sem ele.")
        return None


def _concluir(cfg, gw, notify, inst):
    achados = _problemas(inst)
    if achados:
        return _critico(notify, "instância fora da configuração gratuita: " + "; ".join(achados))
    ip = _ip_publico(gw, inst["id"]) if cfg.notify_ip else None
    if notify("sucesso", success_text(cfg, inst, ip)) is False:
        log("Aviso não enviado; a tag 'notificado' fica sem gravar para avisar na próxima execução.")
        return EXIT_OK
    try:
        gw.mark_notified(inst["id"])
    except (NetworkError, ApiError):
        log("Não consegui gravar a tag 'notificado'; o aviso pode se repetir na próxima execução.")
    log("Instância pronta. Novas criações bloqueadas pela existência dela.")
    return EXIT_OK


def _existente(cfg, gw, notify, inst):
    log(f"Instância da automação já existe (estado {inst['state']}). Nenhuma criação.")
    achados = _problemas(inst)
    if achados:
        return _critico(notify, "instância existente fora da configuração gratuita: " + "; ".join(achados))
    if cfg.dry_run:
        log("dry-run: nada é avisado nem gravado na instância.")
        return EXIT_OK
    if inst["state"] == "RUNNING" and inst["tags"].get("notificado") != "sim":
        return _concluir(cfg, gw, notify, inst)
    return EXIT_OK


# ---------- acesso real à Oracle (testado com clientes simulados; o dry-run testa a conta) ----------

class OciGateway:
    def __init__(self, cfg, clients=None):
        import oci
        import urllib3
        self.oci, self.urllib3, self.cfg = oci, urllib3, cfg
        if clients is None:
            conf = {"user": cfg.user, "tenancy": cfg.tenancy, "fingerprint": cfg.fingerprint,
                    "key_content": cfg.private_key, "region": cfg.region}
            oci.config.validate_config(conf)
            opcoes = {"retry_strategy": oci.retry.NoneRetryStrategy(), "timeout": (10, 60)}
            clients = type("Clientes", (), {
                "compute": oci.core.ComputeClient(conf, **opcoes),
                "network": oci.core.VirtualNetworkClient(conf, **opcoes),
                "storage": oci.core.BlockstorageClient(conf, **opcoes),
                "identity": oci.identity.IdentityClient(conf, **opcoes)})
        self.compute, self.network = clients.compute, clients.network
        self.storage, self.identity = clients.storage, clients.identity
        self._imagem = None

    def _call(self, fn, *a, **k):
        try:
            return fn(*a, **k)
        except self.oci.exceptions.ServiceError as e:
            raise ApiError(e.status, e.code, e.message) from None
        except (self.oci.exceptions.RequestException, self.oci.exceptions.ConnectTimeout,
                self.urllib3.exceptions.HTTPError, ConnectionError, TimeoutError, socket.gaierror) as e:
            raise NetworkError(type(e).__name__) from None
        except self.oci.exceptions.ClientError as e:
            raise ApiError(400, "ClientError", str(e)) from None

    def _all(self, fn, *a, **k):
        return self._call(self.oci.pagination.list_call_get_all_results, fn, *a, **k).data

    def _escrita(self):
        if self.cfg.dry_run:
            raise RuntimeError("dry-run é somente leitura")

    def home_region(self):
        subs = self._all(self.identity.list_region_subscriptions, self.cfg.tenancy)
        return next((s.region_name for s in subs if s.is_home_region), "")

    def availability_domains(self):
        return [a.name for a in self._all(self.identity.list_availability_domains, self.cfg.compartment)]

    def _compartments(self):
        filhos = self._all(self.identity.list_compartments, self.cfg.tenancy,
                           compartment_id_in_subtree=True, access_level="ANY")
        # ANY: lista até o que não posso ler, para a leitura falhar em vez de o consumo sumir da soma
        return [self.cfg.tenancy] + [c.id for c in filhos if c.lifecycle_state != "DELETED"]

    def _inst(self, i):
        sc = i.shape_config
        return {"id": i.id, "name": i.display_name, "state": i.lifecycle_state, "ad": i.availability_domain,
                "shape": i.shape, "ocpus": int(sc.ocpus) if sc else 0,
                "memory": int(sc.memory_in_gbs) if sc else 0, "tags": dict(i.freeform_tags or {})}

    def find_instances(self, nome):
        """Instâncias da automação: pelo nome ou pela tag de dono (sobrevive a renomear à mão)."""
        lista = self._all(self.compute.list_instances, self.cfg.compartment)
        return [self._inst(i) for i in lista if i.lifecycle_state not in DEAD_STATES
                and (i.display_name == nome or (i.freeform_tags or {}).get(TAG_KEY) == TAG_VALUE)]

    def a1_usage(self):
        """OCPU e RAM de TODAS as instâncias A1 da conta, ligadas ou paradas. Não é o 'limite de serviço'."""
        ocpus = memoria = 0
        for comp in self._compartments():
            for i in self._all(self.compute.list_instances, comp):
                if i.shape.startswith("VM.Standard.A1") and i.lifecycle_state != "TERMINATED":
                    sc = i.shape_config
                    ocpus += int(sc.ocpus) if sc else MAX_OCPUS
                    memoria += int(sc.memory_in_gbs) if sc else MAX_MEMORY_GB
        return ocpus, memoria

    def storage_gb(self):
        """Boot volumes (inclusive soltos) + volumes de bloco de todos os compartimentos e ADs."""
        total, ads = 0, self.availability_domains()
        for comp in self._compartments():
            volumes = [v for ad in ads for v in self._all(
                self.storage.list_boot_volumes, availability_domain=ad, compartment_id=comp)]
            volumes += self._all(self.storage.list_volumes, compartment_id=comp)
            vivos = [v for v in volumes if v.lifecycle_state != "TERMINATED"]
            if any(v.size_in_gbs is None for v in vivos):
                raise ApiError(400, "ConsumoDesconhecido", "volume sem tamanho informado")
            total += sum(v.size_in_gbs for v in vivos)
        return total

    def image_id(self):
        """Lida na pré-verificação e guardada: o pedido de criação não pode falhar numa leitura."""
        self._imagem = self._imagem or self._buscar_imagem()
        return self._imagem

    def _buscar_imagem(self):
        imgs = self._call(self.compute.list_images, self.cfg.compartment, operating_system="Canonical Ubuntu",
                          operating_system_version="24.04", shape=SHAPE, sort_by="TIMECREATED",
                          sort_order="DESC").data
        imgs = [i for i in imgs if "aarch64" in i.display_name.lower()]
        if not imgs:
            raise ApiError(400, "ClientError", "imagem Ubuntu 24.04 aarch64 não encontrada")
        return imgs[0].id

    def preflight(self):
        """Só leitura: compartimento, sub-rede, imagem, shape e ADs. Não prova permissão de criar."""
        problemas = []

        def conferir(rotulo, fn):
            try:
                texto = fn()
            except ApiError as e:
                problemas.append(f"{rotulo}: {e.status} {e.code}")
                return
            if texto:
                problemas.append(f"{rotulo}: {texto}")
            else:
                log(f"ok: {rotulo}")

        def sub_rede():
            s = self._call(self.network.get_subnet, self.cfg.subnet).data
            if s.lifecycle_state != "AVAILABLE":
                return f"estado {s.lifecycle_state}"
            if s.prohibit_public_ip_on_vnic:
                return "sub-rede privada (a VM precisa de IP público)"

        def imagem_e_shape():
            formas = self._all(self.compute.list_shapes, self.cfg.compartment, image_id=self.image_id())
            if SHAPE not in [f.shape for f in formas]:
                return "imagem não é compatível com o shape A1.Flex"

        def dominios():
            if not self.availability_domains():
                return "nenhum Availability Domain"

        conferir("compartimento", lambda: self._call(self.identity.get_compartment, self.cfg.compartment) and None)
        conferir("sub-rede", sub_rede)
        conferir("imagem Ubuntu 24.04 aarch64 e shape", imagem_e_shape)
        conferir("availability domains", dominios)
        return problemas

    def launch(self, ad, ocpus, memory, token):
        self._escrita()
        m = self.oci.core.models
        detalhes = m.LaunchInstanceDetails(
            availability_domain=ad, compartment_id=self.cfg.compartment, display_name=self.cfg.name,
            shape=SHAPE, shape_config=m.LaunchInstanceShapeConfigDetails(ocpus=ocpus, memory_in_gbs=memory),
            source_details=m.InstanceSourceViaImageDetails(image_id=self.image_id(),
                                                           boot_volume_size_in_gbs=BOOT_VOLUME_GB),
            create_vnic_details=m.CreateVnicDetails(subnet_id=self.cfg.subnet, assign_public_ip=True),
            metadata={"ssh_authorized_keys": self.cfg.ssh_key},
            freeform_tags={TAG_KEY: TAG_VALUE})
        return self._inst(self._call(self.compute.launch_instance, detalhes, opc_retry_token=token).data)

    def get_instance(self, ocid):
        return self._inst(self._call(self.compute.get_instance, ocid).data)

    def public_ip(self, ocid):
        atts = self._all(self.compute.list_vnic_attachments, self.cfg.compartment, instance_id=ocid)
        if not atts:
            return None
        return self._call(self.network.get_vnic, atts[0].vnic_id).data.public_ip

    def mark_notified(self, ocid):
        self._escrita()
        tags = {**self.get_instance(ocid)["tags"], "notificado": "sim"}
        self._call(self.compute.update_instance, ocid,
                   self.oci.core.models.UpdateInstanceDetails(freeform_tags=tags))


def main():
    env = os.environ
    etapa = env.get("TESTAR_TRAVA", "").strip()
    if etapa in ("gravar", "conferir"):
        estado = IssueState(env.get("GITHUB_REPOSITORY", ""), env.get("GITHUB_TOKEN", ""), title=TEST_TITLE)
        return testar_trava(estado, etapa)
    modo = mode_from_env(env)
    if modo == OFF:
        log("Provisionamento desabilitado (PROVISION_ENABLED não é 'true') e sem dry-run. Nada foi feito.")
        return EXIT_OK
    notify = make_notifier(env.get("DISCORD_WEBHOOK", ""), env.get("GITHUB_EVENT_NAME", ""), modo == DRY)
    try:
        cfg = Config.from_env(env)
    except ConfigError as e:
        return _critico(notify, f"configuração incompleta ({e})")
    state = IssueState(env.get("GITHUB_REPOSITORY", ""), env.get("GITHUB_TOKEN", ""))
    try:
        gw = OciGateway(cfg)
    except Exception as e:
        return _critico(notify, f"não foi possível iniciar o cliente Oracle ({type(e).__name__})")
    return run(cfg, gw, notify, state=state)


if __name__ == "__main__":
    sys.exit(main())
