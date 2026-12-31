# -*- coding: utf-8 -*-
"""Teste local do patch Freya na nuvem do Orion Ampliador 4K.

Sobe um serviço falso em 127.0.0.1 (porta livre) e confere:
sucesso nas 3 ações, erro amigável e desligado sem rede.
Não acessa a internet nem o serviço central de verdade.

Rodar:  python3 teste_freya_nuvem_ampliador.py
"""

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import freya_nuvem_ampliador as freya


class ServicoFalso(BaseHTTPRequestHandler):
    pedidos = []          # corpos recebidos, para conferir o formato
    modo = "sucesso"      # "sucesso" | "erro" | "lixo"

    def log_message(self, *args):
        pass

    def do_POST(self):
        corpo = self.rfile.read(int(self.headers.get("content-length", 0)))
        ServicoFalso.pedidos.append({
            "caminho": self.path,
            "content_type": self.headers.get("content-type", ""),
            "autorizacao": self.headers.get("authorization"),
            "corpo": json.loads(corpo.decode("utf-8")),
        })
        if ServicoFalso.modo == "erro":
            status, dados = 503, {"ok": False, "codigo": "lotado",
                                  "mensagem": "A Freya gratuita atingiu o "
                                              "limite de hoje. Tente amanhã."}
            bruto = json.dumps(dados).encode("utf-8")
        elif ServicoFalso.modo == "lixo":
            status, bruto = 200, b"isto nao e json"
        else:
            status = 200
            bruto = json.dumps(
                {"ok": True, "resposta": "Conselho de teste da Freya."}
            ).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(bruto)))
        self.end_headers()
        self.wfile.write(bruto)


class TesteFreyaNuvemAmpliador(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.servidor = ThreadingHTTPServer(("127.0.0.1", 0), ServicoFalso)
        cls.thread = threading.Thread(target=cls.servidor.serve_forever,
                                      daemon=True)
        cls.thread.start()
        cls.url_original = freya.FREYA_NUVEM_URL
        porta = cls.servidor.server_address[1]
        freya.FREYA_NUVEM_URL = f"http://127.0.0.1:{porta}/freya"

    @classmethod
    def tearDownClass(cls):
        freya.FREYA_NUVEM_URL = cls.url_original
        cls.servidor.shutdown()
        cls.servidor.server_close()

    def setUp(self):
        ServicoFalso.pedidos = []
        ServicoFalso.modo = "sucesso"

    def test_sucesso_nas_tres_acoes(self):
        casos = [
            (freya.explicar_relatorio,
             freya.texto_contagens(10, 2, 1, 0, 13), "explicar-relatorio"),
            (freya.conselho_ampliador,
             "Quero wallpaper 16:9; fotos de 1024x768; lote de 40.",
             "conselho-ampliador"),
            (freya.explicar_erro_ampliador,
             "Erro do motor: Vulkan device lost", "explicar-erro-ampliador"),
        ]
        for funcao, texto, acao in casos:
            with self.subTest(acao=acao):
                resposta = funcao(texto, ligado=True,
                                  instalacao="inst-teste-1234")
                self.assertEqual(resposta, "Conselho de teste da Freya.")
                pedido = ServicoFalso.pedidos[-1]
                self.assertEqual(pedido["caminho"], "/freya")
                self.assertIn("application/json", pedido["content_type"])
                self.assertIsNone(pedido["autorizacao"])  # sem chave
                self.assertEqual(pedido["corpo"], {
                    "app": "orion-ampliador-4k",
                    "acao": acao,
                    "texto": texto,
                    "instalacao": "inst-teste-1234",
                })

    def test_erro_amigavel_do_servico(self):
        ServicoFalso.modo = "erro"
        with self.assertRaises(freya.FreyaNuvemErro) as ctx:
            freya.conselho_ampliador("wallpaper", ligado=True,
                                     instalacao="inst-teste-1234")
        self.assertIn("limite de hoje", str(ctx.exception))

    def test_resposta_invalida_vira_erro_amigavel(self):
        ServicoFalso.modo = "lixo"
        with self.assertRaises(freya.FreyaNuvemErro) as ctx:
            freya.explicar_relatorio("relatório", ligado=True,
                                     instalacao="inst-teste-1234")
        self.assertIn("não respondeu agora", str(ctx.exception))
        self.assertIn("100% no seu PC", str(ctx.exception))

    def test_desligado_por_padrao_sem_rede(self):
        self.assertFalse(freya.CONSELHO_NUVEM_LIGADO_PADRAO)
        for funcao in (freya.explicar_relatorio, freya.conselho_ampliador,
                       freya.explicar_erro_ampliador):
            with self.assertRaises(freya.FreyaNuvemDesligada):
                funcao("qualquer texto")  # sem ligado=True: padrão desligado
            with self.assertRaises(freya.FreyaNuvemDesligada):
                funcao("qualquer texto", ligado=False)
        self.assertEqual(ServicoFalso.pedidos, [])  # zero rede

    def test_url_provisoria_nao_chama_rede(self):
        url_falsa = freya.FREYA_NUVEM_URL
        freya.FREYA_NUVEM_URL = \
            "https://orion-freya-nuvem.TROCAR.workers.dev/freya"
        try:
            with self.assertRaises(freya.FreyaNuvemErro) as ctx:
                freya.conselho_ampliador("wallpaper", ligado=True,
                                         instalacao="inst-teste-1234")
            self.assertIn("ainda não está disponível", str(ctx.exception))
        finally:
            freya.FREYA_NUVEM_URL = url_falsa
        self.assertEqual(ServicoFalso.pedidos, [])

    def test_foto_em_bytes_e_recusada(self):
        with self.assertRaises(freya.FreyaNuvemErro) as ctx:
            freya.explicar_relatorio(b"\xff\xd8\xff foto jpeg", ligado=True,
                                     instalacao="inst-teste-1234")
        self.assertIn("Foto não é enviada", str(ctx.exception))
        self.assertEqual(ServicoFalso.pedidos, [])

    def test_id_anonimo_persiste_e_aviso(self):
        with tempfile.TemporaryDirectory() as pasta:
            arquivo = Path(pasta) / "id.json"
            primeiro = freya.id_instalacao_anonimo(arquivo)
            segundo = freya.id_instalacao_anonimo(arquivo)
            self.assertEqual(primeiro, segundo)
            self.assertTrue(primeiro.startswith("inst-"))
            self.assertTrue(8 <= len(primeiro) <= 64)
        self.assertIn("fotos nunca saem", freya.AVISO_PRIVACIDADE)
        self.assertIn("desligado por padrão", freya.AVISO_PRIVACIDADE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
