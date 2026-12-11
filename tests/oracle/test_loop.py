"""Testes do loop.sh com um provision falso. Rodam sem rede, sem Docker e sem a biblioteca `oci`.

    python3 -m unittest discover -s tests/oracle -v
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

LOOP = Path(__file__).resolve().parents[2] / "scripts" / "oracle" / "loop.sh"
CHAVE = "chave-falsa\nlinha1\nlinha2\n"  # várias linhas, como uma chave de verdade; o loop só lê o texto


class Loop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.segredos = self.dir / "segredos"
        self.segredos.mkdir()
        self.registro = self.dir / "registro"
        self.stub = self.dir / "stub.sh"

    def segredo(self, nome, conteudo):
        (self.segredos / nome).write_text(conteudo)

    def todos_os_segredos(self):
        self.segredo("oci.env", "OCI_REGION=sa-saopaulo-1\nPROVISION_ENABLED=true\n")
        self.segredo("oci_api_key.pem", CHAVE)
        self.segredo("github.token", "token-falso")

    def provision(self, codigo):
        self.stub.write_text(f'#!/bin/sh\necho "$OCI_REGION|$GITHUB_TOKEN|$DISCORD_WEBHOOK|$OCI_PRIVATE_KEY" >> "{self.registro}"\n'
                             f"exit {codigo}\n")
        self.stub.chmod(0o755)

    def rodar(self, ciclos, espera_critico="0", **extras):
        env = {"PATH": os.environ["PATH"], "SEGREDOS": str(self.segredos), "PROVISION_CMD": str(self.stub), "INTERVALO": "0", "VARIACAO": "0",
               "ESPERA_CRITICO": espera_critico, "CICLOS": str(ciclos), **extras}
        return subprocess.run(["bash", str(LOOP)], env=env, capture_output=True, text=True, timeout=30)

    def tentativas(self):
        return self.registro.read_text().count("sa-saopaulo-1|") if self.registro.exists() else 0

    def test_repete_o_numero_de_ciclos_e_entrega_os_segredos_ao_provision(self):
        self.todos_os_segredos()
        self.segredo("discord.url", "https://exemplo.invalido/webhook")
        self.provision(0)
        resultado = self.rodar(3)
        self.assertEqual(resultado.returncode, 0)
        self.assertEqual(self.tentativas(), 3)
        for segredo in ("token-falso", "linha1", "exemplo.invalido"):
            self.assertNotIn(segredo, resultado.stdout + resultado.stderr)
        linha = self.registro.read_text().split("|", 3)
        self.assertEqual(linha[:3], ["sa-saopaulo-1", "token-falso", "https://exemplo.invalido/webhook"])
        self.assertIn("linha1\nlinha2", linha[3])

    def test_discord_e_opcional(self):
        self.todos_os_segredos()
        self.provision(0)
        self.rodar(1)
        self.assertIn("sa-saopaulo-1|token-falso||", self.registro.read_text())

    def test_falta_de_segredo_nao_chama_o_provision(self):
        self.todos_os_segredos()
        (self.segredos / "github.token").unlink()
        self.provision(0)
        resultado = self.rodar(2, espera_critico="1000")  # se esperasse o tempo do erro crítico, estouraria o timeout
        self.assertEqual(self.tentativas(), 0)
        self.assertIn("falta", resultado.stdout)
        self.assertNotIn("crítico", resultado.stdout)

    @unittest.skipIf(os.geteuid() == 0, "root lê qualquer arquivo")
    def test_segredo_sem_permissao_de_leitura_e_dito_como_tal(self):
        self.todos_os_segredos()
        (self.segredos / "github.token").chmod(0)
        self.provision(0)
        resultado = self.rodar(1, espera_critico="1000")
        self.assertEqual(self.tentativas(), 0)
        self.assertIn("sem permissão de leitura", resultado.stdout)

    def test_oci_env_e_lido_como_dado_sem_aspas_e_sem_executar(self):
        self.todos_os_segredos()
        self.segredo("oci.env", "OCI_REGION=sa-saopaulo-1\n# comentário\n\n"
                                "OCI_SSH_PUBLIC_KEY=ssh-ed25519 AAAA com espaço\n"
                                f"INSTANCE_NAME=a$b$(touch {self.dir}/executou)\n"
                                "PATH=/nada\nLD_PRELOAD=/nada.so\n")
        self.stub.write_text(f'#!/bin/sh\necho "$OCI_SSH_PUBLIC_KEY|$INSTANCE_NAME" >> "{self.registro}"\n')
        self.stub.chmod(0o755)
        resultado = self.rodar(1)
        self.assertEqual(self.registro.read_text().strip(),
                         f"ssh-ed25519 AAAA com espaço|a$b$(touch {self.dir}/executou)")
        self.assertFalse((self.dir / "executou").exists())
        self.assertIn("ignorada: PATH", resultado.stdout)
        self.assertIn("ignorada: LD_PRELOAD", resultado.stdout)
        self.assertNotIn("/nada", resultado.stdout)

    def test_dry_run_do_ambiente_nao_e_desfeito_pelo_oci_env(self):
        self.todos_os_segredos()
        self.segredo("oci.env", "OCI_REGION=sa-saopaulo-1\nDRY_RUN=false\n")
        self.stub.write_text(f'#!/bin/sh\necho "dry=$DRY_RUN" >> "{self.registro}"\n')
        self.stub.chmod(0o755)
        resultado = self.rodar(1, DRY_RUN="true")
        self.assertEqual(self.registro.read_text().strip(), "dry=true")
        self.assertIn("ignorada: DRY_RUN", resultado.stdout)

    def test_oci_env_com_final_de_linha_do_windows(self):
        self.todos_os_segredos()
        self.segredo("oci.env", "OCI_REGION=sa-saopaulo-1\r\nPROVISION_ENABLED=true\r\n")
        self.stub.write_text(f'#!/bin/sh\necho "$OCI_REGION|$PROVISION_ENABLED|" >> "{self.registro}"\n')
        self.stub.chmod(0o755)
        self.rodar(1)
        self.assertEqual(self.registro.read_text(), "sa-saopaulo-1|true|\n")

    def test_arquivos_proprios_mandam_na_chave_e_no_token(self):
        self.todos_os_segredos()
        self.segredo("oci.env", "OCI_REGION=sa-saopaulo-1\nOCI_PRIVATE_KEY=do-oci-env\nGITHUB_TOKEN=do-oci-env\n")
        self.stub.write_text(f'#!/bin/sh\necho "$GITHUB_TOKEN" >> "{self.registro}"\n'
                             f'echo "$OCI_PRIVATE_KEY" >> "{self.registro}"\n')
        self.stub.chmod(0o755)
        self.rodar(1)
        registro = self.registro.read_text()
        self.assertIn("token-falso", registro)
        self.assertIn("linha1", registro)
        self.assertNotIn("do-oci-env", registro)

    @unittest.skipIf(os.geteuid() == 0, "root lê qualquer arquivo")
    def test_discord_ilegivel_e_dito_como_tal(self):
        self.todos_os_segredos()
        self.segredo("discord.url", "https://exemplo.invalido/webhook")
        (self.segredos / "discord.url").chmod(0)
        self.provision(0)
        resultado = self.rodar(1)
        self.assertIn("sem permissão de leitura em", resultado.stdout)
        self.assertIn("discord.url", resultado.stdout)
        self.assertEqual(self.tentativas(), 1)

    def test_variavel_removida_do_oci_env_nao_sobra_no_ciclo_seguinte(self):
        self.todos_os_segredos()
        self.segredo("oci.env", "OCI_REGION=sa-saopaulo-1\nPROVISION_ENABLED=true\nOCI_AVAILABILITY_DOMAIN=velho\n")
        self.stub.write_text(f'#!/bin/sh\necho "extra=$OCI_AVAILABILITY_DOMAIN" >> "{self.registro}"\n'
                             f'printf "OCI_REGION=sa-saopaulo-1\\n" > "{self.segredos}/oci.env"\n')
        self.stub.chmod(0o755)
        self.rodar(2)
        self.assertEqual(self.registro.read_text().split(), ["extra=velho", "extra="])

    def test_erro_critico_espera_e_continua_tentando(self):
        self.todos_os_segredos()
        self.provision(1)
        resultado = self.rodar(2)
        self.assertEqual(self.tentativas(), 2)
        self.assertEqual(resultado.stdout.count("erro crítico"), 2)

    def test_erro_critico_anuncia_a_espera_de_6_horas(self):
        self.todos_os_segredos()
        self.provision(1)
        resultado = self.rodar(1, espera_critico="21600")
        self.assertIn("espero 360 min", resultado.stdout)

    def test_sem_vaga_e_resposta_inconclusiva_seguem_no_intervalo_normal(self):
        self.todos_os_segredos()
        for codigo in (0, 2):
            self.registro.unlink(missing_ok=True)
            self.provision(codigo)
            resultado = self.rodar(2)
            self.assertEqual(self.tentativas(), 2, codigo)
            self.assertNotIn("crítico", resultado.stdout)


if __name__ == "__main__":
    unittest.main()
