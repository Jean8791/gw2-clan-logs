"""Testes do provisionador Oracle A1. Rodam sem rede e sem a biblioteca `oci`.

    python3 -m unittest discover -s tests/oracle -v
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "oracle"))
import provision as p  # noqa: E402

OCID_FALSO = "ocid1.instance.oc1.sa-saopaulo-1.exemplo"


def erro(status, code, msg=""):
    return p.ApiError(status, code, msg)


class GatewayFalso:
    """Imita a Oracle em memória. `erros` mapeia método -> exceção; `launch_erros` é uma fila."""

    def __init__(self, **ajustes):
        self.home = "sa-saopaulo-1"
        self.ads = ["AD-1"]
        self.ocpus_livres = 2
        self.memoria_livre = 12
        self.boot_usado = 47
        self.instancias = []
        self.erros = {}
        self.launch_erros = []
        self.launches = []
        self.marcadas = []
        self.leituras_ate_rodar = 1
        self.__dict__.update(ajustes)

    def _falha(self, metodo):
        if metodo in self.erros:
            raise self.erros[metodo]

    def home_region(self):
        self._falha("home_region")
        return self.home

    def availability_domains(self):
        self._falha("availability_domains")
        return self.ads

    def find_instances(self, nome):
        self._falha("find_instances")
        return [dict(i) for i in self.instancias if i["name"] == nome]

    def free_ocpus(self, ad):
        self._falha("free_ocpus")
        return self.ocpus_livres

    def free_memory_gb(self, ad):
        return self.memoria_livre

    def boot_volume_gb(self, ad):
        return self.boot_usado

    def image_id(self):
        return "ocid1.image.exemplo"

    def launch(self, ad, ocpus, memory, token):
        self.launches.append((ad, ocpus, memory, token))
        if self.launch_erros:
            raise self.launch_erros.pop(0)
        inst = {"id": OCID_FALSO, "name": "gw2-a1", "state": "PROVISIONING", "ad": ad,
                "shape": p.SHAPE, "ocpus": ocpus, "memory": memory, "tags": {}}
        self.instancias.append(inst)
        return dict(inst)

    def get_instance(self, ocid):
        self._falha("get_instance")
        inst = self.instancias[0]
        self.leituras_ate_rodar -= 1
        if self.leituras_ate_rodar <= 0:
            inst["state"] = "RUNNING"
        return dict(inst)

    def public_ip(self, ocid):
        return "203.0.113.10"

    def mark_notified(self, ocid):
        self.marcadas.append(ocid)
        self.instancias[0]["tags"]["notificado"] = "sim"


def cfg(**o):
    base = dict(region="sa-saopaulo-1", compartment="c", subnet="s", ssh_key="ssh-ed25519 AAAA")
    base.update(o)
    return p.Config(**base)


class Base(unittest.TestCase):
    def executar(self, gw=None, **o):
        self.gw = gw or GatewayFalso()
        self.avisos = []
        self.codigo = p.run(cfg(**o), self.gw, lambda k, t: self.avisos.append((k, t)), sleep=lambda s: None)
        return self.codigo

    def tipos(self):
        return [k for k, _ in self.avisos]


class Capacidade(Base):
    def test_sem_capacidade_nao_e_falha_nem_avisa(self):
        gw = GatewayFalso(launch_erros=[erro(500, "InternalError", "Out of host capacity.")])
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(self.avisos, [])
        self.assertEqual(len(gw.launches), 1)

    def test_tenta_todos_os_ads_um_por_vez(self):
        gw = GatewayFalso(ads=["AD-1", "AD-2"], launch_erros=[erro(500, "InternalError", "Out of host capacity")] * 2)
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual([l[0] for l in gw.launches], ["AD-1", "AD-2"])


class Sucesso(Base):
    def test_criacao_avisa_uma_vez_e_marca_notificada(self):
        self.assertEqual(self.executar(), p.EXIT_OK)
        self.assertEqual(self.tipos(), ["sucesso"])
        self.assertEqual(self.gw.marcadas, [OCID_FALSO])
        texto = self.avisos[0][1]
        for esperado in ("gw2-a1", "sa-saopaulo-1", "AD-1", p.SHAPE, "ARM64", "RUNNING", "Ubuntu 24.04"):
            self.assertIn(esperado, texto)

    def test_ip_publico_so_com_autorizacao(self):
        self.executar()
        self.assertNotIn("203.0.113.10", self.avisos[0][1])
        self.executar(notify_ip=True)
        self.assertIn("203.0.113.10", self.avisos[0][1])

    def test_pedido_aceito_mas_ainda_nao_operacional_nao_avisa_sucesso(self):
        gw = GatewayFalso(leituras_ate_rodar=10_000)
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(self.avisos, [])
        self.assertEqual(gw.instancias[0]["state"], "PROVISIONING")


class Duplicidade(Base):
    def instancia(self, estado, **o):
        i = {"id": OCID_FALSO, "name": "gw2-a1", "state": estado, "ad": "AD-1", "shape": p.SHAPE,
             "ocpus": 2, "memory": 12, "tags": {"notificado": "sim"}}
        i.update(o)
        return i

    def test_instancia_existente_nao_cria_outra(self):
        gw = GatewayFalso(instancias=[self.instancia("RUNNING")])
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(gw.launches, [])
        self.assertEqual(self.avisos, [])

    def test_instancia_em_criacao_impede_nova_solicitacao(self):
        gw = GatewayFalso(instancias=[self.instancia("PROVISIONING")])
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(gw.launches, [])

    def test_existente_rodando_sem_aviso_anterior_avisa_uma_vez(self):
        gw = GatewayFalso(instancias=[self.instancia("RUNNING", tags={})])
        self.executar(gw)
        self.assertEqual(self.tipos(), ["sucesso"])
        self.executar(gw)
        self.assertEqual(self.tipos(), [])

    def test_existente_fora_da_configuracao_e_critico(self):
        gw = GatewayFalso(instancias=[self.instancia("RUNNING", ocpus=4)])
        self.assertEqual(self.executar(gw), p.EXIT_CRITICAL)
        self.assertEqual(self.tipos(), ["critico"])

    def test_execucoes_em_sequencia_criam_uma_so(self):
        gw = GatewayFalso()
        self.executar(gw)
        self.executar(gw)
        self.assertEqual(len(gw.launches), 1)

    def test_timeout_no_pedido_reconcilia_antes_de_nova_tentativa(self):
        gw = GatewayFalso(launch_erros=[p.NetworkError("timeout")])
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(len(gw.launches), 1)
        # a Oracle chegou a criar: a próxima execução enxerga e não pede outra
        gw.instancias.append(self.instancia("PROVISIONING", tags={}))
        self.executar(gw)
        self.assertEqual(len(gw.launches), 1)


class ErrosCriticos(Base):
    def conferir_critico(self, gw):
        self.assertEqual(self.executar(gw), p.EXIT_CRITICAL)
        self.assertEqual(self.tipos(), ["critico"])
        self.assertEqual(gw.launches, [])

    def test_credencial_invalida(self):
        self.conferir_critico(GatewayFalso(erros={"home_region": erro(401, "NotAuthenticated")}))

    def test_permissao_insuficiente(self):
        self.conferir_critico(GatewayFalso(erros={"find_instances": erro(404, "NotAuthorizedOrNotFound")}))

    def test_limite_de_servico_no_launch(self):
        gw = GatewayFalso(launch_erros=[erro(400, "LimitExceeded", "limit")])
        self.assertEqual(self.executar(gw), p.EXIT_CRITICAL)
        self.assertEqual(self.tipos(), ["critico"])

    def test_limite_gratuito_sem_ocpus_livres(self):
        self.conferir_critico(GatewayFalso(ocpus_livres=1))

    def test_boot_volume_estouraria_200gb(self):
        self.conferir_critico(GatewayFalso(boot_usado=180))

    def test_regiao_diferente_da_regiao_principal(self):
        self.conferir_critico(GatewayFalso(home="us-ashburn-1"))

    def test_configuracao_incorreta_400(self):
        gw = GatewayFalso(launch_erros=[erro(400, "InvalidParameter", "subnet")])
        self.assertEqual(self.executar(gw), p.EXIT_CRITICAL)


class ErrosTransitorios(Base):
    def test_limite_de_requisicoes_para_sem_falhar(self):
        gw = GatewayFalso(ads=["AD-1", "AD-2"], launch_erros=[erro(429, "TooManyRequests")])
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(len(gw.launches), 1)
        self.assertEqual(self.avisos, [])

    def test_rede_na_leitura_tenta_na_proxima_execucao(self):
        gw = GatewayFalso(erros={"find_instances": p.NetworkError("sem rede")})
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(gw.launches, [])

    def test_resposta_inesperada_e_inconclusiva_e_nao_recria(self):
        gw = GatewayFalso(launch_erros=[erro(502, "BadGateway", "?")])
        self.assertEqual(self.executar(gw), p.EXIT_INCONCLUSIVE)
        self.assertEqual(len(gw.launches), 1)
        self.assertEqual(self.avisos, [])


class Robustez(Base):
    def test_404_logo_apos_criar_nao_e_critico(self):
        gw = GatewayFalso(erros={"get_instance": erro(404, "NotAuthorizedOrNotFound")})
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(self.avisos, [])

    def test_falha_ao_gravar_tag_ainda_avisa_sucesso(self):
        gw = GatewayFalso()
        gw.mark_notified = mock.Mock(side_effect=p.NetworkError("x"))
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(self.tipos(), ["sucesso"])


class AvisoETag(Base):
    def test_aviso_que_falha_nao_grava_tag_e_repete_depois(self):
        gw = GatewayFalso()
        p.run(cfg(), gw, lambda k, t: False, sleep=lambda s: None)
        self.assertEqual(gw.marcadas, [])
        self.executar(gw)
        self.assertEqual(self.tipos(), ["sucesso"])
        self.assertEqual(gw.marcadas, [OCID_FALSO])

    def test_ad_sem_limite_livre_e_pulado(self):
        gw = GatewayFalso(ads=["AD-1", "AD-2"])
        gw.free_ocpus = lambda ad: 2 if ad == "AD-2" else 0
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual([l[0] for l in gw.launches], ["AD-2"])


class SomaDeBoot(Base):
    def test_boot_somado_em_todos_os_ads(self):
        gw = GatewayFalso(ads=["AD-1", "AD-2", "AD-3"], boot_usado=60)  # 3 x 60 + 50 > 200
        self.assertEqual(self.executar(gw), p.EXIT_CRITICAL)

    def test_sem_webhook_nao_grava_tag(self):
        gw = GatewayFalso()
        p.run(cfg(), gw, p.make_notifier(""), sleep=lambda s: None)
        self.assertEqual(gw.marcadas, [])


class Classificacao(unittest.TestCase):
    def test_pares_status_codigo(self):
        casos = [(401, "NotAuthenticated", "", p.AUTH), (403, "NotAuthorized", "", p.PERMISSION),
                 (404, "NotAuthorizedOrNotFound", "", p.PERMISSION), (429, "TooManyRequests", "", p.RATE),
                 (400, "LimitExceeded", "", p.LIMIT), (500, "InternalError", "Out of host capacity.", p.CAPACITY),
                 (500, "InternalError", "outra coisa", p.INCONCLUSIVE), (400, "InvalidParameter", "", p.CONFIG),
                 (409, "Conflict", "", p.INCONCLUSIVE), (502, "BadGateway", "", p.INCONCLUSIVE)]
        for status, code, msg, esperado in casos:
            self.assertEqual(p.classify(erro(status, code, msg)), esperado, (status, code))


class SemGastar(Base):
    def test_so_a_configuracao_prioritaria_por_padrao(self):
        self.assertEqual(p.build_attempts(allow_fallback=False), [(2, 12)])

    def test_alternativas_so_com_autorizacao(self):
        self.assertEqual(p.build_attempts(allow_fallback=True), [(2, 12), (1, 12), (1, 8), (1, 6)])

    def test_nenhuma_tentativa_passa_do_gratuito(self):
        for ocpus, mem in p.build_attempts(allow_fallback=True):
            self.assertLessEqual(ocpus, 2)
            self.assertLessEqual(mem, 12)
        self.assertEqual(p.SHAPE, "VM.Standard.A1.Flex")

    def test_alternativa_so_quando_a_principal_nao_cabe_no_limite(self):
        gw = GatewayFalso(ocpus_livres=1, memoria_livre=8)
        self.assertEqual(self.executar(gw, allow_fallback=True), p.EXIT_OK)
        self.assertEqual([(l[1], l[2]) for l in gw.launches], [(1, 8)])

    def test_alternativa_invalida_na_oracle_passa_para_a_proxima(self):
        gw = GatewayFalso(launch_erros=[erro(500, "InternalError", "Out of host capacity"),
                                        erro(400, "InvalidParameter", "ratio")])
        self.executar(gw, allow_fallback=True)
        self.assertEqual([(l[1], l[2]) for l in gw.launches][:3], [(2, 12), (1, 12), (1, 8)])


class DryRun(Base):
    def test_dry_run_le_tudo_e_nao_cria(self):
        self.assertEqual(self.executar(dry_run=True), p.EXIT_OK)
        self.assertEqual(self.gw.launches, [])
        self.assertEqual(self.avisos, [])

    def test_dry_run_acusa_credencial_invalida(self):
        gw = GatewayFalso(erros={"home_region": erro(401, "NotAuthenticated")})
        self.assertEqual(self.executar(gw, dry_run=True), p.EXIT_CRITICAL)


class Discord(unittest.TestCase):
    URL = "https://discord.com/api/webhooks/123/abc"  # segredo-ok: URL falsa

    def test_falha_do_webhook_nao_derruba(self):
        with mock.patch.object(p.urllib.request, "urlopen", side_effect=OSError("fora")):
            self.assertFalse(p.post_discord(self.URL, "oi"))

    def test_webhook_de_outro_dominio_e_recusado(self):
        with mock.patch.object(p.urllib.request, "urlopen") as abrir:
            self.assertFalse(p.post_discord("https://exemplo.com/x", "oi"))
            abrir.assert_not_called()

    def test_run_conclui_mesmo_com_notificador_quebrado(self):
        notificar = p.make_notifier(self.URL)
        with mock.patch.object(p.urllib.request, "urlopen", side_effect=OSError("fora")):
            self.assertEqual(p.run(cfg(), GatewayFalso(), notificar, sleep=lambda s: None), p.EXIT_OK)


class ConfigEEncerramento(unittest.TestCase):
    ENV = {"OCI_TENANCY_OCID": "t", "OCI_USER_OCID": "u", "OCI_FINGERPRINT": "f", "OCI_PRIVATE_KEY": "k",
           "OCI_REGION": "sa-saopaulo-1", "OCI_COMPARTMENT_OCID": "c", "OCI_SUBNET_OCID": "s",
           "OCI_SSH_PUBLIC_KEY": "ssh-ed25519 AAAA"}

    def test_falta_de_variavel_e_erro_de_configuracao(self):
        env = dict(self.ENV)
        del env["OCI_SUBNET_OCID"]
        with self.assertRaises(p.ConfigError):
            p.Config.from_env(env)

    def test_padroes_seguros(self):
        c = p.Config.from_env(self.ENV)
        self.assertFalse(c.allow_fallback)
        self.assertFalse(c.dry_run)
        self.assertFalse(c.notify_ip)
        self.assertEqual(c.name, "gw2-a1")

    def test_logs_nao_mostram_ocid(self):
        self.assertNotIn("exemplo", p.redact("falhou em ocid1.instance.oc1.sa-saopaulo-1.exemplo agora"))

    def test_apos_o_sucesso_novas_execucoes_nao_criam_nem_avisam(self):
        gw = GatewayFalso()
        p.run(cfg(), gw, lambda k, t: None, sleep=lambda s: None)
        avisos = []
        for _ in range(3):
            self.assertEqual(p.run(cfg(), gw, lambda k, t: avisos.append(k), sleep=lambda s: None), p.EXIT_OK)
        self.assertEqual((len(gw.launches), avisos), (1, []))


if __name__ == "__main__":
    unittest.main()
