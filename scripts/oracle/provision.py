#!/usr/bin/env python3
"""Tenta criar UMA instância Oracle Ampere A1 (Always Free) por execução.

Roda no GitHub Actions (agendado). Sem laço infinito: um ciclo e sai.
Códigos de saída: 0 = nada a fazer / sem vaga / tentar depois; 1 = erro crítico
(autenticação, permissão, configuração, limite gratuito); 2 = resposta inconclusiva.
"""
import hashlib
import json
import os
import re
import sys
import time
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

SHAPE = "VM.Standard.A1.Flex"  # fixo de propósito: outro shape poderia gerar cobrança
MAX_OCPUS, MAX_MEMORY_GB = 2, 12  # teto Always Free do A1 (conferir no console: Limits, Quotas and Usage)
BOOT_VOLUME_GB = 50  # mínimo da Oracle é 47; o total gratuito é 200
BOOT_TOTAL_GB = 200
ATTEMPTS = [(2, 12), (1, 12), (1, 8), (1, 6)]  # só a primeira vale sem ALLOW_FALLBACK
LIVE_STATES = {"PROVISIONING", "STARTING", "RUNNING", "STOPPING", "STOPPED"}
POLL_SECONDS, POLL_LIMIT_SECONDS = 15, 300
EXIT_OK, EXIT_CRITICAL, EXIT_INCONCLUSIVE = 0, 1, 2

CAPACITY, LIMIT, AUTH, PERMISSION, CONFIG, RATE, INCONCLUSIVE = (
    "capacity", "limit", "auth", "permission", "config", "rate", "inconclusive")


class ApiError(Exception):
    def __init__(self, status, code, message=""):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message = status, code, message


class NetworkError(Exception):
    """Rede ou timeout: o resultado da chamada é desconhecido."""


class ConfigError(Exception):
    pass


def redact(text):
    """O repositório é público: OCIDs não vão para o log."""
    return re.sub(r"ocid1\.[A-Za-z0-9._-]+", "ocid1.***", str(text))


def log(msg):
    print(redact(msg), flush=True)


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
        flag = lambda k: env.get(k, "").strip().lower() == "true"
        return cls(**{campo: env[k] for k, campo in obrigatorias.items()}, name=nome,
                   availability_domain=env.get("OCI_AVAILABILITY_DOMAIN", "").strip(),
                   allow_fallback=flag("ALLOW_FALLBACK"), notify_ip=flag("NOTIFY_PUBLIC_IP"),
                   dry_run=flag("DRY_RUN"))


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
        return CAPACITY
    if err.status == 400:
        return CONFIG
    return INCONCLUSIVE


# ---------- avisos no Discord ----------

def post_discord(url, text):
    if not url.startswith("https://discord.com/api/webhooks/"):  # segredo-ok: só o prefixo
        log("Webhook do Discord recusado: endereço fora de discord.com/api/webhooks.")
        return False
    req = urllib.request.Request(
        url, data=json.dumps({"content": text[:1900]}).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "provision-a1"})
    try:
        urllib.request.urlopen(req, timeout=10).close()
        return True
    except Exception as e:  # o aviso nunca derruba a execução
        log(f"Falha ao avisar no Discord ({type(e).__name__}).")
        return False


def make_notifier(url):
    def notify(kind, text):
        if not url:
            log("DISCORD_WEBHOOK não definido; o aviso de sucesso repete até ele existir.")
            return False
        return post_discord(url, text)
    return notify


def success_text(cfg, inst, ip):
    linhas = [
        f"✅ Instância **{cfg.name}** criada e em execução.",
        f"Região: {cfg.region} | AD: {inst['ad']}",
        f"Shape: {inst['shape']} | Arquitetura: ARM64 (aarch64)",
        f"OCPUs: {inst['ocpus']} | RAM: {inst['memory']} GB | SO: Ubuntu 24.04",
        f"Estado: {inst['state']}",
    ]
    if cfg.notify_ip and ip:
        linhas.append(f"IP público: {ip}")
    linhas.append(f"Horário: {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC")
    linhas.append(f"Console: https://cloud.oracle.com/compute/instances/{inst['id']}?region={cfg.region}")
    linhas.append("Novas tentativas de criação estão bloqueadas. Desative o agendamento (veja o manual).")
    return "\n".join(linhas)


# ---------- fluxo ----------

def run(cfg, gw, notify, sleep=time.sleep):
    try:
        return _run(cfg, gw, notify, sleep)
    except NetworkError as e:
        log(f"Rede/timeout ({e}). Nada foi criado nesta execução; a próxima reconcilia.")
        return EXIT_OK
    except ApiError as e:
        return _tratar(cfg, notify, classify(e), e)


def _critico(notify, motivo):
    log(f"CRÍTICO: {motivo}")
    notify("critico", f"🛑 Provisionamento Oracle A1 interrompido: {motivo}\nCorrija e reative o workflow.")
    return EXIT_CRITICAL


def _tratar(cfg, notify, categoria, e):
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


def _run(cfg, gw, notify, sleep):
    if gw.home_region() != cfg.region:
        return _critico(notify, "OCI_REGION não é a região principal da conta (Always Free só nela)")

    existentes = gw.find_instances(cfg.name)
    if existentes:
        return _existente(cfg, gw, notify, existentes[0])

    ads = [cfg.availability_domain] if cfg.availability_domain else gw.availability_domains()
    if _boot_estouraria(gw):
        return _critico(notify, f"boot volumes + {BOOT_VOLUME_GB} GB passariam de {BOOT_TOTAL_GB} GB gratuitos")

    tentativas = [a for a in build_attempts(cfg.allow_fallback) if _cabe(gw, ads, *a)]
    if not tentativas:
        return _critico(notify, "limite gratuito de OCPU/RAM do A1 sem espaço para a configuração")

    if cfg.dry_run:
        log(f"dry-run: tentaria {tentativas} em {len(ads)} AD(s). Nada foi criado.")
        return EXIT_OK

    seed = os.environ.get("GITHUB_RUN_ID", "") + os.environ.get("GITHUB_RUN_ATTEMPT", "") or uuid.uuid4().hex
    for i, (ocpus, memory) in enumerate(tentativas):
        for ad in (a for a in ads if _cabe(gw, [a], ocpus, memory)):
            token = hashlib.sha256(f"{seed}-{i}-{ad}".encode()).hexdigest()[:40]
            try:
                inst = gw.launch(ad, ocpus, memory, token)
            except NetworkError:
                log("Timeout no pedido de criação: o estado é desconhecido. A próxima execução reconcilia.")
                return EXIT_OK
            except ApiError as e:
                categoria = classify(e)
                if categoria == CAPACITY:
                    log(f"Sem capacidade para {ocpus} OCPU/{memory} GB. Próxima combinação.")
                    sleep(2)
                    continue
                if categoria == CONFIG and i > 0:
                    log(f"A Oracle recusou {ocpus} OCPU/{memory} GB; indo para a próxima.")
                    break
                return _tratar(cfg, notify, categoria, e)
            log(f"Pedido de criação aceito ({ocpus} OCPU/{memory} GB). Aguardando ficar operacional.")
            return _aguardar(cfg, gw, notify, inst, sleep)
    log("Sem capacidade agora. Tenta na próxima execução.")
    return EXIT_OK


def _cabe(gw, ads, ocpus, memory):
    return any(gw.free_ocpus(ad) >= ocpus and gw.free_memory_gb(ad) >= memory for ad in ads)


def _boot_estouraria(gw):
    # os 200 GB gratuitos valem para a conta toda: soma todos os ADs, não só os usados na tentativa
    return sum(gw.boot_volume_gb(ad) for ad in gw.availability_domains()) + BOOT_VOLUME_GB > BOOT_TOTAL_GB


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


def _concluir(cfg, gw, notify, inst):
    achados = _problemas(inst)
    if achados:
        return _critico(notify, "instância fora da configuração gratuita: " + "; ".join(achados))
    ip = gw.public_ip(inst["id"]) if cfg.notify_ip else None
    if notify("sucesso", success_text(cfg, inst, ip)) is False:
        log("Aviso não enviado; a tag 'notificado' fica sem gravar para avisar na próxima execução.")
        return EXIT_OK
    try:
        gw.mark_notified(inst["id"])
    except (NetworkError, ApiError):
        log("Não consegui gravar a tag 'notificado'; o aviso pode se repetir na próxima execução.")
    log("Instância operacional. Novas criações bloqueadas pela existência dela.")
    return EXIT_OK


def _existente(cfg, gw, notify, inst):
    log(f"Instância '{cfg.name}' já existe (estado {inst['state']}). Nenhuma criação.")
    if inst["state"] == "RUNNING" and inst["tags"].get("notificado") != "sim":
        return _concluir(cfg, gw, notify, inst)
    achados = _problemas(inst)
    if achados:
        return _critico(notify, "instância existente fora da configuração gratuita: " + "; ".join(achados))
    return EXIT_OK


# ---------- acesso real à Oracle (não coberto pelos testes; use o dry-run) ----------

class OciGateway:
    def __init__(self, cfg):
        import oci
        import requests
        self.oci, self.requests, self.cfg = oci, requests, cfg
        conf = {"user": cfg.user, "tenancy": cfg.tenancy, "fingerprint": cfg.fingerprint,
                "key_content": cfg.private_key, "region": cfg.region}
        oci.config.validate_config(conf)
        opcoes = {"retry_strategy": oci.retry.NoneRetryStrategy(), "timeout": (10, 60)}
        self.compute = oci.core.ComputeClient(conf, **opcoes)
        self.network = oci.core.VirtualNetworkClient(conf, **opcoes)
        self.storage = oci.core.BlockstorageClient(conf, **opcoes)
        self.identity = oci.identity.IdentityClient(conf, **opcoes)
        self.limits = oci.limits.LimitsClient(conf, **opcoes)

    def _call(self, fn, *a, **k):
        try:
            return fn(*a, **k)
        except self.oci.exceptions.ServiceError as e:
            raise ApiError(e.status, e.code, e.message) from None
        except (self.oci.exceptions.RequestException, self.oci.exceptions.ConnectTimeout,
                self.requests.exceptions.RequestException) as e:
            raise NetworkError(type(e).__name__) from None
        except self.oci.exceptions.ClientError as e:
            raise ApiError(400, "ClientError", str(e)) from None

    def _all(self, fn, *a, **k):
        return self._call(self.oci.pagination.list_call_get_all_results, fn, *a, **k).data

    def home_region(self):
        subs = self._all(self.identity.list_region_subscriptions, self.cfg.tenancy)
        return next((s.region_name for s in subs if s.is_home_region), "")

    def availability_domains(self):
        return [a.name for a in self._all(self.identity.list_availability_domains, self.cfg.compartment)]

    def _inst(self, i):
        sc = i.shape_config
        return {"id": i.id, "name": i.display_name, "state": i.lifecycle_state, "ad": i.availability_domain,
                "shape": i.shape, "ocpus": int(sc.ocpus) if sc else 0,
                "memory": int(sc.memory_in_gbs) if sc else 0, "tags": dict(i.freeform_tags or {})}

    def find_instances(self, nome):
        lista = self._all(self.compute.list_instances, self.cfg.compartment, display_name=nome)
        return [self._inst(i) for i in lista if i.lifecycle_state in LIVE_STATES]

    def _free(self, ad, limite):
        r = self._call(self.limits.get_resource_availability, "compute", limite, self.cfg.tenancy,
                       availability_domain=ad)
        return r.data.available or 0

    def free_ocpus(self, ad):
        return self._free(ad, "standard-a1-core-count")

    def free_memory_gb(self, ad):
        return self._free(ad, "standard-a1-memory-count")

    def boot_volume_gb(self, ad):
        vols = self._all(self.storage.list_boot_volumes, ad, self.cfg.compartment)
        return sum(v.size_in_gbs or 0 for v in vols if v.lifecycle_state not in ("TERMINATING", "TERMINATED"))

    def image_id(self):
        imgs = self._call(self.compute.list_images, self.cfg.compartment, operating_system="Canonical Ubuntu",
                          operating_system_version="24.04", shape=SHAPE, sort_by="TIMECREATED",
                          sort_order="DESC").data
        imgs = [i for i in imgs if "aarch64" in i.display_name.lower()]
        if not imgs:
            raise ApiError(400, "ClientError", "imagem Ubuntu 24.04 aarch64 não encontrada")
        return imgs[0].id

    def launch(self, ad, ocpus, memory, token):
        m = self.oci.core.models
        detalhes = m.LaunchInstanceDetails(
            availability_domain=ad, compartment_id=self.cfg.compartment, display_name=self.cfg.name,
            shape=SHAPE, shape_config=m.LaunchInstanceShapeConfigDetails(ocpus=ocpus, memory_in_gbs=memory),
            source_details=m.InstanceSourceViaImageDetails(image_id=self.image_id(),
                                                           boot_volume_size_in_gbs=BOOT_VOLUME_GB),
            create_vnic_details=m.CreateVnicDetails(subnet_id=self.cfg.subnet, assign_public_ip=True),
            metadata={"ssh_authorized_keys": self.cfg.ssh_key},
            freeform_tags={"gerenciado-por": "provision-a1"})
        return self._inst(self._call(self.compute.launch_instance, detalhes, opc_retry_token=token).data)

    def get_instance(self, ocid):
        return self._inst(self._call(self.compute.get_instance, ocid).data)

    def public_ip(self, ocid):
        atts = self._all(self.compute.list_vnic_attachments, self.cfg.compartment, instance_id=ocid)
        if not atts:
            return None
        return self._call(self.network.get_vnic, atts[0].vnic_id).data.public_ip

    def mark_notified(self, ocid):
        tags = {**self.get_instance(ocid)["tags"], "notificado": "sim"}
        self._call(self.compute.update_instance, ocid,
                   self.oci.core.models.UpdateInstanceDetails(freeform_tags=tags))


def main():
    try:
        cfg = Config.from_env(os.environ)
    except ConfigError as e:
        notify = make_notifier(os.environ.get("DISCORD_WEBHOOK", ""))
        return _critico(notify, f"configuração incompleta ({e})")
    notify = make_notifier(os.environ.get("DISCORD_WEBHOOK", ""))
    try:
        gw = OciGateway(cfg)
    except Exception as e:
        return _critico(notify, f"não foi possível iniciar o cliente Oracle ({type(e).__name__})")
    return run(cfg, gw, notify)


if __name__ == "__main__":
    sys.exit(main())
