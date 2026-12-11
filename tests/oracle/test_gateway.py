"""Testes do OciGateway com o SDK real da Oracle e clientes simulados (sem rede, sem criar nada).

Toda chamada aos simulados é conferida contra a assinatura do cliente real do SDK.

Precisam da biblioteca `oci` (pip install --require-hashes -r scripts/oracle/requirements.txt);
sem ela, são pulados.
"""
import inspect
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "oracle"))
import provision as p  # noqa: E402
from test_provision import EstadoFalso  # noqa: E402

try:
    import oci
except ImportError:  # pragma: no cover
    oci = None

TENANCY = "ocid1.tenancy.oc1..raiz"
COMP = "ocid1.compartment.oc1..nova"
FILHO = "ocid1.compartment.oc1..prod"
IMG = "ocid1.image.oc1..img"


def r(data, proxima=None):
    return NS(data=data, has_next_page=proxima is not None, next_page=proxima, status=200, headers={}, request=None)


def listagem(f):
    m = mock.Mock(side_effect=f)
    m.__name__ = "list_simulado"  # a paginação do SDK lê o nome da função
    return m


def pagina(paginas):
    def f(*args, **kwargs):
        i = int(kwargs.get("page", 0))
        return r(paginas[i], str(i + 1) if i + 1 < len(paginas) else None)
    return listagem(f)


def por_compartimento(mapa):
    def f(*args, **kwargs):
        comp = args[0] if args else kwargs["compartment_id"]
        paginas = mapa.get(comp, [[]])
        i = int(kwargs.get("page", 0))
        return r(paginas[i], str(i + 1) if i + 1 < len(paginas) else None)
    return listagem(f)


def inst(ocid, nome, estado, shape=p.SHAPE, ocpus=2, mem=12, tags=None):
    sc = NS(ocpus=ocpus, memory_in_gbs=mem) if ocpus is not None else None
    return NS(id=ocid, display_name=nome, lifecycle_state=estado, availability_domain="AD-1", shape=shape,
              shape_config=sc, freeform_tags=tags or {})


def vol(gb, estado="AVAILABLE"):
    return NS(size_in_gbs=gb, lifecycle_state=estado)


def mundo(instancias=None):
    """Conta de teste feliz: uma região principal, 1 AD, um compartimento filho, nada criado."""
    c = NS(compute=mock.MagicMock(), network=mock.MagicMock(), storage=mock.MagicMock(), identity=mock.MagicMock())
    c.identity.list_region_subscriptions = pagina([[NS(region_name="sa-saopaulo-1", is_home_region=True)]])
    c.identity.list_availability_domains = pagina([[NS(name="AD-1")]])
    c.identity.list_compartments = pagina([[NS(id=COMP, lifecycle_state="ACTIVE"), NS(id=FILHO, lifecycle_state="ACTIVE")]])
    c.identity.get_compartment.return_value = r(NS())
    c.network.get_subnet.return_value = r(NS(lifecycle_state="AVAILABLE", prohibit_public_ip_on_vnic=False))
    c.compute.list_images.return_value = r([NS(id=IMG, display_name="Canonical-Ubuntu-24.04-aarch64-2026.11.01-0")])
    c.compute.list_shapes = pagina([[NS(shape=p.SHAPE)]])
    c.compute.list_instances = por_compartimento(instancias or {})
    c.storage.list_boot_volumes = pagina([[]])
    c.storage.list_volumes = pagina([[]])
    return c


class Assinado:
    """Recusa, como o SDK, uma chamada que a assinatura do cliente real não aceita."""

    def __init__(self, falso, real):
        self.falso, self.real = falso, real

    def __getattr__(self, nome):
        assinatura = inspect.signature(getattr(self.real, nome))

        def chamar(*args, **kwargs):
            assinatura.bind(None, *args, **kwargs)
            return getattr(self.falso, nome)(*args, **kwargs)

        chamar.__name__ = nome
        return chamar


def assinados(c):
    return NS(compute=Assinado(c.compute, oci.core.ComputeClient),
              network=Assinado(c.network, oci.core.VirtualNetworkClient),
              storage=Assinado(c.storage, oci.core.BlockstorageClient),
              identity=Assinado(c.identity, oci.identity.IdentityClient))


def gateway(clientes, **o):
    cfg = p.Config(region="sa-saopaulo-1", tenancy=TENANCY, compartment=COMP, subnet="ocid1.subnet.oc1..s",
                   ssh_key="ssh-ed25519 AAAA", enabled=True, **o)
    return p.OciGateway(cfg, clients=assinados(clientes))


@unittest.skipIf(oci is None, "biblioteca oci não instalada")
class Leituras(unittest.TestCase):
    def test_regiao_principal_entre_varias_e_paginada(self):
        c = mundo()
        c.identity.list_region_subscriptions = pagina([[NS(region_name="us-ashburn-1", is_home_region=False)],
                                                       [NS(region_name="sa-saopaulo-1", is_home_region=True)]])
        self.assertEqual(gateway(c).home_region(), "sa-saopaulo-1")
        paginas = [chamada.kwargs.get("page") for chamada in c.identity.list_region_subscriptions.call_args_list]
        self.assertEqual(paginas, [None, "1"])

    def test_availability_domains_paginados(self):
        c = mundo()
        c.identity.list_availability_domains = pagina([[NS(name="AD-1")], [NS(name="AD-2")]])
        self.assertEqual(gateway(c).availability_domains(), ["AD-1", "AD-2"])
        self.assertEqual(c.identity.list_availability_domains.call_args_list[0].args, (COMP,))

    def test_find_instances_por_nome_ou_tag_e_so_estados_vivos(self):
        c = mundo({COMP: [[inst("a", "gw2-a1", "RUNNING", tags={"notificado": "sim"}),
                           inst("b", "renomeada", "STOPPED", tags={p.TAG_KEY: p.TAG_VALUE})],
                          [inst("c", "gw2-a1", "TERMINATED"), inst("d", "outra", "RUNNING"),
                           inst("e", "gw2-a1", "MOVING"), inst("f", "gw2-a1", "TERMINATING")]]})
        achadas = gateway(c).find_instances("gw2-a1")
        self.assertEqual([i["id"] for i in achadas], ["a", "b", "e"])
        self.assertEqual(achadas[0], {"id": "a", "name": "gw2-a1", "state": "RUNNING", "ad": "AD-1",
                                      "shape": p.SHAPE, "ocpus": 2, "memory": 12, "tags": {"notificado": "sim"}})

    def test_consumo_a1_soma_compartimentos_inclusive_parada_e_ignora_outros_shapes(self):
        c = mundo({COMP: [[inst("a", "x", "RUNNING", ocpus=1, mem=6)]],
                   FILHO: [[inst("b", "y", "STOPPED", ocpus=1, mem=6),
                            inst("c", "micro", "RUNNING", shape="VM.Standard.E2.1.Micro", ocpus=1, mem=1),
                            inst("d", "morta", "TERMINATED", ocpus=2, mem=12)]]})
        self.assertEqual(gateway(c).a1_usage(), (2, 12))

    def test_consumo_a1_sem_shape_config_assume_o_pior(self):
        c = mundo({COMP: [[inst("a", "x", "RUNNING", ocpus=None)]]})
        self.assertEqual(gateway(c).a1_usage(), (p.MAX_OCPUS, p.MAX_MEMORY_GB))

    def test_inventario_pede_todos_os_compartimentos_e_so_ignora_os_apagados(self):
        c = mundo()
        c.identity.list_compartments = pagina([[NS(id=COMP, lifecycle_state="ACTIVE"),
                                               NS(id=FILHO, lifecycle_state="ACTIVE"),
                                               NS(id="saindo", lifecycle_state="DELETING"),
                                               NS(id="velho", lifecycle_state="DELETED")]])
        self.assertEqual(gateway(c)._compartments(), [TENANCY, COMP, FILHO, "saindo"])
        kwargs = c.identity.list_compartments.call_args.kwargs
        self.assertTrue(kwargs["compartment_id_in_subtree"])
        self.assertEqual(kwargs["access_level"], "ANY")

    def test_armazenamento_soma_boot_soltos_e_blocos_e_ignora_apagados(self):
        c = mundo()
        c.storage.list_boot_volumes = por_compartimento(
            {TENANCY: [[vol(47)]], FILHO: [[vol(50), vol(50, "TERMINATED")]]})
        c.storage.list_volumes = por_compartimento({COMP: [[vol(100)]], FILHO: [[vol(10, "TERMINATED")]]})
        self.assertEqual(gateway(c).storage_gb(), 47 + 50 + 100)
        self.assertEqual(c.storage.list_boot_volumes.call_args_list[0].kwargs,
                         {"availability_domain": "AD-1", "compartment_id": TENANCY})
        self.assertEqual(c.storage.list_volumes.call_args_list[0].kwargs, {"compartment_id": TENANCY})

    def test_consumo_em_compartimento_em_exclusao_conta(self):
        c = mundo({"saindo": [[inst("a", "x", "RUNNING", ocpus=1, mem=6)]]})
        c.identity.list_compartments = pagina([[NS(id="saindo", lifecycle_state="DELETING")]])
        c.storage.list_volumes = por_compartimento({"saindo": [[vol(180)]]})
        self.assertEqual((gateway(c).a1_usage(), gateway(c).storage_gb()), ((1, 6), 180))

    def test_volume_sem_tamanho_nao_conta_como_zero(self):
        c = mundo()
        c.storage.list_volumes = por_compartimento({COMP: [[vol(None)]]})
        with self.assertRaises(p.ApiError):
            gateway(c).storage_gb()

    def test_volume_apagado_sem_tamanho_e_ignorado(self):
        c = mundo()
        c.storage.list_volumes = por_compartimento({COMP: [[vol(None, "TERMINATED"), vol(50)]]})
        self.assertEqual(gateway(c).storage_gb(), 50)

    def test_consumo_ilegivel_ou_desconhecido_bloqueia_a_criacao(self):
        negado = oci.exceptions.ServiceError(404, "NotAuthorizedOrNotFound", {}, "x")
        for volumes in (por_compartimento({COMP: [[vol(None)]]}), listagem(mock.Mock(side_effect=negado))):
            c = mundo()
            c.storage.list_volumes = volumes
            gw = gateway(c)
            self.assertEqual(p.run(gw.cfg, gw, lambda k, t: None, state=EstadoFalso(), sleep=lambda s: None),
                             p.EXIT_CRITICAL)
            c.compute.launch_instance.assert_not_called()

    def test_imagem_e_lida_antes_do_pedido_e_nao_de_novo_dentro_dele(self):
        c = mundo()
        gw = gateway(c)
        gw.preflight()
        c.compute.list_images.side_effect = oci.exceptions.ConnectTimeout(Exception("t"))
        c.compute.launch_instance.return_value = r(inst("novo", "gw2-a1", "PROVISIONING"))
        self.assertEqual(gw.launch("AD-1", 2, 12, "t")["id"], "novo")

    def test_imagem_ubuntu_24_04_aarch64_mais_nova(self):
        c = mundo()
        c.compute.list_images.return_value = r([NS(id="x86", display_name="Canonical-Ubuntu-24.04-2026.11.01-0"),
                                               NS(id="arm-nova", display_name="Canonical-Ubuntu-24.04-aarch64-2026.11.01-0"),
                                               NS(id="arm-velha", display_name="Canonical-Ubuntu-24.04-aarch64-2026.10.01-0")])
        self.assertEqual(gateway(c).image_id(), "arm-nova")
        kwargs = c.compute.list_images.call_args.kwargs
        self.assertEqual((kwargs["operating_system"], kwargs["operating_system_version"], kwargs["shape"],
                          kwargs["sort_order"]), ("Canonical Ubuntu", "24.04", p.SHAPE, "DESC"))

    def test_sem_imagem_arm_e_erro_de_configuracao(self):
        c = mundo()
        c.compute.list_images.return_value = r([NS(id="x86", display_name="Canonical-Ubuntu-24.04-2026.11.01-0")])
        with self.assertRaises(p.ApiError) as ctx:
            gateway(c).image_id()
        self.assertEqual(p.classify(ctx.exception), p.CONFIG)


@unittest.skipIf(oci is None, "biblioteca oci não instalada")
class PreVerificacao(unittest.TestCase):
    def test_conta_certa_nao_tem_problemas(self):
        self.assertEqual(gateway(mundo()).preflight(), [])

    def test_sub_rede_privada_e_problema(self):
        c = mundo()
        c.network.get_subnet.return_value = r(NS(lifecycle_state="AVAILABLE", prohibit_public_ip_on_vnic=True))
        self.assertTrue(any("sub-rede" in t for t in gateway(c).preflight()))

    def test_shape_incompativel_com_a_imagem_e_problema(self):
        c = mundo()
        c.compute.list_shapes = pagina([[NS(shape="VM.Standard.E2.1.Micro")]])
        self.assertTrue(any("shape" in t for t in gateway(c).preflight()))

    def test_compartimento_inacessivel_e_problema(self):
        c = mundo()
        c.identity.get_compartment.side_effect = oci.exceptions.ServiceError(404, "NotAuthorizedOrNotFound", {}, "x")
        self.assertTrue(any(t.startswith("compartimento: 404") for t in gateway(c).preflight()))


@unittest.skipIf(oci is None, "biblioteca oci não instalada")
class Escritas(unittest.TestCase):
    def test_launch_monta_os_detalhes_certos(self):
        c = mundo()
        c.compute.launch_instance.return_value = r(inst("novo", "gw2-a1", "PROVISIONING", ocpus=2, mem=12))
        saida = gateway(c).launch("AD-1", 2, 12, "token123")
        detalhes = c.compute.launch_instance.call_args.args[0]
        self.assertEqual(c.compute.launch_instance.call_args.kwargs, {"opc_retry_token": "token123"})
        self.assertEqual((detalhes.shape, detalhes.availability_domain, detalhes.compartment_id,
                          detalhes.display_name), (p.SHAPE, "AD-1", COMP, "gw2-a1"))
        self.assertEqual((detalhes.shape_config.ocpus, detalhes.shape_config.memory_in_gbs), (2, 12))
        self.assertEqual((detalhes.source_details.image_id, detalhes.source_details.boot_volume_size_in_gbs),
                         (IMG, p.BOOT_VOLUME_GB))
        self.assertTrue(detalhes.create_vnic_details.assign_public_ip)
        self.assertEqual(detalhes.create_vnic_details.subnet_id, "ocid1.subnet.oc1..s")
        self.assertEqual(detalhes.metadata, {"ssh_authorized_keys": "ssh-ed25519 AAAA"})
        self.assertEqual(detalhes.freeform_tags, {p.TAG_KEY: p.TAG_VALUE})
        self.assertEqual((saida["id"], saida["state"]), ("novo", "PROVISIONING"))

    def test_mark_notified_junta_a_tag_nova_as_existentes(self):
        c = mundo()
        c.compute.get_instance.return_value = r(inst("a", "gw2-a1", "RUNNING", tags={p.TAG_KEY: p.TAG_VALUE}))
        gateway(c).mark_notified("a")
        detalhes = c.compute.update_instance.call_args.args[1]
        self.assertEqual(detalhes.freeform_tags, {p.TAG_KEY: p.TAG_VALUE, "notificado": "sim"})

    def test_dry_run_bloqueia_escritas_no_proprio_gateway(self):
        c = mundo()
        gw = gateway(c, dry_run=True)
        with self.assertRaises(RuntimeError):
            gw.launch("AD-1", 2, 12, "t")
        with self.assertRaises(RuntimeError):
            gw.mark_notified("a")
        c.compute.launch_instance.assert_not_called()
        c.compute.update_instance.assert_not_called()

    def test_dry_run_completo_nao_escreve_nada_mesmo_com_instancia_rodando_sem_tag(self):
        c = mundo({COMP: [[inst("a", "gw2-a1", "RUNNING", tags={p.TAG_KEY: p.TAG_VALUE})]]})
        cfg = p.Config(region="sa-saopaulo-1", tenancy=TENANCY, compartment=COMP, subnet="s",
                       ssh_key="ssh-ed25519 AAAA", dry_run=True)
        avisos = []
        codigo = p.run(cfg, p.OciGateway(cfg, clients=assinados(c)), lambda k, t: avisos.append(k), state=EstadoFalso(), sleep=lambda s: None)
        self.assertEqual((codigo, avisos), (p.EXIT_OK, []))
        c.compute.launch_instance.assert_not_called()
        c.compute.update_instance.assert_not_called()

    def test_dry_run_sem_instancia_le_tudo_e_nao_cria(self):
        c = mundo()
        cfg = p.Config(region="sa-saopaulo-1", tenancy=TENANCY, compartment=COMP, subnet="s",
                       ssh_key="ssh-ed25519 AAAA", dry_run=True)
        self.assertEqual(p.run(cfg, p.OciGateway(cfg, clients=assinados(c)), lambda k, t: None, state=EstadoFalso(), sleep=lambda s: None),
                         p.EXIT_OK)
        c.compute.launch_instance.assert_not_called()

    def test_execucao_real_sem_capacidade_pede_uma_vez_com_token(self):
        c = mundo()
        c.compute.launch_instance.side_effect = oci.exceptions.ServiceError(
            500, "InternalError", {}, "Out of host capacity.")
        gw = gateway(c)
        self.assertEqual(p.run(gw.cfg, gw, lambda k, t: None, state=EstadoFalso(), sleep=lambda s: None), p.EXIT_OK)
        self.assertEqual(c.compute.launch_instance.call_count, 1)
        self.assertEqual(len(c.compute.launch_instance.call_args.kwargs["opc_retry_token"]), 40)


@unittest.skipIf(oci is None, "biblioteca oci não instalada")
class ConversaoDeExcecoes(unittest.TestCase):
    def chamar(self, excecao):
        c = mundo()
        c.compute.get_instance.side_effect = excecao
        return gateway(c).get_instance("a")

    def test_service_error_vira_api_error_classificavel(self):
        casos = [(oci.exceptions.ServiceError(401, "NotAuthenticated", {}, "x"), p.AUTH),
                 (oci.exceptions.ServiceError(404, "NotAuthorizedOrNotFound", {}, "x"), p.PERMISSION),
                 (oci.exceptions.ServiceError(429, "TooManyRequests", {}, "x"), p.RATE),
                 (oci.exceptions.ServiceError(500, "InternalError", {}, "Out of host capacity"), p.CAPACITY),
                 (oci.exceptions.ServiceError(409, "InvalidatedRetryToken", {}, "x"), p.INCONCLUSIVE)]
        for excecao, esperado in casos:
            with self.assertRaises(p.ApiError) as ctx:
                self.chamar(excecao)
            self.assertEqual(p.classify(ctx.exception), esperado)

    def test_rede_e_timeout_viram_network_error(self):
        import urllib3
        for excecao in (oci.exceptions.ConnectTimeout(Exception("t")), oci.exceptions.RequestException(Exception("r")),
                        urllib3.exceptions.ReadTimeoutError(None, "u", "lento"), TimeoutError("lento"),
                        ConnectionResetError("reset"), __import__("socket").gaierror("dns")):
            with self.assertRaises(p.NetworkError):
                self.chamar(excecao)

    def test_erro_local_nao_vira_rede(self):
        with self.assertRaises(PermissionError):
            self.chamar(PermissionError("sem permissão no arquivo"))

    def test_erro_de_cliente_do_sdk_vira_configuracao(self):
        with self.assertRaises(p.ApiError) as ctx:
            self.chamar(oci.exceptions.InvalidConfig("chave ruim"))
        self.assertEqual(p.classify(ctx.exception), p.CONFIG)


if __name__ == "__main__":
    unittest.main()
