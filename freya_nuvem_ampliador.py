# -*- coding: utf-8 -*-
"""Freya na nuvem — conselho opcional do Orion Ampliador 4K (patch, não aplicado).

Regras deste módulo, sem exceção:

- SÓ conselho em texto, opcional e DESLIGADO por padrão: nenhuma função
  chama a rede se quem chama não passar ``ligado=True`` explicitamente
  (o programa só faz isso depois de a pessoa ligar a opção e clicar).
- A foto NUNCA sobe: as funções aceitam apenas texto (``str``); bytes de
  imagem são recusados. O que pode ir, sob clique, é contagem, tamanho e
  relatório em texto — de preferência só as contagens, sem nome de arquivo.
- A ampliação continua 100% local (Real-ESRGAN/GFPGAN na GPU do cliente).
  A nuvem não amplia, não decide modelo e não toca no lote.
- Sem chave, sem conta, sem configuração para o cliente: o serviço central
  do Orion guarda as chaves no servidor. Aqui só vai um identificador
  anônimo de instalação, gerado no aparelho.

Somente biblioteca padrão do Python (urllib, json, uuid, pathlib).
"""

import json
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

# URL publicada do serviço (único lugar).
FREYA_NUVEM_URL = "https://orion-freya-nuvem.cmteduandrade.workers.dev/freya"

APP = "orion-ampliador-4k"
MAX_TEXTO = 12000  # mesmo teto do serviço central
TIMEOUT_PADRAO = 30  # segundos

# Desligado por padrão: o programa guarda esta opção na configuração dele
# (começando em False) e só passa ligado=True após a pessoa ligar e clicar.
CONSELHO_NUVEM_LIGADO_PADRAO = False

AVISO_PRIVACIDADE = (
    "Conselho da Freya na nuvem (opcional, desligado por padrão): "
    "suas fotos nunca saem do seu computador e a ampliação continua "
    "100% local. Só se você ligar esta opção e clicar em um botão de "
    "conselho é que um texto curto é enviado ao serviço do Orion — "
    "contagens do lote, tamanhos ou o texto do relatório/erro que você "
    "pedir para explicar. Nenhuma imagem é enviada, nada fica guardado "
    "no serviço e você não precisa de conta nem de chave. "
    "Desligando a opção, nada sai do seu PC."
)

_MENSAGEM_DESLIGADO = (
    "O conselho da Freya na nuvem está desligado. "
    "Ligue a opção e clique de novo se quiser pedir um conselho. "
    "A ampliação continua normal, 100% no seu PC."
)
_MENSAGEM_SEM_SERVICO = (
    "O conselho da Freya na nuvem ainda não está disponível nesta versão. "
    "A ampliação continua normal, 100% no seu PC."
)
_MENSAGEM_FALHA = (
    "A Freya na nuvem não respondeu agora. Tente de novo em instantes — "
    "a ampliação continua normal, 100% no seu PC."
)


class FreyaNuvemErro(Exception):
    """Erro já em português simples, pronto para mostrar ao cliente."""


class FreyaNuvemDesligada(FreyaNuvemErro):
    """Conselho desligado (padrão): nenhuma chamada de rede foi feita."""


def id_instalacao_anonimo(arquivo_id=None):
    """Identificador anônimo desta instalação, gerado uma vez no aparelho.

    Não identifica a pessoa, o PC nem as fotos; serve só para o serviço
    contar o limite gratuito por instalação. Fica em um JSON pequeno ao
    lado deste módulo (ou no caminho que o programa passar, de preferência
    junto da configuração dele). Se não der para gravar, usa um id
    temporário desta sessão — nunca quebra o programa por causa disso.
    """
    caminho = Path(arquivo_id) if arquivo_id else (
        Path(__file__).resolve().parent / "orion-freya-instalacao.json")
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        ident = dados.get("instalacao", "")
        if isinstance(ident, str) and 8 <= len(ident) <= 64:
            return ident
    except Exception:
        pass
    ident = "inst-" + str(uuid.uuid4())
    try:
        caminho.write_text(json.dumps({"instalacao": ident}), encoding="utf-8")
    except Exception:
        pass
    return ident


def texto_contagens(feitas, puladas, suspeitas, erros, total):
    """Texto de relatório só com contagens — sem nome de arquivo nenhum.

    É o formato preferido para pedir explicação do relatório: a Freya
    explica o resultado do lote sem receber nome nem caminho de foto.
    """
    return (
        f"Relatório do lote do Orion Ampliador 4K: {total} foto(s) no total, "
        f"{feitas} ampliada(s), {puladas} pulada(s) porque já estavam feitas, "
        f"{suspeitas} marcada(s) para revisão por possível distorção e "
        f"{erros} com erro."
    )


def _preparar_texto(texto):
    if isinstance(texto, (bytes, bytearray)):
        raise FreyaNuvemErro(
            "Foto não é enviada para a nuvem. "
            "O conselho da Freya recebe só texto (contagens, tamanhos, "
            "relatório ou erro).")
    if not isinstance(texto, str) or not texto.strip():
        raise FreyaNuvemErro("Não há texto para a Freya explicar ainda.")
    texto = texto.strip()
    if len(texto) > MAX_TEXTO:
        # Relatório grande: manda começo e fim, com o corte avisado.
        metade = (MAX_TEXTO - 60) // 2
        texto = (texto[:metade]
                 + "\n[... parte do meio cortada para caber no limite ...]\n"
                 + texto[-metade:])
    return texto


def _url_pronta():
    if "TROCAR" in FREYA_NUVEM_URL:
        raise FreyaNuvemErro(_MENSAGEM_SEM_SERVICO)
    partes = urllib.parse.urlsplit(FREYA_NUVEM_URL)
    local = partes.hostname in ("127.0.0.1", "localhost", "::1")
    if partes.scheme != "https" and not (local and partes.scheme == "http"):
        # Fora de teste local, só HTTPS: texto do cliente não viaja aberto.
        raise FreyaNuvemErro(_MENSAGEM_SEM_SERVICO)


def _pedir_conselho(acao, texto, ligado, instalacao, arquivo_id, timeout):
    if not ligado:
        raise FreyaNuvemDesligada(_MENSAGEM_DESLIGADO)
    texto = _preparar_texto(texto)
    _url_pronta()
    corpo = json.dumps({
        "app": APP,
        "acao": acao,
        "texto": texto,
        "instalacao": instalacao or id_instalacao_anonimo(arquivo_id),
    }, ensure_ascii=False).encode("utf-8")
    pedido = urllib.request.Request(
        FREYA_NUVEM_URL, data=corpo, method="POST",
        headers={"content-type": "application/json; charset=utf-8",
                 "user-agent": "Orion-Ampliador-4K Freya-nuvem"})
    try:
        with urllib.request.urlopen(pedido, timeout=timeout) as resposta:
            dados = json.loads(resposta.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        # O serviço responde erro já em português simples; aproveita.
        try:
            dados = json.loads(e.read().decode("utf-8"))
            mensagem = dados.get("mensagem")
        except Exception:
            mensagem = None
        raise FreyaNuvemErro(mensagem or _MENSAGEM_FALHA) from None
    except Exception:
        raise FreyaNuvemErro(_MENSAGEM_FALHA) from None
    if not isinstance(dados, dict) or not dados.get("ok") \
            or not str(dados.get("resposta", "")).strip():
        mensagem = dados.get("mensagem") if isinstance(dados, dict) else None
        raise FreyaNuvemErro(mensagem or _MENSAGEM_FALHA)
    return str(dados["resposta"]).strip()


def explicar_relatorio(texto, *, ligado=CONSELHO_NUVEM_LIGADO_PADRAO,
                       instalacao=None, arquivo_id=None,
                       timeout=TIMEOUT_PADRAO):
    """Explica o relatório do lote em português simples.

    ``texto``: de preferência ``texto_contagens(...)``; relatório em texto
    também serve, sob clique. Nunca a foto. Sem ``ligado=True``, não há rede.
    """
    return _pedir_conselho("explicar-relatorio", texto, ligado,
                           instalacao, arquivo_id, timeout)


def conselho_ampliador(texto, *, ligado=CONSELHO_NUVEM_LIGADO_PADRAO,
                       instalacao=None, arquivo_id=None,
                       timeout=TIMEOUT_PADRAO):
    """Conselho de resolução/formato pelo destino (wallpaper, imprimir...).

    ``texto``: objetivo e tamanhos/contagens em texto, ex.: "quero wallpaper
    16:9, fotos de 1024x768, lote de 40". Nunca a foto.
    """
    return _pedir_conselho("conselho-ampliador", texto, ligado,
                           instalacao, arquivo_id, timeout)


def explicar_erro_ampliador(texto, *, ligado=CONSELHO_NUVEM_LIGADO_PADRAO,
                            instalacao=None, arquivo_id=None,
                            timeout=TIMEOUT_PADRAO):
    """Traduz um erro de motor/GPU em passo a passo simples.

    ``texto``: só a mensagem de erro (sem caminho pessoal, se der para
    tirar). Nunca a foto.
    """
    return _pedir_conselho("explicar-erro-ampliador", texto, ligado,
                           instalacao, arquivo_id, timeout)
