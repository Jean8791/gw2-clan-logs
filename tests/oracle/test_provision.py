"""Testes da lógica do provisionador Oracle A1. Rodam sem rede e sem a biblioteca `oci`.

    python3 -m unittest discover -s tests/oracle -v
"""
import io
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "scripts" / "oracle"))
import provision as p  # noqa: E402

OCID_FALSO = "ocid1.instance.oc1.sa-saopaulo-1.exemplo"
CAPACIDADE = ("InternalError", "Out of host capacity.")
AGORA = datetime(2026, 12, 2, 3, 10, tzinfo=timezone.utc)


def erro(status, code, msg=""):
    return p.ApiError(status, code, msg)


class GatewayFalso:
    """Imita a Oracle em memória. `escritas` registra tudo que mudaria algo lá."""

    def __init__(self, **ajustes):
        self.home = "sa-saopaulo-1"
        self.ads = ["AD-1"]
        self.a1 = (0, 0)  # OCPU e GB de A1 já usados na conta
        self.armazenado = 47  # GB de boot + bloco já usados na conta
        self.problemas = []
        self.instancias = []
        self.erros = {}
        self.launch_erros = []
        self.criar_ao_falhar = False
        self.lista_vazia_ate = 0  # consistência eventual: as N primeiras listagens vêm vazias
        self.listagens = 0
        self.launches = []
        self.escritas = []
        self.marcadas = []
        self.leituras_ate_rodar = 1
        self.__dict__.update(ajustes)

    def _falha(self, metodo):
        if metodo in self.erros:
            raise self.erros[metodo]

    def home_region(self):
        self._falha("home_region")
        return self.home

    def preflight(self):
        self._falha("preflight")
        return list(self.problemas)

    def availability_domains(self):
        return self.ads

    def find_instances(self, nome):
        self._falha("find_instances")
        self.listagens += 1
        if self.listagens <= self.lista_vazia_ate:
            return []
        return [dict(i) for i in self.instancias
                if i["name"] == nome or i["tags"].get(p.TAG_KEY) == p.TAG_VALUE]

    def a1_usage(self):
        self._falha("a1_usage")
        return self.a1

    def storage_gb(self):
        return self.armazenado

    def _criar(self, ad, ocpus, memory):
        inst = {"id": OCID_FALSO, "name": "gw2-a1", "state": "PROVISIONING", "ad": ad, "shape": p.SHAPE,
                "ocpus": ocpus, "memory": memory, "tags": {p.TAG_KEY: p.TAG_VALUE}}
        self.instancias.append(inst)
        return dict(inst)

    def launch(self, ad, ocpus, memory, token):
        self.launches.append((ad, ocpus, memory, token))
        self.escritas.append("launch")
        if self.launch_erros:
            falha = self.launch_erros.pop(0)
            if self.criar_ao_falhar:
                self._criar(ad, ocpus, memory)
            raise falha
        return self._criar(ad, ocpus, memory)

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
        self.escritas.append("mark_notified")
        self.marcadas.append(ocid)
        self.instancias[0]["tags"]["notificado"] = "sim"


class EstadoFalso:
    """Imita a issue que anota o pedido em andamento. Sobrevive entre execuções."""

    def __init__(self, pendente=None, erros=()):
        self.pendente, self.erros, self.escritas = pendente, set(erros), []

    def _falha(self, metodo):
        if metodo in self.erros:
            raise p.StateError(metodo)

    def pending(self):
        self._falha("pending")
        return self.pendente

    def mark(self):
        self._falha("mark")
        self.escritas.append("mark")
        self.pendente = 7

    def clear(self):
        self._falha("clear")
        self.escritas.append("clear")
        self.pendente = None


class GatewayProibido:
    def __getattr__(self, nome):
        raise AssertionError(f"não podia chamar a Oracle ({nome})")


def cfg(**o):
    base = dict(region="sa-saopaulo-1", compartment="c", subnet="s", ssh_key="ssh-ed25519 AAAA", enabled=True)
    base.update(o)
    return p.Config(**base)


def instancia(estado, **o):
    i = {"id": OCID_FALSO, "name": "gw2-a1", "state": estado, "ad": "AD-1", "shape": p.SHAPE,
         "ocpus": 2, "memory": 12, "tags": {p.TAG_KEY: p.TAG_VALUE, "notificado": "sim"}}
    i.update(o)
    return i


class Base(unittest.TestCase):
    def executar(self, gw=None, estado=None, agora=AGORA, **o):
        self.gw = gw or GatewayFalso()
        self.estado = estado or EstadoFalso()
        self.avisos = []
        self.codigo = p.run(cfg(**o), self.gw, lambda k, t: self.avisos.append((k, t)), state=self.estado,
                            sleep=lambda s: None, clock=lambda: agora)
        return self.codigo

    def tipos(self):
        return [k for k, _ in self.avisos]


class Ativacao(Base):
    def test_matriz_de_modos(self):
        casos = [({}, p.OFF),  # agendado, sem variável
                 ({"PROVISION_ENABLED": "true"}, p.REAL),  # agendado, ligado
                 ({"PROVISION_ENABLED": "false"}, p.OFF),
                 ({"PROVISION_ENABLED": "1"}, p.OFF),  # só "true" liga
                 ({"DRY_RUN": "true"}, p.DRY),  # manual, dry-run, desligado
                 ({"DRY_RUN": "true", "PROVISION_ENABLED": "true"}, p.DRY),  # dry-run vence
                 ({"DRY_RUN": "false"}, p.OFF),  # manual real sem habilitar
                 ({"DRY_RUN": "false", "PROVISION_ENABLED": "true"}, p.REAL),
                 ({"DRY_RUN": ""}, p.OFF)]
        for env, esperado in casos:
            self.assertEqual(p.mode_from_env(env), esperado, env)

    def test_config_nasce_desabilitada(self):
        self.assertFalse(p.Config(region="r", compartment="c", subnet="s", ssh_key="k").enabled)

    def test_desabilitado_nao_toca_na_oracle_nem_avisa(self):
        avisos = []
        codigo = p.run(cfg(enabled=False), GatewayProibido(), lambda k, t: avisos.append(k), state=EstadoFalso(), sleep=lambda s: None)
        self.assertEqual((codigo, avisos), (p.EXIT_OK, []))

    def test_dry_run_funciona_com_provisionamento_desabilitado(self):
        self.assertEqual(self.executar(enabled=False, dry_run=True), p.EXIT_OK)
        self.assertEqual(self.gw.escritas, [])
        self.assertGreater(self.gw.listagens, 0)

    def test_workflow_so_roda_agendado_com_a_variavel_ligada(self):
        wf = (RAIZ / ".github" / "workflows" / "provision-oracle-ampere.yml").read_text()
        self.assertIn("vars.PROVISION_ENABLED == 'true'", wf)
        self.assertNotIn("!= 'false'", wf)
        self.assertIn("PROVISION_ENABLED: ${{ vars.PROVISION_ENABLED }}", wf)


class DryRunSomenteLeitura(Base):
    def conferir_sem_escrita(self, gw):
        self.assertEqual(gw.escritas, [])
        self.assertEqual(gw.marcadas, [])
        self.assertEqual(self.avisos, [])

    def test_sem_instancia_nao_cria(self):
        self.assertEqual(self.executar(dry_run=True), p.EXIT_OK)
        self.conferir_sem_escrita(self.gw)

    def test_instancia_rodando_sem_tag_nao_grava_tag_nem_avisa(self):
        gw = GatewayFalso(instancias=[instancia("RUNNING", tags={p.TAG_KEY: p.TAG_VALUE})])
        self.assertEqual(self.executar(gw, dry_run=True), p.EXIT_OK)
        self.conferir_sem_escrita(gw)
        self.assertNotIn("notificado", gw.instancias[0]["tags"])

    def test_erro_critico_no_dry_run_nao_vai_ao_discord(self):
        gw = GatewayFalso(erros={"home_region": erro(401, "NotAuthenticated")})
        self.assertEqual(self.executar(gw, dry_run=True), p.EXIT_CRITICAL)
        self.conferir_sem_escrita(gw)

    def test_dry_run_acusa_problema_da_pre_verificacao(self):
        gw = GatewayFalso(problemas=["sub-rede: privada"])
        self.assertEqual(self.executar(gw, dry_run=True), p.EXIT_CRITICAL)
        self.assertEqual(gw.launches, [])

    def test_notificador_do_dry_run_nao_usa_a_rede(self):
        with mock.patch.object(p, "_abrir") as abrir:
            p.make_notifier("https://discord.com/api/webhooks/1/a", "", dry_run=True)("critico", "x")  # segredo-ok
            abrir.assert_not_called()


class Capacidade(Base):
    def test_sem_capacidade_nao_e_falha_nem_avisa(self):
        gw = GatewayFalso(launch_erros=[erro(500, *CAPACIDADE)])
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(self.avisos, [])
        self.assertEqual(len(gw.launches), 1)

    def test_tenta_todos_os_ads_um_por_vez(self):
        gw = GatewayFalso(ads=["AD-1", "AD-2"], launch_erros=[erro(500, *CAPACIDADE)] * 2)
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

    def test_aviso_diz_que_so_a_vm_foi_vista_e_pede_acao_manual(self):
        self.executar()
        self.assertIn("SSH", self.avisos[0][1])
        self.assertIn("AÇÃO MANUAL", self.avisos[0][1])
        self.assertIn("PROVISION_ENABLED=false", self.avisos[0][1])

    def test_ip_publico_so_com_autorizacao(self):
        self.executar()
        self.assertNotIn("203.0.113.10", self.avisos[0][1])
        self.executar(notify_ip=True)
        self.assertIn("203.0.113.10", self.avisos[0][1])

    def test_pedido_aceito_mas_ainda_nao_ligada_nao_avisa_sucesso(self):
        gw = GatewayFalso(leituras_ate_rodar=10_000)
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(self.avisos, [])
        self.assertEqual(gw.instancias[0]["state"], "PROVISIONING")

    def test_aviso_que_falha_nao_grava_tag_e_repete_depois(self):
        gw = GatewayFalso()
        p.run(cfg(), gw, lambda k, t: False, state=EstadoFalso(), sleep=lambda s: None)
        self.assertEqual(gw.marcadas, [])
        self.executar(gw)
        self.assertEqual(self.tipos(), ["sucesso"])
        self.assertEqual(gw.marcadas, [OCID_FALSO])

    def test_falha_ao_gravar_tag_ainda_avisa_sucesso(self):
        gw = GatewayFalso()
        gw.mark_notified = mock.Mock(side_effect=p.NetworkError("x"))
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(self.tipos(), ["sucesso"])

    def test_apos_o_sucesso_novas_execucoes_nao_criam_nem_avisam(self):
        gw = GatewayFalso()
        self.executar(gw)
        for _ in range(3):
            self.assertEqual(self.executar(gw), p.EXIT_OK)
            self.assertEqual(self.avisos, [])
        self.assertEqual(len(gw.launches), 1)


class Duplicidade(Base):
    def test_instancia_existente_nao_cria_outra(self):
        gw = GatewayFalso(instancias=[instancia("RUNNING")])
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual((gw.launches, self.avisos), ([], []))

    def test_instancia_em_criacao_impede_nova_solicitacao(self):
        gw = GatewayFalso(instancias=[instancia("PROVISIONING")])
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(gw.launches, [])

    def test_vm_renomeada_a_mao_continua_reconhecida_pela_tag(self):
        gw = GatewayFalso(instancias=[instancia("RUNNING", name="outro-nome")])
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(gw.launches, [])

    def test_mais_de_uma_instancia_da_automacao_e_critico(self):
        gw = GatewayFalso(instancias=[instancia("RUNNING"), instancia("RUNNING", id="outra")])
        self.assertEqual(self.executar(gw), p.EXIT_CRITICAL)
        self.assertEqual(gw.launches, [])

    def test_existente_rodando_sem_aviso_anterior_avisa_uma_vez(self):
        gw = GatewayFalso(instancias=[instancia("RUNNING", tags={p.TAG_KEY: p.TAG_VALUE})])
        self.executar(gw)
        self.assertEqual(self.tipos(), ["sucesso"])
        self.executar(gw)
        self.assertEqual(self.tipos(), [])

    def test_existente_fora_da_configuracao_e_critico(self):
        gw = GatewayFalso(instancias=[instancia("RUNNING", ocpus=4)])
        self.assertEqual(self.executar(gw), p.EXIT_CRITICAL)
        self.assertEqual(self.tipos(), ["critico"])


class ConsistenciaEventual(Base):
    def test_timeout_com_criacao_ainda_invisivel_nao_duplica(self):
        # a Oracle criou, mas a 1ª listagem de reconciliação ainda vem vazia
        gw = GatewayFalso(launch_erros=[p.NetworkError("timeout")], criar_ao_falhar=True, lista_vazia_ate=2)
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(len(gw.launches), 1)
        self.assertEqual(self.tipos(), ["sucesso"])

    def test_resposta_5xx_com_criacao_feita_e_reconciliada(self):
        gw = GatewayFalso(launch_erros=[erro(502, "BadGateway")], criar_ao_falhar=True)
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(len(gw.launches), 1)
        self.assertEqual(self.tipos(), ["sucesso"])

    def test_5xx_sem_criacao_e_inconclusivo_e_nao_tenta_de_novo_na_mesma_execucao(self):
        gw = GatewayFalso(launch_erros=[erro(502, "BadGateway")])
        self.assertEqual(self.executar(gw), p.EXIT_INCONCLUSIVE)
        self.assertEqual(len(gw.launches), 1)
        self.assertEqual(self.avisos, [])

    def test_timeout_sem_criacao_espera_e_sai_inconclusivo(self):
        gw = GatewayFalso(launch_erros=[p.NetworkError("timeout")])
        self.assertEqual(self.executar(gw), p.EXIT_INCONCLUSIVE)
        self.assertEqual(len(gw.launches), 1)

    def test_reconciliacao_espera_entre_as_leituras(self):
        gw = GatewayFalso(launch_erros=[p.NetworkError("timeout")])
        esperas = []
        p.run(cfg(), gw, lambda k, t: None, state=EstadoFalso(), sleep=esperas.append, clock=lambda: AGORA)
        self.assertEqual(esperas.count(p.RECONCILE_WAIT), p.RECONCILE_TRIES - 1)

    def test_repetir_na_mesma_janela_usa_o_mesmo_token_e_na_seguinte_outro(self):
        gw = GatewayFalso(launch_erros=[erro(500, *CAPACIDADE)] * 2)
        self.executar(gw)
        self.executar(gw)
        self.assertEqual(len(gw.launches), 2)
        self.assertEqual(gw.launches[0][3], gw.launches[1][3])
        depois = datetime(2026, 12, 2, 3, 40, tzinfo=timezone.utc)
        self.assertNotEqual(p.retry_token(cfg(), "AD-1", 2, 12, AGORA), p.retry_token(cfg(), "AD-1", 2, 12, depois))

    def test_token_muda_com_a_configuracao(self):
        base = p.retry_token(cfg(), "AD-1", 2, 12, AGORA)
        self.assertNotEqual(base, p.retry_token(cfg(), "AD-1", 1, 6, AGORA))
        self.assertNotEqual(base, p.retry_token(cfg(), "AD-2", 2, 12, AGORA))


class PedidoPendente(Base):
    DEPOIS = datetime(2026, 12, 2, 9, 40, tzinfo=timezone.utc)  # outra janela de token

    def test_inconclusivo_bloqueia_as_execucoes_seguintes_enquanto_a_vm_nao_aparece(self):
        for falha in (p.NetworkError("timeout"), erro(502, "BadGateway"), erro(409, "InvalidatedRetryToken")):
            with self.subTest(falha=str(falha)):
                gw, estado = GatewayFalso(launch_erros=[falha]), EstadoFalso()
                self.assertEqual(self.executar(gw, estado), p.EXIT_INCONCLUSIVE)
                self.assertIsNotNone(estado.pendente)
                for _ in range(2):
                    self.assertEqual(self.executar(gw, estado, agora=self.DEPOIS), p.EXIT_CRITICAL)
                    self.assertEqual(self.tipos(), ["critico"])
                    self.assertIn("#7", self.avisos[0][1])
                self.assertEqual(len(gw.launches), 1)

    def test_anota_antes_de_pedir(self):
        gw, estado = GatewayFalso(), EstadoFalso()
        gw.launch = mock.Mock(side_effect=RuntimeError("o processo morreu no meio do pedido"))
        with self.assertRaises(RuntimeError):
            self.executar(gw, estado)
        self.assertEqual(estado.escritas, ["mark"])

    def test_resposta_definitiva_libera(self):
        for falhas in ([erro(500, *CAPACIDADE)], [erro(429, "TooManyRequests")], [erro(400, "LimitExceeded")],
                       [erro(401, "NotAuthenticated")], [erro(400, "InvalidParameter")], []):
            with self.subTest(falhas=[str(f) for f in falhas]):
                estado = EstadoFalso()
                self.executar(GatewayFalso(launch_erros=list(falhas)), estado)
                self.assertIsNone(estado.pendente)
                self.assertEqual(estado.escritas, ["mark", "clear"])

    def test_vm_que_aparece_depois_resolve_a_pendencia_sem_novo_pedido(self):
        estado = EstadoFalso(pendente=7)
        self.assertEqual(self.executar(GatewayFalso(instancias=[instancia("RUNNING")]), estado), p.EXIT_OK)
        self.assertEqual((self.gw.launches, estado.pendente), ([], None))

    def test_reconciliacao_que_acha_a_vm_libera(self):
        estado = EstadoFalso()
        self.executar(GatewayFalso(launch_erros=[p.NetworkError("t")], criar_ao_falhar=True), estado)
        self.assertIsNone(estado.pendente)

    def test_sem_conseguir_ler_ou_gravar_a_anotacao_nao_pede(self):
        for metodo in ("pending", "mark"):
            with self.subTest(metodo=metodo):
                self.assertEqual(self.executar(estado=EstadoFalso(erros=[metodo])), p.EXIT_CRITICAL)
                self.assertEqual((self.gw.launches, self.tipos()), ([], ["critico"]))

    def test_falha_ao_liberar_para_a_execucao_e_segue_bloqueado(self):
        gw = GatewayFalso(ads=["AD-1", "AD-2"], launch_erros=[erro(500, *CAPACIDADE)])
        estado = EstadoFalso(erros=["clear"])
        self.assertEqual(self.executar(gw, estado), p.EXIT_CRITICAL)
        self.assertEqual((len(gw.launches), estado.pendente), (1, 7))

    def test_dry_run_acusa_a_pendencia_sem_gravar(self):
        for instancias in ([], [instancia("RUNNING")]):
            estado = EstadoFalso(pendente=7)
            codigo = self.executar(GatewayFalso(instancias=instancias), estado, dry_run=True)
            self.assertEqual(codigo, p.EXIT_OK if instancias else p.EXIT_CRITICAL)
            self.assertEqual((estado.escritas, self.gw.launches, self.avisos), ([], [], []))

    def test_reconciliacao_com_varias_instancias_e_critica_e_continua_pendente(self):
        gw, estado = GatewayFalso(), EstadoFalso()

        def criar_duas(*args):
            gw.instancias += [instancia("RUNNING"), instancia("RUNNING", id="outra")]
            raise p.NetworkError("timeout")

        gw.launch = criar_duas
        self.assertEqual(self.executar(gw, estado), p.EXIT_CRITICAL)
        self.assertEqual((self.tipos(), estado.pendente, gw.escritas), (["critico"], 7, []))


    def test_falha_de_leitura_na_reconciliacao_segue_tentando_e_sai_inconclusivo(self):
        for falha in (p.NetworkError("sem rede"), erro(429, "TooManyRequests")):
            with self.subTest(falha=str(falha)):
                gw, estado = GatewayFalso(), EstadoFalso()

                def sem_resposta(*args):
                    gw.erros["find_instances"] = falha
                    raise p.NetworkError("timeout")

                gw.launch = sem_resposta
                esperas = []
                codigo = p.run(cfg(), gw, lambda k, t: None, state=estado, sleep=esperas.append, clock=lambda: AGORA)
                self.assertEqual((codigo, estado.pendente), (p.EXIT_INCONCLUSIVE, 7))
                self.assertEqual(esperas.count(p.RECONCILE_WAIT), p.RECONCILE_TRIES - 1)

    def test_falha_ao_liberar_com_a_vm_criada_ainda_espera_e_avisa(self):
        for gw in (GatewayFalso(), GatewayFalso(launch_erros=[p.NetworkError("t")], criar_ao_falhar=True)):
            estado = EstadoFalso(erros=["clear"])
            self.assertEqual(self.executar(gw, estado), p.EXIT_OK)
            self.assertEqual((self.tipos(), estado.pendente), (["sucesso"], 7))


    def test_issue_indisponivel_nao_impede_o_aviso_de_vm_que_ja_existe(self):
        for metodo in ("pending", "clear"):
            with self.subTest(metodo=metodo):
                gw = GatewayFalso(instancias=[instancia("RUNNING", tags={p.TAG_KEY: p.TAG_VALUE})])
                self.assertEqual(self.executar(gw, EstadoFalso(pendente=7, erros=[metodo])), p.EXIT_OK)
                self.assertEqual((self.tipos(), gw.launches), (["sucesso"], []))

    def test_vm_existente_sem_pendencia_nao_grava_na_issue(self):
        self.executar(GatewayFalso(instancias=[instancia("RUNNING")]))
        self.assertEqual(self.estado.escritas, [])

    def test_log_da_reconciliacao_nao_mostra_a_mensagem_da_oracle(self):
        gw = GatewayFalso()

        def sem_resposta(*args):
            gw.erros["find_instances"] = erro(500, "InternalError", "conta fulano em 203.0.113.9")
            raise p.NetworkError("timeout")

        gw.launch = sem_resposta
        with mock.patch.object(p, "log") as registro:
            self.executar(gw)
        saida = " ".join(str(c.args[0]) for c in registro.call_args_list)
        self.assertIn("500 InternalError", saida)
        self.assertNotIn("fulano", saida)
        self.assertNotIn("203.0.113.9", saida)


class AceitoAindaInvisivel(Base):
    """A Oracle aceitou o pedido, mas a listagem ainda não mostra a VM."""

    DEPOIS = datetime(2026, 12, 2, 3, 40, tzinfo=timezone.utc)  # outra janela de token

    def test_segunda_execucao_nao_pede_outra_vm(self):
        for leituras in (1, 10_000):  # ligou na 1ª execução, ou ainda criando quando ela terminou
            with self.subTest(leituras=leituras):
                gw = GatewayFalso(lista_vazia_ate=10_000, leituras_ate_rodar=leituras)
                estado = EstadoFalso()
                self.assertEqual(self.executar(gw, estado), p.EXIT_OK)
                self.assertEqual((len(gw.launches), estado.pendente), (1, 7))
                self.assertEqual(self.executar(gw, estado, agora=self.DEPOIS), p.EXIT_CRITICAL)
                self.assertEqual((len(gw.launches), estado.pendente, self.tipos()), (1, 7, ["critico"]))

                gw.lista_vazia_ate = 0  # a VM aparece: libera sem novo pedido
                self.assertEqual(self.executar(gw, estado, agora=self.DEPOIS), p.EXIT_OK)
                self.assertEqual((len(gw.launches), estado.pendente), (1, None))

    def test_listagem_que_falha_depois_do_aceite_mantem_pendente(self):
        gw, estado = GatewayFalso(), EstadoFalso()
        aceitar = gw.launch

        def aceitar_e_perder_a_listagem(*args):
            gw.erros["find_instances"] = p.NetworkError("sem rede")
            return aceitar(*args)

        gw.launch = aceitar_e_perder_a_listagem
        self.assertEqual(self.executar(gw, estado), p.EXIT_OK)
        self.assertEqual((self.tipos(), estado.pendente), (["sucesso"], 7))


class IpPublicoIlegivel(Base):
    def test_vm_criada_e_avisada_mesmo_sem_conseguir_ler_o_ip(self):
        for falha in (p.NetworkError("sem rede"), erro(404, "NotAuthorizedOrNotFound")):
            with self.subTest(falha=str(falha)):
                gw = GatewayFalso()
                gw.public_ip = mock.Mock(side_effect=falha)
                self.assertEqual(self.executar(gw, notify_ip=True), p.EXIT_OK)
                self.assertEqual((self.tipos(), gw.marcadas), (["sucesso"], [OCID_FALSO]))
                self.assertNotIn("IP público", self.avisos[0][1])


class TesteDaTrava(unittest.TestCase):
    """Duas execuções contra um GitHub em memória, sem Oracle."""

    def setUp(self):
        self.issues = []

    def send(self, token, method, path, body=None):
        if method == "GET":
            return [dict(i) for i in self.issues]
        if method == "POST":
            self.issues.append({"number": len(self.issues) + 1, "user": {"login": p.BOT}, **body})
        else:
            self.issues[int(path.rsplit("/", 1)[1]) - 1].update(body)
        return dict(self.issues[-1])

    def executar(self, etapa):
        env = {"TESTAR_TRAVA": etapa, "GITHUB_REPOSITORY": "dono/repo", "GITHUB_TOKEN": "token-falso"}
        criar = p.IssueState
        with mock.patch.dict(p.os.environ, env, clear=True), \
                mock.patch.object(p, "IssueState", lambda *a, **k: criar(*a, send=self.send, **k)), \
                mock.patch.object(p, "OciGateway", side_effect=AssertionError("o teste não usa a Oracle")):
            return p.main()

    def test_grava_numa_execucao_e_a_seguinte_encontra_e_libera(self):
        self.assertEqual(self.executar("gravar"), p.EXIT_OK)
        self.assertEqual([(i["title"], i["body"].split("\n")[0]) for i in self.issues], [(p.TEST_TITLE, p.PENDING)])
        self.assertEqual(self.executar("conferir"), p.EXIT_OK)
        self.assertEqual((len(self.issues), self.issues[0]["body"].split("\n")[0]), (1, p.FREE))

    def test_conferir_sem_anotacao_anterior_falha(self):
        self.assertEqual(self.executar("conferir"), p.EXIT_CRITICAL)
        self.assertEqual(self.issues, [])

    def test_nao_toca_na_trava_de_verdade(self):
        self.issues.append({"number": 1, "title": p.STATE_TITLE, "body": p.PENDING, "user": {"login": p.BOT}})
        self.executar("gravar")
        self.executar("conferir")
        self.assertEqual(self.issues[0]["body"], p.PENDING)

    def test_workflow_oferece_o_teste(self):
        wf = (RAIZ / ".github" / "workflows" / "provision-oracle-ampere.yml").read_text()
        self.assertIn('options: ["nao", "gravar", "conferir"]', wf)
        self.assertIn("TESTAR_TRAVA: ${{ inputs.testar_trava }}", wf)


class IssueDeEstado(unittest.TestCase):
    def github(self, issues):
        self.chamadas = []

        def send(token, method, path, body=None):
            self.chamadas.append((method, path, body))
            if method == "GET":
                pagina = int(path.rsplit("page=", 1)[1])
                return issues[(pagina - 1) * 100:pagina * 100]
            return {"number": 99}

        return p.IssueState("dono/repo", "token-falso", send=send)

    def issue(self, numero, corpo, **o):
        return {"number": numero, "title": p.STATE_TITLE, "body": corpo, "user": {"login": p.BOT}, **o}

    def escritas(self):
        return [(m, path) for m, path, _ in self.chamadas if m != "GET"]

    def test_sem_issue_esta_livre_e_a_primeira_anotacao_cria_e_libera_a_mesma(self):
        estado = self.github([])
        self.assertIsNone(estado.pending())
        estado.mark()
        estado.clear()
        self.assertEqual(self.escritas(), [("POST", "/repos/dono/repo/issues"),
                                           ("PATCH", "/repos/dono/repo/issues/99")])
        self.assertTrue(self.chamadas[-2][2]["body"].startswith(p.PENDING))
        self.assertTrue(self.chamadas[-1][2]["body"].startswith(p.FREE))

    def test_reaproveita_a_issue_livre(self):
        estado = self.github([self.issue(3, p.FREE)])
        self.assertIsNone(estado.pending())
        estado.mark()
        self.assertEqual(self.escritas(), [("PATCH", "/repos/dono/repo/issues/3")])

    def test_pendente_ou_corpo_irreconhecivel_bloqueia(self):
        for corpo in (p.PENDING, "editado à mão", "", None):
            self.assertEqual(self.github([self.issue(3, corpo)]).pending(), 3, corpo)

    def test_pede_so_issues_abertas_e_filtra_no_servidor_por_cada_autor_valido(self):
        self.github([]).pending()
        caminhos = [c[1] for c in self.chamadas]
        self.assertEqual(len(caminhos), 2)
        self.assertTrue(all("state=open" in c for c in caminhos))
        self.assertIn("creator=github-actions%5Bbot%5D", caminhos[0])
        self.assertIn("creator=dono", caminhos[1])

    def test_vale_a_issue_do_bot_e_a_do_dono_do_repositorio(self):
        for autor in (p.BOT, "dono", "Dono"):
            estado = self.github([self.issue(3, p.PENDING, user={"login": autor})])
            self.assertEqual(estado.pending(), 3, autor)

    def test_ignora_issue_de_estranho_no_repositorio_publico(self):
        estado = self.github([self.issue(3, p.PENDING, user={"login": "estranho"}), self.issue(4, p.FREE)])
        self.assertIsNone(estado.pending())
        self.assertEqual(estado.numero, 4)

    def test_ignora_outros_titulos_e_pull_requests_e_le_todas_as_paginas(self):
        outras = [{"number": n, "title": "outra", "body": "", "user": {"login": p.BOT}} for n in range(100)]
        outras.append(self.issue(1, p.PENDING, pull_request={}))
        self.assertIsNone(self.github(list(outras)).pending())
        self.assertEqual(self.github(outras + [self.issue(5, p.PENDING)]).pending(), 5)

    def test_caminho_http_com_sucesso_cria_edita_e_le_a_issue(self):
        pedidos = []
        respostas = [[], [], {"number": 12}, {"number": 12}, [self.issue(12, p.FREE)], []]

        def abrir(req):
            pedidos.append(req)
            return io.BytesIO(json.dumps(respostas[len(pedidos) - 1]).encode())

        with mock.patch.object(p, "_abrir", abrir):
            estado = p.IssueState("dono/repo", "token-falso")
            self.assertIsNone(estado.pending())
            estado.mark()
            estado.clear()
            self.assertIsNone(p.IssueState("dono/repo", "token-falso").pending())

        base = "https://api.github.com/repos/dono/repo/issues"
        bot = f"{base}?state=open&per_page=100&creator=github-actions%5Bbot%5D&page=1"
        dono = f"{base}?state=open&per_page=100&creator=dono&page=1"
        self.assertEqual([(r.get_method(), r.full_url) for r in pedidos],
                         [("GET", bot), ("GET", dono), ("POST", base), ("PATCH", f"{base}/12"), ("GET", bot), ("GET", dono)])
        for r in pedidos:
            self.assertEqual((r.get_header("Authorization"), r.get_header("Accept"), r.get_header("Content-type")),
                             ("Bearer token-falso", "application/vnd.github+json", "application/json"))
        self.assertIsNone(pedidos[0].data)
        criada, editada = json.loads(pedidos[2].data), json.loads(pedidos[3].data)
        self.assertEqual((criada["title"], criada["body"].split("\n")[0]), (p.STATE_TITLE, p.PENDING))
        self.assertEqual((list(editada), editada["body"].split("\n")[0]), (["body"], p.FREE))

    def test_erro_de_http_vira_state_error(self):
        with mock.patch.object(p, "_abrir", side_effect=OSError("fora")):
            with self.assertRaises(p.StateError):
                p.IssueState("dono/repo", "token-falso").pending()

    def test_workflow_da_o_token_so_com_leitura_e_issues(self):
        wf = (RAIZ / ".github" / "workflows" / "provision-oracle-ampere.yml").read_text()
        self.assertIn("permissions:\n  contents: read\n  issues: write #", wf)
        self.assertIn("GITHUB_TOKEN: ${{ github.token }}", wf)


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

    def test_regiao_diferente_da_regiao_principal(self):
        self.conferir_critico(GatewayFalso(home="us-ashburn-1"))

    def test_configuracao_incorreta_400(self):
        gw = GatewayFalso(launch_erros=[erro(400, "InvalidParameter", "subnet")])
        self.assertEqual(self.executar(gw), p.EXIT_CRITICAL)

    def test_pre_verificacao_com_problema_bloqueia(self):
        self.conferir_critico(GatewayFalso(problemas=["imagem: não achada"]))


class FranquiaGratuita(Base):
    def test_a1_ja_usado_acima_do_cabivel_bloqueia(self):
        for usado in [(1, 6), (2, 12), (0, 1), (1, 0)]:
            with self.subTest(usado=usado):
                self.executar(GatewayFalso(a1=usado))
                self.assertEqual((self.codigo, self.gw.launches), (p.EXIT_CRITICAL, []))

    def test_a1_no_limite_exato_ainda_cabe_a_alternativa(self):
        gw = GatewayFalso(a1=(1, 6))
        self.assertEqual(self.executar(gw, allow_fallback=True), p.EXIT_OK)
        self.assertEqual([(l[1], l[2]) for l in gw.launches], [(1, 6)])

    def test_um_gb_acima_nao_cabe(self):
        self.assertEqual(self.executar(GatewayFalso(a1=(1, 7)), allow_fallback=True), p.EXIT_CRITICAL)

    def test_armazenamento_exato_passa(self):
        self.assertEqual(self.executar(GatewayFalso(armazenado=150)), p.EXIT_OK)
        self.assertEqual(len(self.gw.launches), 1)

    def test_armazenamento_acima_bloqueia(self):
        self.assertEqual(self.executar(GatewayFalso(armazenado=151)), p.EXIT_CRITICAL)
        self.assertEqual(self.gw.launches, [])

    def test_armazenamento_abaixo_passa(self):
        self.assertEqual(self.executar(GatewayFalso(armazenado=47)), p.EXIT_OK)
        self.assertEqual(len(self.gw.launches), 1)

    def test_consumo_indeterminavel_bloqueia_a_criacao(self):
        gw = GatewayFalso(erros={"a1_usage": erro(404, "NotAuthorizedOrNotFound")})
        self.assertEqual(self.executar(gw), p.EXIT_CRITICAL)
        self.assertEqual((gw.launches, self.tipos()), ([], ["critico"]))

    def test_so_a_configuracao_prioritaria_por_padrao(self):
        self.assertEqual(p.build_attempts(allow_fallback=False), [(2, 12)])

    def test_alternativas_so_com_autorizacao(self):
        self.assertEqual(p.build_attempts(allow_fallback=True), [(2, 12), (1, 12), (1, 8), (1, 6)])

    def test_nenhuma_tentativa_passa_do_gratuito(self):
        for ocpus, mem in p.build_attempts(allow_fallback=True):
            self.assertLessEqual(ocpus, 2)
            self.assertLessEqual(mem, 12)
        self.assertEqual(p.SHAPE, "VM.Standard.A1.Flex")

    def test_alternativa_invalida_na_oracle_passa_para_a_proxima(self):
        gw = GatewayFalso(launch_erros=[erro(500, *CAPACIDADE), erro(400, "InvalidParameter", "ratio")])
        self.executar(gw, allow_fallback=True)
        self.assertEqual([(l[1], l[2]) for l in gw.launches][:3], [(2, 12), (1, 12), (1, 8)])


class ErrosTransitorios(Base):
    def test_limite_de_requisicoes_para_sem_falhar(self):
        gw = GatewayFalso(ads=["AD-1", "AD-2"], launch_erros=[erro(429, "TooManyRequests")])
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual((len(gw.launches), self.avisos), (1, []))

    def test_rede_na_leitura_tenta_na_proxima_execucao(self):
        gw = GatewayFalso(erros={"find_instances": p.NetworkError("sem rede")})
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(gw.launches, [])

    def test_404_logo_apos_criar_nao_e_critico(self):
        gw = GatewayFalso(erros={"get_instance": erro(404, "NotAuthorizedOrNotFound")})
        self.assertEqual(self.executar(gw), p.EXIT_OK)
        self.assertEqual(self.avisos, [])


class Classificacao(unittest.TestCase):
    def test_pares_status_codigo(self):
        casos = [(401, "NotAuthenticated", "", p.AUTH), (403, "NotAuthorized", "", p.PERMISSION),
                 (404, "NotAuthorizedOrNotFound", "", p.PERMISSION), (429, "TooManyRequests", "", p.RATE),
                 (400, "LimitExceeded", "", p.LIMIT), (500, "InternalError", "Out of host capacity.", p.CAPACITY),
                 (500, "InternalError", "outra coisa", p.INCONCLUSIVE), (400, "InvalidParameter", "", p.CONFIG),
                 (409, "InvalidatedRetryToken", "", p.INCONCLUSIVE), (502, "BadGateway", "", p.INCONCLUSIVE)]
        for status, code, msg, esperado in casos:
            self.assertEqual(p.classify(erro(status, code, msg)), esperado, (status, code))


class Discord(unittest.TestCase):
    URL = "https://discord.com/api/webhooks/123/abc"  # segredo-ok: URL falsa

    def test_aceita_so_https_discord_e_caminho_de_webhook(self):
        self.assertTrue(p.valid_webhook(self.URL))
        for ruim in ["http://discord.com/api/webhooks/1/a", "https://discord.com.evil.com/api/webhooks/1/a",  # segredo-ok: URL falsa de teste
                     "https://discord.com:8443/api/webhooks/1/a", "https://x@discord.com/api/webhooks/1/a",  # segredo-ok: URL falsa de teste
                     "https://discord.com/outro/caminho", "https://exemplo.com/api/webhooks/1/a", ""]:
            self.assertFalse(p.valid_webhook(ruim), ruim)

    def test_webhook_recusado_nao_abre_conexao(self):
        with mock.patch.object(p, "_abrir") as abrir:
            self.assertFalse(p.post_discord("https://exemplo.com/x", "oi"))
            abrir.assert_not_called()

    def test_redirecionamento_e_recusado(self):
        self.assertIsNone(p._SemRedirecionar().redirect_request(None, None, 302, "", {}, "https://evil.example"))

    def test_falha_do_webhook_nao_derruba(self):
        with mock.patch.object(p, "_abrir", side_effect=OSError("fora")):
            self.assertFalse(p.post_discord(self.URL, "oi"))
            self.assertEqual(p.run(cfg(), GatewayFalso(), p.make_notifier(self.URL), state=EstadoFalso(), sleep=lambda s: None),
                             p.EXIT_OK)

    def test_discord_e_opcional(self):
        gw = GatewayFalso()
        self.assertEqual(p.run(cfg(), gw, p.make_notifier(""), state=EstadoFalso(), sleep=lambda s: None), p.EXIT_OK)
        self.assertEqual(gw.marcadas, [OCID_FALSO])

    def test_critico_agendado_so_uma_vez_por_dia(self):
        def enviado(event, hora, minuto, tipo="critico"):
            agora = datetime(2026, 12, 2, hora, minuto, tzinfo=timezone.utc)
            with mock.patch.object(p, "_abrir") as abrir:
                p.make_notifier(self.URL, event, now=agora)(tipo, "x")
                return abrir.called
        self.assertTrue(enviado("schedule", 12, 17))
        self.assertTrue(enviado("schedule", 12, 59))
        self.assertFalse(enviado("schedule", 13, 17))
        self.assertFalse(enviado("schedule", 3, 17))
        self.assertTrue(enviado("workflow_dispatch", 3, 17))
        self.assertTrue(enviado("schedule", 3, 17, tipo="sucesso"))


class ConfigELog(unittest.TestCase):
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
        self.assertEqual((c.enabled, c.allow_fallback, c.dry_run, c.notify_ip, c.name),
                         (False, False, False, False, "gw2-a1"))
        self.assertTrue(p.Config.from_env({**self.ENV, "PROVISION_ENABLED": "true"}).enabled)

    def test_chave_ssh_precisa_ter_formato_de_chave_publica(self):
        for ruim in ["", "senha123", "-----BEGIN OPENSSH PRIVATE KEY-----", "ssh-ed25519"]:  # segredo-ok: entrada inválida de teste, não é chave
            with self.assertRaises(p.ConfigError, msg=ruim):
                p.Config.from_env({**self.ENV, "OCI_SSH_PUBLIC_KEY": ruim})
        p.Config.from_env({**self.ENV, "OCI_SSH_PUBLIC_KEY": "ssh-rsa AAAAB3Nza+/= comentario"})

    def test_logs_nao_mostram_ocid(self):
        self.assertNotIn("exemplo", p.redact("falhou em ocid1.instance.oc1.sa-saopaulo-1.exemplo agora"))


if __name__ == "__main__":
    unittest.main()
