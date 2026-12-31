#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Orion Ampliador 4K — ampliação de imagens com IA, 100% local.
Código original nosso. Motores abertos baixados das fontes oficiais:
  - Real-ESRGAN (xinntao, BSD-3): anime + foto, via ncnn/Vulkan na GPU.
  - GFPGAN (TencentARC, Apache-2.0): restaurador de rosto opcional (PyTorch).
Sem telemetria. Suas fotos nunca saem do seu PC: a ampliação é 100%
local. Opcional e DESLIGADO por padrão, o "Conselho da Freya na nuvem"
(v1.4) só envia texto curto (contagens/relatório/erro) quando a pessoa
liga a opção e clica — nunca a foto, sem conta e sem chave.
"""
import argparse, csv, hashlib, json, math, os, platform, queue, re, shutil
import subprocess, sys, threading, time, urllib.request, warnings, zipfile
from pathlib import Path

VERSAO = "1.4"
APP_NOME = "Orion Ampliador 4K"
# No .exe (PyInstaller) os motores/config ficam ao lado do executavel,
# nao na pasta temporaria de extracao.
BASE = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent)
MOTORES = BASE / "motores"
MODELOS_PYTORCH = MOTORES / "modelos-pytorch"
CONFIG_ARQ = BASE / "orion-ampliador-config.json"
# Conselho da Freya na nuvem (v1.4): módulo ao lado do programa, só texto,
# desligado por padrão. Import protegido: se o módulo faltar ou falhar,
# o programa abre e amplia normalmente, só sem o conselho.
try:
    import freya_nuvem_ampliador as freya_nuvem
except Exception:
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import freya_nuvem_ampliador as freya_nuvem
    except Exception:
        freya_nuvem = None
AVISO_PRIVACIDADE_NUVEM = (
    freya_nuvem.AVISO_PRIVACIDADE if freya_nuvem is not None else
    "Conselho da Freya na nuvem (opcional, desligado por padrão): suas "
    "fotos nunca saem do seu computador e a ampliação continua 100% "
    "local. Só se você ligar esta opção e clicar em um botão de conselho "
    "é que um texto curto é enviado ao serviço do Orion. Nenhuma imagem "
    "é enviada e você não precisa de conta nem de chave.")
EXTENSOES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

# Subprocessos (motor ncnn, pip) nunca abrem janela de console propria.
SEM_JANELA = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

def esconder_console_windows():
    """Ao abrir a GUI com dois cliques, o Windows usa python.exe (console)
    em vez de pythonw.exe e deixa uma janela preta vazia atras do app.
    Se o console foi criado so para este processo (lista de processos
    anexados == 1), esconde e libera. Se foi aberto de um terminal
    (shell tambem anexado), nao mexe: o terminal e do usuario.
    So e chamado no caminho GUI sem argumentos; a CLI (--ajuda etc.)
    continua imprimindo normalmente."""
    if os.name != "nt":
        return
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return  # pythonw / .exe --windowed: ja nao ha console
        pids = (ctypes.c_ulong * 4)()
        anexados = kernel32.GetConsoleProcessList(pids, 4)
        if anexados != 1:
            return  # aberto de um terminal: nao esconder o terminal
        user32.ShowWindow(hwnd, 0)  # SW_HIDE
        kernel32.FreeConsole()
        # Sem console, print() quebraria: manda stdout/stderr pro nada.
        try:
            devnull = open(os.devnull, "w", encoding="utf-8", errors="ignore")
            sys.stdout = devnull
            sys.stderr = devnull
        except Exception:
            pass
    except Exception:
        pass

# Fontes oficiais (verificadas em 27/12/2026)
URL_NCNN = {
    "Windows": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-windows.zip",
    "Linux":   "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-ubuntu.zip",
    "Darwin":  "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-macos.zip",
}
DOWNLOADS_MODELOS = [
    # (url, destino, sha256 conhecido ou None, descricao)
    ("https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth",
     MODELOS_PYTORCH / "realesr-general-x4v3.pth",
     "8dc7edb9ac80ccdc30c3a5dca6616509367f05fbc184ad95b731f05bece96292",
     "Real-ESRGAN foto (realesr-general-x4v3)"),
    ("https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-wdn-x4v3.pth",
     MODELOS_PYTORCH / "realesr-general-wdn-x4v3.pth", None,
     "Real-ESRGAN foto sem redução de ruído (wdn)"),
    ("https://github.com/TencentARC/GFPGAN/releases/download/v1.3.0/GFPGANv1.4.pth",
     MODELOS_PYTORCH / "GFPGANv1.4.pth",
     "e2cd4703ab14f4d01fd1383a8a8b266f9a5833dacee8e6a79d3bf21a1b6be5ad",
     "GFPGAN v1.4 restaurador de rosto"),
]

RESOLUCOES = {  # nome -> lado maior (None = relativo/personalizado)
    "Full HD (1920)": 1920, "2K / QHD (2560)": 2560, "4K (3840)": 3840,
    "8K (7680)": 7680, "2x o tamanho original": "2x",
    "4x o tamanho original": "4x", "Personalizado (lado maior)": "custom",
}
ORIENTACOES = ["Original (manter proporção)", "Paisagem 16:9", "Retrato 9:16"]
PREENCHIMENTOS = ["Fundo desfocado (não corta nada)",
                  "Corte central (preenche cortando bordas)",
                  "Bordas estendidas (estica as bordas)"]
MODELOS_UI = ["Automático (detecta sozinho)", "Anime / desenho", "Foto real"]

# ---------------- importação: pasta toda / arquivos ----------------
def formatar_tamanho(n):
    for unidade in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unidade == "TB":
            return f"{n:.0f} {unidade}" if unidade == "B" else f"{n:.1f} {unidade}"
        n /= 1024.0

def importar_entradas(entradas):
    """Varre pasta(s) inteira(s) com subpastas + arquivos soltos, sem limite.
    Retorna dict com itens [(origem, relativo)], contagens e tamanho total.
    Ignora qualquer arquivo que não seja imagem suportada e duplicados."""
    itens, vistos, subpastas = [], set(), set()
    pastas = [Path(e) for e in entradas if Path(e).is_dir()]
    varias_pastas = len(pastas) > 1
    for entrada in entradas:
        p = Path(entrada)
        if p.is_file() and p.suffix.lower() in EXTENSOES:
            chave = str(p.resolve())
            if chave not in vistos:
                vistos.add(chave); itens.append((p, Path(p.name)))
        elif p.is_dir():
            for arq in sorted(p.rglob("*")):
                if arq.is_file() and arq.suffix.lower() in EXTENSOES:
                    chave = str(arq.resolve())
                    if chave in vistos:
                        continue
                    vistos.add(chave)
                    rel = arq.relative_to(p)
                    if varias_pastas:  # evita choque de nomes entre pastas
                        rel = Path(p.name) / rel
                    itens.append((arq, rel))
                    bruto = arq.relative_to(p)
                    if bruto.parent != Path("."):
                        subpastas.add((str(p), str(bruto.parent)))
    tamanho = 0
    for origem, _ in itens:
        try: tamanho += origem.stat().st_size
        except OSError: pass
    return {"itens": itens, "quantidade": len(itens),
            "subpastas": len(subpastas), "tamanho": tamanho,
            "tamanho_texto": formatar_tamanho(tamanho)}

def pillow():
    try:
        from PIL import Image, ImageFilter, ImageEnhance
    except Exception:
        return None
    # As fotos do Daniel chegam a ~122 milhoes de pixels: acima do limite
    # padrao do Pillow (89M), que disparava DecompressionBombWarning no
    # terminal. Subimos o limite para 300M (ainda barra absurdos) e
    # silenciamos so esse aviso; erros reais continuam aparecendo.
    if not getattr(Image, "_orion_limite_ajustado", False):
        Image.MAX_IMAGE_PIXELS = 300_000_000
        warnings.filterwarnings("ignore", category=Image.DecompressionBombWarning)
        Image._orion_limite_ajustado = True
    return Image, ImageFilter, ImageEnhance

def pixels(im):
    """Pixels da imagem sem o DeprecationWarning do getdata (Pillow novo
    usa get_flattened_data; versoes antigas so tem getdata)."""
    fn = getattr(im, "get_flattened_data", None) or im.getdata
    return list(fn())

def garantir_pillow(log=lambda m: None):
    if pillow():
        return True
    log("Instalando Pillow (biblioteca de imagem, pequena)...")
    try:
        subprocess.run([sys.executable, "-m", "pip", "install", "--user", "Pillow"],
                       check=True, capture_output=True, text=True, timeout=600,
                       creationflags=SEM_JANELA)
    except Exception as e:
        log(f"Não consegui instalar o Pillow: {e}")
        return False
    return pillow() is not None

def sha256_arquivo(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()

def baixar(url, destino, log, progresso=None):
    """Baixa com progresso: progresso(fracao_0_a_1_ou_None, bytes_feitos, bytes_total)."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(destino.suffix + ".baixando")
    req = urllib.request.Request(url, headers={"User-Agent": "OrionAmpliador4K"})
    ultimo_aviso = -1
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        feito = 0
        while True:
            bloco = r.read(1 << 18)
            if not bloco:
                break
            f.write(bloco); feito += len(bloco)
            if progresso:
                progresso((feito / total) if total else None, feito, total)
            elif total:  # linha de comando: avisa de 10% em 10% para não parecer travado
                pct = int(feito * 100 / total)
                if pct >= ultimo_aviso + 10:
                    ultimo_aviso = pct
                    log(f"   ... {pct}% ({formatar_tamanho(feito)} de {formatar_tamanho(total)})")
    tmp.replace(destino)
    return destino

def caminho_motor():
    falso = os.environ.get("ORION_MOTOR")
    if falso:
        return Path(falso)
    nome = "realesrgan-ncnn-vulkan.exe" if platform.system() == "Windows" else "realesrgan-ncnn-vulkan"
    for cand in (MOTORES / nome, MOTORES / "realesrgan-ncnn-vulkan" / nome):
        if cand.exists():
            return cand
    achados = list(MOTORES.rglob(nome)) if MOTORES.exists() else []
    return achados[0] if achados else MOTORES / nome

def motores_prontos():
    """Motor principal (ncnn) presente — é o que a ampliação usa."""
    if os.environ.get("ORION_MOTOR"):
        return True
    m = caminho_motor()
    return m.exists() and (m.parent / "models" / "realesrgan-x4plus-anime.bin").exists()

def todos_motores_instalados():
    """TODOS os motores: ncnn (anime+foto) + os 3 modelos .pth."""
    if not motores_prontos():
        return False
    if os.environ.get("ORION_MOTOR"):
        return True
    return all(d.exists() and d.stat().st_size > 100000
               for _, d, _, _ in DOWNLOADS_MODELOS)

def instalar_motores(log, progresso=None):
    """Baixa motor ncnn (anime+foto) e modelos PyTorch (general-x4v3 + GFPGAN).

    progresso(etapa, total_etapas, descricao, fracao, feito, total_bytes)
    é chamado durante cada download. Ao final, confere tudo e só então
    anuncia a conclusão; se algo faltar/falhar, levanta erro dizendo qual.
    Retorna True quando TODOS estão instalados."""
    MOTORES.mkdir(parents=True, exist_ok=True)
    total_etapas = 1 + len(DOWNLOADS_MODELOS)

    def avisar(etapa, descricao, fracao, feito=0, total=0):
        if progresso:
            progresso(etapa, total_etapas, descricao, fracao, feito, total)

    # --- Motor 1: ncnn/Vulkan (anime + foto) ---
    descricao = "Real-ESRGAN ncnn/Vulkan (anime + foto)"
    log(f"Motor 1 de {total_etapas}: {descricao}")
    avisar(1, descricao, 0.0)
    try:
        if motores_prontos() and not os.environ.get("ORION_MOTOR"):
            log("Já tenho: motor ncnn e modelos anime/foto.")
        elif not os.environ.get("ORION_MOTOR"):
            sistema = platform.system()
            url = URL_NCNN.get(sistema)
            if not url:
                raise RuntimeError(f"Sistema {sistema} sem motor oficial.")
            log(f"Baixando motor Real-ESRGAN ncnn/Vulkan ({sistema}, ~45 MB) do GitHub oficial...")
            zip_path = MOTORES / "realesrgan-ncnn-vulkan.zip"
            baixar(url, zip_path, log,
                   lambda fr, fe, to: avisar(1, descricao, fr, fe, to))
            log("Extraindo motor e modelos anime/foto...")
            with zipfile.ZipFile(zip_path) as z:
                z.extractall(MOTORES)
            zip_path.unlink(missing_ok=True)
            m = caminho_motor()
            if sistema != "Windows" and m.exists():
                m.chmod(0o755)
            if not motores_prontos():
                raise RuntimeError("extraí o pacote, mas o motor/modelos não apareceram na pasta motores.")
            log("Motor instalado: modelos realesrgan-x4plus-anime (anime) e realesrgan-x4plus (foto).")
    except Exception as e:
        raise RuntimeError(f"Falhou no motor 1 de {total_etapas} ({descricao}): {e}") from e
    avisar(1, descricao, 1.0)

    # --- Motores 2..N: modelos .pth ---
    for i, (url, destino, hash_esperado, descricao) in enumerate(DOWNLOADS_MODELOS, start=2):
        log(f"Motor {i} de {total_etapas}: {descricao}")
        avisar(i, descricao, 0.0)
        try:
            if destino.exists() and destino.stat().st_size > 100000:
                log(f"Já tenho: {descricao}")
            else:
                log(f"Baixando {descricao}...")
                baixar(url, destino, log,
                       lambda fr, fe, to, i=i, d=descricao: avisar(i, d, fr, fe, to))
                if hash_esperado:
                    real = sha256_arquivo(destino)
                    if real != hash_esperado:
                        destino.unlink(missing_ok=True)
                        raise RuntimeError(f"Hash não confere em {descricao}. Download descartado.")
                    log(f"Integridade conferida (SHA-256 OK): {descricao}")
        except Exception as e:
            raise RuntimeError(f"Falhou no motor {i} de {total_etapas} ({descricao}): {e}") from e
        avisar(i, descricao, 1.0)

    # --- Conferência final: só anuncia conclusão se estiver TUDO aqui ---
    faltando = [d for _, destino, _, d in DOWNLOADS_MODELOS
                if not (destino.exists() and destino.stat().st_size > 100000)]
    if not motores_prontos():
        faltando.insert(0, "Real-ESRGAN ncnn/Vulkan (anime + foto)")
    if faltando:
        raise RuntimeError("Instalação incompleta, faltou: " + "; ".join(faltando))
    log("=" * 62)
    log("✅ TODOS OS MOTORES BAIXADOS E INSTALADOS — pronto para ampliar!")
    log("A partir daqui funciona offline. Clique em AMPLIAR LOTE.")
    log("=" * 62)
    return True

def instalar_gfpgan_pytorch(log):
    """Opcional e pesado: PyTorch + gfpgan. Só roda se Daniel pedir."""
    log("Instalando PyTorch + GFPGAN (download grande, pode passar de 2 GB)...")
    cmds = [[sys.executable, "-m", "pip", "install", "--user", "torch", "torchvision",
             "--index-url", "https://download.pytorch.org/whl/cu121"],
            [sys.executable, "-m", "pip", "install", "--user", "gfpgan", "basicsr", "facexlib"]]
    for c in cmds:
        p = subprocess.Popen(c, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, creationflags=SEM_JANELA)
        for linha in p.stdout:
            log(linha.rstrip()[-160:])
        if p.wait() != 0:
            raise RuntimeError("Falha na instalação do GFPGAN. O app principal continua funcionando sem ele.")
    log("GFPGAN instalado.")

# ---------------- detecção automática anime x foto ----------------
def detectar_tipo(caminho):
    """Heurística local: cores chapadas + bordas fortes + poucas cores = anime.
    Retorna ('anime'|'foto', pontuacao 0..1, detalhes)."""
    pil = pillow()
    if not pil:
        return "anime", 0.5, "sem Pillow, assumindo anime (maioria das suas fotos)"
    Image, _, _ = pil
    try:
        im = Image.open(caminho).convert("RGB")
    except Exception as e:
        return "foto", 0.0, f"não consegui analisar ({e})"
    im.thumbnail((320, 320))
    w, h = im.size
    px = pixels(im)
    n = len(px)
    # 1) cores quantizadas únicas (anime tem poucas; foto tem milhares)
    quant = {(r >> 3, g >> 3, b >> 3) for r, g, b in px}
    razao_cores = min(len(quant) / 6000.0, 1.0)
    # 2) áreas chapadas: vizinho quase idêntico
    chapado = total_viz = 0
    for y in range(h):
        base = y * w
        for x in range(w - 1):
            a, b = px[base + x], px[base + x + 1]
            total_viz += 1
            if abs(a[0]-b[0]) + abs(a[1]-b[1]) + abs(a[2]-b[2]) < 6:
                chapado += 1
    razao_chapado = chapado / max(total_viz, 1)
    # 3) saturação média
    sat = 0.0
    for r, g, b in px[::7]:
        mx, mn = max(r, g, b), min(r, g, b)
        sat += (mx - mn) / mx if mx else 0
    sat /= max(len(px[::7]), 1)
    # pontuação: chapado alto + poucas cores => anime
    pontos = 0.55 * razao_chapado + 0.35 * (1 - razao_cores) + 0.10 * min(sat * 1.6, 1)
    tipo = "anime" if pontos >= 0.42 else "foto"
    return tipo, round(pontos, 3), (f"chapado={razao_chapado:.2f} cores={razao_cores:.2f} "
                                    f"saturação={sat:.2f} pontos={pontos:.2f}")


# ---------------- Freya: modo automático ----------------
def estimar_ruido(caminho):
    """Ruído/compressão estimado 0..1: variação fina entre vizinhos numa
    miniatura em cinza, descontando bordas fortes (detalhe de verdade)."""
    pil = pillow()
    if not pil:
        return 0.0
    Image, _, _ = pil
    try:
        im = Image.open(caminho).convert("L")
    except Exception:
        return 0.0
    im.thumbnail((256, 256))
    w, h = im.size
    px = pixels(im)
    # Ruído = MUITOS vizinhos com diferença fina/média espalhados pela
    # foto inteira. Anime chapado tem pouquíssimos (só nas bordas).
    ruidosos = total = 0
    for y in range(h):
        base = y * w
        for x in range(w - 1):
            d = abs(px[base + x] - px[base + x + 1])
            total += 1
            if 4 <= d <= 60:
                ruidosos += 1
    if not total:
        return 0.0
    return round(min((ruidosos / total) / 0.55, 1.0), 3)

def decidir_freya(caminho, cfg):
    """A Freya analisa a foto e decide tudo, foto a foto.
    Retorna dict com as escolhas + motivos legíveis para tela/log."""
    pil = pillow()
    Image = pil[0] if pil else None
    w = h = 0
    if Image:
        try:
            with Image.open(caminho) as im0:
                w, h = im0.size
        except Exception:
            pass
    tipo, pontos, detalhes = detectar_tipo(caminho)
    ruido = estimar_ruido(caminho)
    lado = max(w, h)
    motivos = []
    # modelo
    modelo = "Anime / desenho" if tipo == "anime" else "Foto real"
    motivos.append(f"{'anime/desenho' if tipo=='anime' else 'foto real'} "
                   f"(confiança {pontos:.2f})")
    # orientação pela proporção real (nunca corta: fundo desfocado)
    razao = (w / h) if h else 1.0
    if razao >= 1.20:
        orientacao = ORIENTACOES[1]  # Paisagem 16:9
    elif razao <= 0.83:
        orientacao = ORIENTACOES[2]  # Retrato 9:16
    else:
        orientacao = ORIENTACOES[0]  # Original
    motivos.append(f"proporção {w}x{h} -> {orientacao.split(' (')[0]}")
    preenchimento = PREENCHIMENTOS[0]
    # resolução: 4K é o ponto certo; foto pequena e ruidosa vai a 2K
    # para a IA não inventar artefato; já grande não precisa de IA.
    if lado >= 3840:
        resolucao, custom = "Personalizado (lado maior)", lado
        orientacao = ORIENTACOES[0]
        motivos.append("já é grande: mantém tamanho e proporção, sem IA")
    elif tipo == "foto" and lado < 800 and ruido >= 0.45:
        resolucao, custom = "2K / QHD (2560)", 2560
        motivos.append("foto pequena e ruidosa: 2K para não inventar artefato")
    else:
        resolucao, custom = "4K (3840)", 3840
        motivos.append("alvo 4K")
    # ajustes finos
    denoise = ruido >= 0.45
    nitidez = 1.30 if tipo == "anime" else (1.15 if ruido < 0.45 else 1.05)
    cor = 1.08 if tipo == "anime" else 1.04
    contraste = 1.05
    if denoise:
        motivos.append(f"ruído {ruido:.2f}: limpeza antes da IA")
    motivos.append(f"nitidez x{nitidez:.2f}, cor x{cor:.2f}")
    gfpgan = bool(cfg.get("gfpgan")) and tipo == "foto"
    return {"tipo": tipo, "pontos": pontos, "detalhes": detalhes,
            "ruido": ruido, "largura": w, "altura": h,
            "modelo": modelo, "resolucao": resolucao, "custom": custom,
            "orientacao": orientacao, "preenchimento": preenchimento,
            "gfpgan": gfpgan, "denoise": denoise, "nitidez": nitidez,
            "cor": cor, "contraste": contraste, "motivos": motivos}

def texto_decisao_freya(nome, d):
    return (f"Freya decidiu em {nome}: " + "; ".join(d["motivos"]) +
            f" | {d['resolucao']} • {d['orientacao']} • {d['modelo']}")

# ---------------- tamanho final / enquadramento ----------------
def tamanho_final(w, h, resolucao, custom, orientacao):
    """Retorna (largura, altura) exatas de saída."""
    valor = RESOLUCOES[resolucao]
    if valor == "2x":
        lado = max(w, h) * 2
    elif valor == "4x":
        lado = max(w, h) * 4
    elif valor == "custom":
        lado = max(64, int(custom))
    else:
        lado = int(valor)
    if orientacao.startswith("Paisagem"):
        return lado, round(lado * 9 / 16)
    if orientacao.startswith("Retrato"):
        return round(lado * 9 / 16), lado
    escala = lado / max(w, h)
    return max(1, round(w * escala)), max(1, round(h * escala))

def enquadrar(im, alvo_w, alvo_h, preenchimento):
    Image, ImageFilter, ImageEnhance = pillow()
    if im.size == (alvo_w, alvo_h):
        return im
    if preenchimento.startswith("Corte"):
        escala = max(alvo_w / im.width, alvo_h / im.height)
        novo = im.resize((round(im.width * escala), round(im.height * escala)), Image.LANCZOS)
        x = (novo.width - alvo_w) // 2; y = (novo.height - alvo_h) // 2
        return novo.crop((x, y, x + alvo_w, y + alvo_h))
    if preenchimento.startswith("Bordas"):
        escala = min(alvo_w / im.width, alvo_h / im.height)
        novo = im.resize((round(im.width * escala), round(im.height * escala)), Image.LANCZOS)
        tela = Image.new("RGB", (alvo_w, alvo_h))
        # estica as bordas: fundo = imagem esticada ao alvo, frente centralizada
        tela.paste(im.resize((alvo_w, alvo_h), Image.BILINEAR), (0, 0))
        tela.paste(novo, ((alvo_w - novo.width) // 2, (alvo_h - novo.height) // 2))
        return tela
    # Fundo desfocado (padrão)
    escala_fundo = max(alvo_w / im.width, alvo_h / im.height)
    fundo = im.resize((round(im.width * escala_fundo), round(im.height * escala_fundo)), Image.LANCZOS)
    x = (fundo.width - alvo_w) // 2; y = (fundo.height - alvo_h) // 2
    fundo = fundo.crop((x, y, x + alvo_w, y + alvo_h))
    fundo = fundo.filter(ImageFilter.GaussianBlur(radius=max(8, alvo_w // 60)))
    fundo = ImageEnhance.Brightness(fundo).enhance(0.72)
    escala = min(alvo_w / im.width, alvo_h / im.height)
    frente = im.resize((round(im.width * escala), round(im.height * escala)), Image.LANCZOS)
    fundo.paste(frente, ((alvo_w - frente.width) // 2, (alvo_h - frente.height) // 2))
    return fundo

def conferir(original, resultado):
    """Reduz o resultado ao tamanho do original e compara. Retorna (dif_media, ssim)."""
    Image, _, _ = pillow()
    a = Image.open(original).convert("L"); a.thumbnail((256, 256))
    b_img = resultado if hasattr(resultado, "convert") else Image.open(resultado)
    b = b_img.convert("L").resize(a.size, Image.LANCZOS)
    pa, pb = pixels(a), pixels(b)
    n = len(pa)
    dif = sum(abs(x - y) for x, y in zip(pa, pb)) / n
    ma, mb = sum(pa) / n, sum(pb) / n
    va = sum((x - ma) ** 2 for x in pa) / n
    vb = sum((y - mb) ** 2 for y in pb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(pa, pb)) / n
    c1, c2 = 6.5, 58.5
    ssim = ((2 * ma * mb + c1) * (2 * cov + c2)) / ((ma**2 + mb**2 + c1) * (va + vb + c2))
    return round(dif, 2), round(ssim, 4)

# ---------------- processamento ----------------
class Processador:
    def __init__(self, cfg, log, progresso=None):
        self.cfg = cfg; self.log = log; self.progresso = progresso or (lambda *a: None)
        self.pausado = threading.Event(); self.pausado.set()  # set = rodando
        self.cancelar = threading.Event()
        self.ultimo_erro = ""  # só a mensagem, sem nome/caminho de foto

    def assinatura(self):
        c = self.cfg
        base = "|".join(str(c[k]) for k in ("resolucao", "custom", "orientacao",
                        "preenchimento", "modelo", "formato", "gfpgan"))
        # Freya desligada = assinatura antiga (lote anterior retoma igual);
        # ligada muda a saída foto a foto, então entra na assinatura.
        return base + "|freya" if c.get("freya") else base

    def coletar(self, entradas):
        """entradas: lista de pastas (inteiras, recursivo) e/ou arquivos.
        Retorna [(origem, relativo)], sem limite e sem duplicados."""
        return importar_entradas(entradas)["itens"]

    def rodar_lote(self, entradas, saida):
        saida = Path(saida); saida.mkdir(parents=True, exist_ok=True)
        estado_arq = saida / ".orion-estado.json"
        estado = {}
        if estado_arq.exists():
            try: estado = json.loads(estado_arq.read_text(encoding="utf-8"))
            except Exception: estado = {}
        itens = self.coletar(entradas)
        total = len(itens)
        self.log(f"Fila montada: {total} imagem(ns), sem limite. Saída em {saida}")
        feitas = puladas = suspeitas = erros = 0
        relatorio = saida / "relatorio-revisao.csv"
        for i, (origem, relativo) in enumerate(itens, 1):
            if self.cancelar.is_set():
                self.log("Cancelado por você. O que já foi feito está salvo; retoma depois.")
                break
            self.pausado.wait()
            ext = ".png" if self.cfg["formato"] == "PNG" else ".jpg"
            destino = saida / relativo.with_suffix(ext)
            chave = str(relativo)
            marca = f"{origem.stat().st_size}:{int(origem.stat().st_mtime)}:{self.assinatura()}"
            if estado.get(chave) == marca and destino.exists():
                puladas += 1
                self.progresso(i, total, f"pulando (já feita) {relativo}")
                continue
            try:
                info = self.processar_uma(origem, destino)
                feitas += 1
                estado[chave] = marca
                estado_arq.write_text(json.dumps(estado, ensure_ascii=False), encoding="utf-8")
                if info["suspeita"]:
                    suspeitas += 1
                    novo = not relatorio.exists()
                    with open(relatorio, "a", newline="", encoding="utf-8") as f:
                        wcsv = csv.writer(f, delimiter=";")
                        if novo: wcsv.writerow(["arquivo", "detectado", "diferenca_media", "ssim", "motivo"])
                        wcsv.writerow([str(relativo), info["tipo"], info["dif"], info["ssim"],
                                       "mudou muito do original, revisar"])
                    self.log(f"  ⚠ marcada para revisão: {relativo} (dif={info['dif']} ssim={info['ssim']})")
            except Exception as e:
                erros += 1
                self.ultimo_erro = str(e)
                self.log(f"  ✗ erro em {relativo}: {e}")
            self.progresso(i, total, str(relativo))
        self.log(f"Fim: {feitas} ampliada(s), {puladas} pulada(s) (já feitas), "
                 f"{suspeitas} para revisar, {erros} erro(s), de {total}.")
        return {"feitas": feitas, "puladas": puladas, "suspeitas": suspeitas,
                "erros": erros, "total": total,
                "ultimo_erro": self.ultimo_erro}

    def processar_uma(self, origem, destino):
        pil = pillow()
        if not pil:
            raise RuntimeError("Pillow não instalado (necessário para tamanho exato).")
        Image, _, _ = pil
        destino.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(origem) as im0:
            w, h = im0.size
        cfg = dict(self.cfg)
        decisao = None
        if cfg.get("freya"):
            decisao = decidir_freya(origem, cfg)
            cfg.update(resolucao=decisao["resolucao"], custom=decisao["custom"],
                       orientacao=decisao["orientacao"],
                       preenchimento=decisao["preenchimento"],
                       modelo=decisao["modelo"], gfpgan=decisao["gfpgan"])
            self.log(texto_decisao_freya(origem.name, decisao))
        # modelo: automático detecta sozinho, foto a foto
        if decisao is not None:
            tipo = decisao["tipo"]
        elif cfg["modelo"].startswith("Automático"):
            tipo, pontos, detalhes = detectar_tipo(origem)
            self.log(f"Detectado: {origem.name} -> {'ANIME/desenho' if tipo=='anime' else 'FOTO real'} ({detalhes})")
        elif cfg["modelo"].startswith("Anime"):
            tipo = "anime"
        else:
            tipo = "foto"
        modelo_ncnn = "realesrgan-x4plus-anime" if tipo == "anime" else "realesrgan-x4plus"
        alvo_w, alvo_h = tamanho_final(w, h, cfg["resolucao"], cfg["custom"],
                                       cfg["orientacao"])
        tmp = destino.with_suffix(".tmp.png")
        entrada_ia = origem
        tmp_in = destino.with_suffix(".tmp-in.png")
        if decisao is not None and decisao["denoise"]:
            _, ImageFilter, _ = pil
            Image.open(origem).convert("RGB").filter(
                ImageFilter.MedianFilter(3)).save(tmp_in, "PNG")
            entrada_ia = tmp_in
        precisa_ia = max(w, h) < max(alvo_w, alvo_h)
        if precisa_ia:
            motor = caminho_motor()
            if not motor.exists():
                raise RuntimeError("Motor não instalado. Clique em 'Instalar motores' primeiro.")
            cmd = [str(motor), "-i", str(entrada_ia), "-o", str(tmp), "-n", modelo_ncnn,
                   "-s", "4", "-t", "256", "-f", "png"]
            if str(motor).endswith(".py"):
                cmd = [sys.executable] + cmd
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600,
                               cwd=str(motor.parent), creationflags=SEM_JANELA)
            if r.returncode != 0 or not tmp.exists():
                raise RuntimeError(f"motor falhou: {(r.stderr or r.stdout)[-300:]}")
            base = Image.open(tmp).convert("RGB")
        else:
            self.log(f"  {origem.name} já é grande ({w}x{h}); só ajustando enquadramento.")
            base = Image.open(entrada_ia).convert("RGB")
        if cfg.get("gfpgan") and tipo == "foto":
            base = self.aplicar_gfpgan(base, origem.name)
        # tamanho exato + orientação/preenchimento (IA já rodou antes)
        if cfg["orientacao"].startswith("Original"):
            final = base.resize((alvo_w, alvo_h), Image.LANCZOS)
        else:
            final = enquadrar(base, alvo_w, alvo_h, cfg["preenchimento"])
        if decisao is not None:
            _, _, ImageEnhance = pil
            final = ImageEnhance.Sharpness(final).enhance(decisao["nitidez"])
            final = ImageEnhance.Color(final).enhance(decisao["cor"])
            final = ImageEnhance.Contrast(final).enhance(decisao["contraste"])
        if destino.suffix.lower() == ".jpg":
            final.save(destino, "JPEG", quality=97, subsampling=0)
        else:
            final.save(destino, "PNG", optimize=True)
        tmp.unlink(missing_ok=True); tmp_in.unlink(missing_ok=True)
        # confere a ampliação em si (antes do enquadramento mudar a proporção)
        dif, ssim = conferir(origem, base)
        suspeita = ssim < 0.55 or dif > 28
        self.log(f"  ✓ {origem.name} {w}x{h} -> {alvo_w}x{alvo_h} [{tipo}] dif={dif} ssim={ssim}")
        return {"tipo": tipo, "freya": decisao, "dif": dif, "ssim": ssim, "suspeita": suspeita,
                "tamanho": (alvo_w, alvo_h)}

    def aplicar_gfpgan(self, imagem, nome):
        try:
            import torch  # noqa
            from gfpgan import GFPGANer
        except Exception:
            self.log(f"  GFPGAN ligado mas não instalado; pulando rosto em {nome}. "
                     "Use o botão 'Instalar GFPGAN (opcional)'.")
            return imagem
        import numpy as np, cv2
        modelo = MODELOS_PYTORCH / "GFPGANv1.4.pth"
        restorer = GFPGANer(model_path=str(modelo), upscale=1, arch="clean",
                            channel_multiplier=2, bg_upsampler=None)
        bgr = cv2.cvtColor(np.array(imagem), cv2.COLOR_RGB2BGR)
        _, _, restaurada = restorer.enhance(bgr, has_aligned=False,
                                            only_center_face=False, paste_back=True)
        self.log(f"  GFPGAN aplicado no rosto de {nome}.")
        return pillow()[0].fromarray(cv2.cvtColor(restaurada, cv2.COLOR_BGR2RGB))

def config_padrao():
    return {"resolucao": "4K (3840)", "custom": 3840,
            "orientacao": ORIENTACOES[0], "preenchimento": PREENCHIMENTOS[0],
            "modelo": MODELOS_UI[0], "formato": "JPG", "gfpgan": False,
            "entrada": "", "saida": "", "tema": "Neon Espacial Orion", "freya": True,
            "freya_nuvem_conselho": False}

def carregar_config():
    cfg = config_padrao()
    if CONFIG_ARQ.exists():
        try: cfg.update(json.loads(CONFIG_ARQ.read_text(encoding="utf-8")))
        except Exception: pass
    return cfg

def salvar_config(cfg):
    try: CONFIG_ARQ.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception: pass

# ---------------- interface gráfica ----------------
# Logo oficial: Emblema Orion 3 (anel com planetas), escolhido pelo
# Daniel. Embutido em base64 (64x64): o app continua arquivo unico,
# sem imagem externa. Exibido em tamanho padrao de logo de app.
LOGO_B64 = ("""iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAIAAAAlC+aJAAAmBElEQVR42j2aabTlV3Hdq845/+nO
9755fj28nltSS2q1kITUAgQYkBmCwTY4sXGcxDZZDhmIsZNgx2RYxo6HBBnHMTaQYLCxBQI7CDFI
SGq1hlZLPb9+3f3m+c73/sdzTlU+KMmXWqs+1pe9au/fRiGKSJEsHMHiYaGk4wjheEr50slLt6BU
IKXDhoDIRWLWqTW6GxqdWpsRgxDoKCRAFIQokQWxYEBkwQzMjACEwFKQ54NyBVvQKesUrGUiMCmZ
TAAAIAExWGZmIEBGIYAFAAAQkwFkYCRgQCZmG1+l7jUCHyW4Q6c+fvQDv1Wzocgi32MlBGUiS8ii
ZNdjFCbwyJVeIKtosNdJlZ91IpNpAhYAKcmCNK5iBYIIM43GCgCwlphICCFcBAQhkC0wMTCRZQZE
JimVksIY46AAQQZZKOkpF1FFJrbaCAvMzMCMiCiEECAIlb8a5y8+9eutc59Tsnz/Xe/77GT7D5/8
n78NmY41ul5uoDCxvrNJk7N2cBrmboc9M/ymu8yR4bE0lu/55X6h6JaLhWfOWr9Ylfqhgc5TG6PM
SqGDKBBQgkAUDCzAAiAAIgMCMJAFYmRiMkAIsqxmm3RLQ5+FtcwMUJS+Kz03l9vor1iME6u10dZm
jqvcUlX3umnazQX47g99Kvix3/v+rfPKHXh4sH/1r//bJxs9GHHldsZSJJ0mhEaL1LGbmzwwyzUr
VrpULW7src0dP7ry54/7b38YtZ/1MhA0H6qwz0qAZRbMEoUBlCwYgYwEBiEIEBmAAQmQAYiJActq
psHNlgkRhWZhWBMYI5Mc4k1ziUCEAHmVKrCMdofAj12ZxmHcAbB/8fl/9p5feZtTe1g5qLr17Yxk
TqAnJCDmPS9QMnXzacpQGoCrF5U1UPDESIH2VYLbj1aCpwwoQjfvCZD+5Z7MK+mAcIQjUUmQQEKC
YovFscxy1tsOHAmWmYAZgIAz1lV3ODYQU7fglCy7ihFBaeqGuJOpLKBaoZh87P72j03EwyZtb8of
ruGXtqPXQ+tKN7NsKG7WNz3PVQwslAKijGTHIAAF6ADKMdA/Xbs+dKjylfDw+fV1VbqalUo6V2rs
hLJQpJi8kJxiyfVzbpQI9hQ7LgQu+xKUYiUFRMbceTpZa7fN39U86zILYtBoCa1iAu2TTYbEvj41
LfcVuAoDBwLBmGZROU9/+p/pzbUOXOpBW+52Sbflz+Xqf9x3L6YwoggFWUaBoAAEIirlSidIQCjU
/SzNa/hIZffX99jg1OpHJpMf/5Mj19c3guHFbHIkOvOKLJSdVl8/cG/x+SsyYuRCjgo++B7kXMoj
OQ5IYd3h4eaek92rZ8JqHvPhPgOZBkRUMXYJwOWxEnAEbUblUEmg17NbArEqxhu69a9+wX3zB/ZG
P7ilygCJmCvRk8zriXi7Z3fI7WryiJHBWlaIClAooSwZz/ElFGLqH3CiYeSOcaAhhsYWPzgOn3x9
dGj+Wu75c1L5qjaSuXlFXgB5T5XKbk70K0Ua1JABQNHzKR/1ecM9sjwqk0G9uTjLsBrU3HHRr4ik
mhEkIAfk3kxGa/byhBxzRd4SbIiXO7ic6nCqLN93um6v3FCtNSFcMOxZHg6wG8tm15lF5yxZyQjA
CKwQCCUUnHyLUgnWCsmWUbprhl9fw4fyFlLNHVPo9SqvbsqNXeEVBbpVdDF2XK/mZQWZ5AWAnOhM
31kLDjhyRAq/+NrF5Y3FS7ld/92j0X+6cTl9qHrowUOO4VJoO1f7zVdz/lKqbHEAp3u45QpBpCbx
pMFOD8J9M0npylkWXWQXt0ku0bm63AbZj3BHY1FJgQJRADACKGCDFhksMUqyBFFeuZuU25LZs6ud
QgzOduGvLpaGG0ue8IU/wFaUIBcIn1SgUj/Iyan7/KmHx3HEafQ7q1sbiy8ubG9uK07+6MPVV5bT
zbj2j+7e+uzzl75Rbw8P1fYfPTrw8PjQI4jb1+jZIp8tZP1CIApNsaVsadg91Idred7x2ilECvoU
bfDLde8aOb3QrvSohDKRORAaUYFEEqAYhDE20imAExIUvJIPnGr1dHfiiF+5tg6Ly8MdW8p7QQ6L
SOCg75LLqcoHat+jg7Nvm+nJ7NVLlxe/d7nXaYJQuUIOlfzxSVN67cIfz3xi1/W++MKn7/PjZ83I
xsb6jWvXhZClam3/kcMDD+1x7w4qL/q9Z+MBM01old437dfnxs6ce1UUe3YndTbQWU9wZ4dXW8pl
OeCV16QkQCUUIKAAhYjWUmYzBg7UAFmMCBxWKavXwnEHnQBkTrjSOoHIAZEyOQSYeaC05+0DLeTv
PPd0fXlRSDE4PDIzO132AxuGC8uLly9fP6/Sfzf0eK4Xh13U2+3SnLdnYh94aqfV3q1vv/D09z0n
VxmbGp+bC6Y872k7u/LQFm/linx8X+fCzaECR/VY1juw1bKdTFqAAAW7+ZumpxABUEjJBEoIAYgK
HSk9osSRDqBywRXkuMgl12rtOaQC9BEkGqeUVyc+Nnvq/bd/+/FvPffS+XKluvfgwYFSIepErcRc
S6LVuWPhbneE7rzV2/3s+Ytpyr+3PXx1YLodDN48+Oba5ZcmvOL+STcdn9zY2d1Zvb69dL08Mn7g
UVtcQPXUZHv3+BNff4A9GlC93vbFZgokVV5BTmAlX3hS97eyxJOSgZGBiBQzArOjfIUSUSAIB13J
UqEjrIiinC99lz1f5nJQiso7937iyOE7D371S395Y3Vles++aiGfxckr11dvBsON2ii97V01h0YX
zqcLKy/4E//wGcgjnKsNH5FxscqNmYMLM8cvXbtQvXl5qr04VcjV9h9YXlttrN+61Iubx+oj7xyv
PHNqfff9W7CAztqhWn7C7emorQBbkv4m3rmednwUqbWeQmssAioGwQzGJgJyiEKAI0EgAJKVMp/3
ChiKQOVMJr3p8C2/fLJcGfzc5/64nabl8oDOstcX6jdyE73Ju0cxflO4NPi1T2dri704urqzOxo0
Tz1yIt5d2rgx3173pmx/8Oqr/thUMnZo4cDdF8Nj12+dn63Pl3zf6mIUt6796Cn51vfTe19Iv6EK
caFv4Oy2o5yAIdIY73AnRV0WIiFGRERBhsEKBUIRMSI6EgAlAgBKCVKActFxSElA1Apy7f0fONzc
6X3hC18sj09KxJs3b0Wdzvrek8NT03duP1/rrXS78WLIKl8pjkxOObW3Hym9a8p2173DJefx9SoF
QTsT2Y3l8tLNuwZ/FI4cXNhz+lrGpZf+Msj5nl8Ax7v05NdOvecnZ352tvtVSlvFAoaphgzdFNOS
8GNhUyZADcwMiATILIOhd01Pj6xd/Zsoc1zhCKHQcd1MIQZW46AqOdYDL33oEyeDYuHP/vyx4dsP
58rFnbX13e2tRn3zvj3lo70r/fW1pa5qi0plaHxm0Es69fV22nv9pef33/e0e3jpB2dXZK0kdL4Y
2GCordVmKzSbN+e6l4a5s76+aQmVoKm9ewjSlUvni1MzlRnoXs80mWLRzbQByBgtIRGAFWyBPKUn
Dn5wfW1DICIDCGaBQoFQRjkxGlAHMNrvpJlVwHb63eOFkeGv//X/Gjl0522Vv1/qvE3K2tTEyAce
PCqaGy8t7NjB/bcdnh2D3b1u/cb8lcWddGaoAk4hFvmGKOxo3FO22x3d2tnZJ3dHRPOhE7NQnX1t
PettLj+wvzA+VN5z4nSF3jURvz/j4IdP/I/F+EblJCNzPw0ZYgaFIN/wAxIQAd/40gWiAGYS/3+R
LjoKHQdFj53U8ftZUrxdTNw18zdf/VI3jc2qn35zef3JC8Usd2ycz1+51dT8wKmT02UajRehsabW
b/7EXHDHcMim1RjdO/Ktrw3+r//qTs0oV5wY7b9juuWtLXG/PmQuT7nNI4MyieH15fbhMeGm1fmF
b0J/t6BuRz9YvvxyNNwtTkubiTsKyR6PgHzBSqLwpYeMiAggAECBQOUqREeAEKDQWqETx/W3MO9F
+aESTJ2efeX5M72oNzY6fvP1i0E6ZiY3pmvLz780f3Ru9NC+sVcWl3bX1ka4vejuadpo/craSG16
Fw+MYblXu41kPEAlnUWori5urJxLHSgMr222ljfrEsSj+72dtvruueVD0383OnZ4PezsrL9YGam0
4/7KrYt7992mNtVaeDzELQENB6SxitgqVACIiMCgmCwTIFuBQljSpaoZm5ULGz45OYCJN+XWdndv
zl8anZyKEw356Eb+m4eGvBevNR69rVocqD5/pTNScmaO7bs+f9X3xURurpQ+HDj5B7LevpmQc/W8
5+5stFr12q341E58RyW/qdVio5PcNTuqRw4+8dILd44HHzvuf+HC1uweb2drN+MuUz5fHt7aXq4F
B2oThfZS2pU04MQZpjEpAVqARHSslCiEQhAAiCiQhbBggrwZHi1f3XbIKQ/YsATnzp4p5AOtzdbm
Rr5QOzQqX7mwcN/RcZlzH3ty7VCZgPIXN6JRTx70j1d17e6pzaOTV7tYb1tp3aqj0IqbB4ZvfIiy
1fbIE9cOnquPyuoLrgzXFm9Exntigd424983ps9srp44MHZxvdTv95QXsBCL69eODNwtvDCXuR3r
ZWg9NDELwUKiQlexAMVgEVCilKDQ9XObdW/tOU/VPOZgn7u2vUNZpMqFZn036Uezo+Xl5eVBH6cL
4szNaPbYoaYsLF85c9/IuIwOHwi6jzxw69VO+usvtXRl+scf+dD46MH177svn7t4jZ6A6Ppbj+t/
cM/Lb7lZ+fz1Y2d3rq/Ljeqpd4w2V15eXjpZKY6ZrZXtxnhlcGElCzsN1893wpV6vL9Wy/NmnHFO
cMaSFUgJQgIgECMqkIoBBKMCKUA40pcyEFrlApmU7M7SmpcLTLvZP/0eXRmkb//Rtc3sw6cKz91o
qU5zIs8bInd8737VOHZvaf6hNzV+8yX44UJ7pDz0bx/92HsfeXdp3F05K/XVI12fXpN/8pvf33xs
cvIzBzqf4md+/eKDQ1ND7Z1LftRal+JGz80LtdbK7gx68oM/T92efOHb7EC9c2us8EAkQwd8yx6z
VSgVOJIEMBGzQPTZsEQEBmQUICSDw44zDO04TvodYDCWmne/fyhw243dubHy0lIyv5nsOENr9Xi4
0x7snXho8ML+Qzsf+ZZeqkdzk9X79z3AP9p383eCW39gF19ON1UnMGNTfHzPsFeM1//x8/bzydB7
x16ExnCy1VvcTePUZNTbtQDS3Wz1Kij6dz9iBbjS7etNY4wXOIpcIQQiCkbxhpIyC6kEKCUQBDsM
LBgRBYJ0kFPfNpotFALSKJk8pkNv/Idf2krcaqlyPE+zIxVnYk+HZdmeGmxev2t84xMvksdR6cix
nb3Hd1+Nvnvm+t9+rf2Dz4qXL9G22G2Ja6zjTm3aue3EsULvG5t6csi+xTnDetJxYWxs2A9k31iB
0E5x5NVvUdfJhuckcYrxTnjLK/jMhCyRkRmBSbJAgcQkhKeYCEAgIAIAsyAlHaGDOOq3AUEAR35+
+MLfORtLscxv9aPr2p3mDva35vxysJu878iV37xSSsKeMz59Zd8J7NRXO/NNdf1W4cxqvhOrLHYu
pN7SJszbMFnoydbIvrli+lur+UnVcVpRQVWjsNOnoDQ0OOlrYKKwWbr8XOQNKbbCwW6yiwKUJEku
ghAoBUpmkgIlkpK+K9QbuRMiSMGIJDGnDWuTRZnOROCF1+cPbpzbjtjLFYY9e72FaCEXbeflgw+W
r25p+/xG6+BkfqE0JZ57Bhv1RdGNes81cwuXoycJ0szdymArzjUevfOuWi577nqyWNeH56j8c/cc
fbz+zR91b5+zX//M4Mq2t/N981dXo6e3o4Hlp+c7jpdkfQt5bGWU5pxclqYIAgEEIwhEQ4JBUWqZ
AYEA35hMaNnjfhR3wu6D9xzYaWcFVSmG3SsRFQegHWtHqVSo7abFdHO9vPpn2y7nyz056KwuDaVh
qaCO3T9z/erW65uX3vfw6AMPj/3d1y/1yPmT/3L/kal5gG6/Th//bJl2Vn/i/hfuHB/+/mvadLIZ
ejnswyuXC60Wa+uNyjYMDvkDQ9UAnn15bdpJPdAMxIyMyMCShEQUgpXt9ZElIgpAiWg1IMnFxmpt
Kn3sVx58i71xuS0/98rydr/d7sezw6BJxtqQwQ+/d/+p4znPe2jzhe1Xv72Z5Rs/+OzQ3JETzPXA
M/XOnn/4L9N33V//2V/oxLeid94fHBn8Rut7aRyq8ZP6cz9f+e3Pq8657r657Fc/MvrYn0RZ1y0Y
/spydo18XyXNRueh22qfOl1w15f/rKoen7/cj4ckB2RAuMzICMIaZmYlTcYMAATMiTWDtVxhJDxx
AP/lg5Pd64v/8cWd9w713+PA70TO3XcePnzsxI+eO9/vb3/5P5x4732roLYB4aceLk5X1NeeWD5c
3DU7m7KXGN0cnsPf/YXc6/PGvLp9ouwdq7aXHnd+6rfVespf/bhz3zvbj54o2FBCI/vFe3ZeOes1
N1OnA9cyrzY+OhZE9a3mI35v6bz8owvBL87Zh+9b+YNL66GZbm3ltpvMKFAINmgyIf3qO8Ynh5vX
vmkZDh3k0QPyYLXxsZn0O9+99UuzP39m349de+7129x6Uiq98+jU0q2Nswtbn/yp2j95ZEFfWP72
F7PV1/W+ocZ9+5PXrsrOSvHSWfy1397+yjfN2w/RYCHyE1Flq9dgpMSf/bL4iw3VBScP9M5DRA1Z
ZdttqjLoI6NYjTnZpP9+Tc2UC/dURSmfyY32Y/L0d3/l9554bndm8dI7a+ZG2NSFTrlgwsQFyIaO
vm9tbU1JBUoqRGEJGhu91tLNZdLnnvFGPVu7o9UueqbXFzXBjc5X/vqV+0bwrhJ89ITmxfp//7L7
8TPGB/mU5z7wYPIP3lQ9Mdd/9kr6vcg9OFOGNLVXGr2YEcHvI6/AfN26uZplt5NtwBbqBngRPHeL
Oo7/gSMJhNDoygKZu83GU9cKQY4OD6puo46ry65nnluH765ku2la8BKhimwkO/YNjKCQGZgBWbDT
6JYGxOigqi/TejuhN/3N56uycAqbu1v4yk4Wu7mVZfWW49metBOuq8+dN6I2nST45OW1+28Xw53I
304PDRR++K+mjw/agXDrr74nzKQ9iRxuE5Z5bkJlGwYgPTWmsJm1VkRaITeWv3GG7s15o5hQojqk
/2LdgsPDoe0V1B31C5X/+muTInwlTh3h7xFH+/FEw7DFlvIsIDCjYCYAFkICkCcoMW4rOmTM5OXU
fq+Zjob1lhZf3yVfYJhldUikg7JOrUW7nSivPCSkG1uJa4AZRrtiTxKfjq8MrMw/9334+PMiDZk3
+Po6UoN/8Qh+7M30bx7N/8wU2Hn5xFXKQi6neLFpf+N5EA1Z1gKUE0q/pZPE8lObljOYjOpnt7qb
xi/Kk73krp5RjogFEoAEgUKgYgEgHEIGBkCQaCzRvtqIde3y9uaLsVUStqx3pOrnIh0Zam5bWuRq
IEaH8MriMrj00DDATdqpwx7FP7qAz6+4n7rHVj1o5xzTMWj5mytUdtxH9uk/neoC9mELfveq95XN
+Df3e0mInlBfXNZHrCw6kFkyDBUvcEvl6yFvxy1GaNrcAf82ocuMWoK1IFgAAbguuE6gjGFwfBbK
IjEgI0rgOAn8QqmUC2NLqlDyCiMMLY5XZnPQ6cHSrthTsL92b/CHt4J3jpr3qNbasnpywz7gwbUm
/9oqPTys7p2k/7SX3UiBl9u20UcvmE+H3tE89CL6TlM8tpOUHfyxl3kjMo4sJRx/YjUC0BWhaoJS
YHHnI6wm+s98AV1vMHIGvUnf+p2sZ9GwIAIWgCAs5osKKGEVkHQAUxIEhIBC6FKAPeV6qOOCI0Qu
1wrTgVJOd/qXI/j9efjDg+IjTveDB1MvTmBH/s413AgQeo5IAIF/dZ7/cdPfSaMnIvsXWfJqIhL2
f3neSMe3zCBV4Iu2daLM5oSWjr8nj7t9oxmlcNMsKeed5vBt+X5TSZEKG+CIBRsnIQIzkEYyyEqw
scxKKrCpRAmIBEBIBq1G0pkqcRC4hY7uZ0noRvW+LJSc3CYljPKP10la+PiEHN/Ql7L8lxr0B414
f06ePgvzRio//2xon+lbF8aGxZynaoMqK7qqrhc3huKc5zvt7SQ276oefqec/3yj5EM/NsH+amUn
STYjgYzjY9O7/gi+9DhJxdp47DmA2gKAQWSLZNBKJNZA3Y5iUJzGxJqAiFkDu5gyctohN5DIjmXw
sh6WalYOVfyw3Y9Kxfzv78R/vqPLDLuUZaDvkfJ85N6ANO9J13NnxbECjI3wPVVzRLLfL9/cSM9V
kXbC8160HSdmwj/w0bHtL95UDaFallyrw54NbEIJD1d9nHuLzhJ/dxGEB0lWlIOQkWAvFl0jLAkD
YAnYEFubCAawOmaTMjIDAFoSlFDsJEEOXF/kjc10FOUw7VqsVaoCea9IB4tBD2RPiYpLA04+YP50
zb1teI9GT6W9IjquHBwO7qjpuZIetv2K0A5yxu3tLPHvrbz5M3ujJ7Y3F0whyGUz5YKLLI2eAvZ9
Z3Z6YgsH1fwzAZGxaUUNlfyCyTDD2AgymFmRERCjBQGMJAARbEKgLYBBS2it0EakFBcrNsh7ZTTM
IFRzs7d+w4IsVIaS2ExLqOXzRaVa7KYSrgcj10z6K5XO+2ZnlTt9KVoNM93NboliJFQyKsmIeNM2
x/MHfmn/3Z+Yuv6NWxsvdqZC0QxFKdbaM/19vtgxVB4eyqwTPf0F//rTVro6jYfVmMcUQI6EJdCA
moAY2LJFxDdiFQfQElkLZMAoFJpYAmmAQq88MEBhXI6zdpwkCFjv9IcqlRud+ls4QuVdSJzRkj9b
K9za7X0nK22s998/OH96eORMzl7un72oN5LcpWLFu54uMNx8/3jjpK82w2f//c1cE4ZY1I9XvW2d
LIO8ayin6+EWOncPlW6udAZM17pBx5oBGBkWlUa7M5Ub7GaajCYkC2TBCiYmZIuKGJgtAzEwoc0s
jTisM0qxn0tKXtYqeyNZFJHQgmScxp1YVcf3vLx185SKbbXcM6bZaBbYCqtflcWr2+Ko7B4OstP5
7eV4oR6d2VZZme1kIYsi/3d3/HXcE3NrWqyAzq32nBC6c2UXOvGrIZ24fe/6ThPjKAXqJFZYO+Ee
Ykuuzd2KmhmmoKwW1gpriCUAM5PVChAEIDMxEwNYZIOGUAM6FtjpDZSqm6kea9EqSsy0GSweGPBn
r8XySji/N+u1oLhGTkC2IuUuEIj0ucw9a4d8V+Q4Mlw3sXFzw+fiwYTYcKTophU4BHiD0qb2Bzyv
ECav92HmwL6CdxuFS01aEOChzMZpLkdeLyKSghgASYM2QBaIgJgZEUGAYrKAApCZLQEJYbZtGggR
sIps5MelStDVhZT7k/V0oZQbm2mMt9vXBip7tgrdRncnTNqBVxrJu+MqbfQxD2aqmPRMb8nkIqa9
U2MxuaubO9KhCejP5fW1zI9RVXzXS7yMYLvTrUsxOj0duEfo8uJxrxTiZCiWRnFuNJj0rfLdoS29
SpwSJoYtARNb+r+8nBFRsLWAjAgMltkwWxAGECwSBcKoTHb3VIxTdAp78zMYp1nPVnF/IR5LtZTF
gVyxGGbhfDddyNy+ySpIFYYVLXwFB3JJsRRktcqeQAOnbQs+u1OObaXmpSjYiG0vbvqBypVKYabN
zeocHoRM5URyLD87aGdcMGnstPSmoZhFRqhZWIvWMBGTISIGtqRIMAghlQAAYmYmDdZlamKrNj00
kZtuvrae290/O3y1BftksPRa/4UBPNq012TaADnAfqUSlNLdjcUuMcNrWm0oPe1yMS9mK7Xh3ZUp
lO1q1W2FyPxiCBsaEE3bxsrq/OCoFU47NNBqaHnmKTOXiZs1B2U4Z6jDvbHQ9GMRkkMEGTERMIFl
QEtU8lkhM7H0Bt+6/9Dc2oW/zIwkAAGORIEIXd3pRh0f8iq2bN2aGd/SlxrImWismQtWJoMDM6bb
yk6+LfzkF4SjnPXFHPULmDRTamobx5HuRRGoeqxXGp3dNFuz3DWmIEzgubmgxO/4aPrPv0A7G8Ub
N6ul8Y7d2DavO9JNIJ8k0aCeNkCZmxiREaeEWkuTQJaBZYDM6JnBtLrvQ0sr6woRpMJCLtfsxQiY
QWZYCuUUnJIkP9zdsex4Dq0n1WHnDqf8+tVOMJSv9rNmq9fMecXc9ppoXtQf+xQ9/FH+1p/L9lbx
xssqaol8cK7T++kTo+1e85VrSTnn51IdFAbTmRPZ+IH09Hvcg/u8xSv5jW0vX2vbDko5W7m9l3Qd
K4+6hyLtaBFnjrGGNKUGTQSUusroNE3DnO8nRloiAFZEZLWN4i5Zkc/lRwYmPeGvbi654LkoNcRK
am3kWGVjpiB59/Th4OIKrRXEYJq1eqLpLoTFf/0Jc/QOe/qt6dveHt/zDl4P8Tt/OvT4Zz54rPQ+
v9HJYjlZuLbWXn3/J5Of/7S01nnlWe/m5eDP/hAuvJJy1JKJQDFROMARHhSjs3SspTshNxMIOcsM
pEbYBLKMM5OvULs/MTTpKBTQEVICgAKUxJhoRmbP86WHJ8bveXjPu795/stxv18QeUZjBeymQZr6
nCZj+mQxP7rkXHF5NLadRIZWJO7Fs/K1l4ojE8UDX7ZH743D7XeNpQdj8/u7hzuG7osuCtesNzYr
X/2D4NwFceNW1ljLZBK6qRCQk8WyHA4yf5Jn/bBah6ZGbVEbSA0aK4xhaxEsGa/fPHrwVJTUb67O
Vws5C4QCFTIrKaTAzNo00zbpvbZ69u/N/dKd4/c+deVbBddPCCWamNiCG8heh22hP36bN7oVzK9o
QkcZTlIntQ5g/Ya7dSP/w6fZFa2avZGGr/3E6bQ0uP+/vYKuVP/7r5QNIolGkS4YBC65AzlVdqxT
Scsz+ihk0MSdFLMQQiNjEibBNHCSSJNGQpbTI/syCq8uXgDGVqcjHWAARcZwprXuSelK02i0uVxy
frDwt/XemlbYxyxgp+jo1MSG+qHwQBprwkI2OKVPDKr9LW95G9ZjCCMTsUfWNU02aZZ+r84/NyAf
ffory6kz5uP/7JpQsZ9HZlDKzVGQk6UK1Wq6VtUTZTvQztod3E1lL2OyIiXMDGYgTaUQd9pCky16
vgRcWp93lUwzm1ktJAJbhUyWCIgtwEC1sFXvd01wQ15cj3Y/PJIm2P7eTlVaBWTJppLYalVwHJZN
giSXVqfTk/sKd7TU+rZzswOd2BojwshxozR+stv9EGwMp/ydkHpWlbxiXtYkSB9kjgsTdm9Jj2Ia
9G0nqTVi6CRpqMkaJN+Nu4YyoNjYTmyk6tu+IwI/zNph1IkSS5TsrSEbAgZliciSlIps1szYcU03
2gXJjvRe7ilAJSX1OMtBfiQYrtQKcRbu1Oue9dixIs8FR3baUMDZktzrF3Qfmwn0Wl4LCv2F+oUN
m7lOFhn3reO32axaopEclCBxAyyZ1CYmC6EfY7vZ7Kcyy9Cg0CR7fSInCIlZG2omMZPjCqGUAk6t
UUcPyP9yWlTn48csJpYVAiMigQVgTh1tdQxhAAXBdjl1HVRKJEU1eRRO3lm4f7o6DqPtltz61qtP
NXabQiJq0i5H7Elb9NpOAYYrcqoqkFEH6G32lvtoDzl7Rxv3AguPfa2FdpJN3hIgQkzeM/X2c/WX
5+PXQQgDqVW7BBwbh7QtBOlgEG30jAuDSvYS0wmbCVn9r086J3r6L+cJ9iEyKEQgtpYYQbhZaVac
aquNNb7sCBfZEtucGBil0U7U2QxbTn2YFvxjB+/52aNjf/TqY71elEGiBDrgs2MyxoQbTEIal0Ey
jk+43ZZUzWi8TqERMUOipdk7uDdqtMCqVMQvbD+7aVZIpiA7FpMkc5XwPMmaMTVqN+nGJslkt1TE
bmfN8QZynlx9tvm1nt1SwMAglFTlB/fv37t95SupKaArtIiPiDeF0G9zA0ggwgiMtMI2IsYQRtzP
c6G/rUfMSCfXne9cdYWjJZLrkkmM0Bo1gzWYaZky+n3c6rBmO6xlzwqdijgV6U60mUEai16G0TZt
aYxJphlYw37guwllKUbgaKlIyVLXNFwOJ6Xp27xyZaT1pY5WQKkD/UM/e31pRQkpURBzalhkkOtg
+6z9a2JQgITkCZ+1IMxSCIkpwv55e2YYSu3d6Z7nCJcSEwknnxWEEycgHAlCoUVgCYicxHYYLErZ
IiZCYZEtagJrmBEBORNAxNayMUKQzEJAVonvUj8x/QgMsrEFo8xGbELmQhoJq5vsfSOReUjvIiMF
KwLKlwciQ8yRzhLhuq1oZ3LwQKMPie5J6xrDBihlLUFJG1hIGhAvhAsO9GMOE3acUMt+N5Muai2F
VCAQAJAdYAFokJkYmM3/a0cTEoEFIGJtwQJYg5khZCIDpJSut7Kp4eLfe9/o3OCO29FeElxd6H/5
ZnyraweFkwAlNgvA5IsVbUECBxOn/vmR8f72yjlXckFhtZKfqI0FnpNRq+h5VZn3FDtumrhbyotc
RwxV1n/mwze6avNGo13MoeuilxOuY3yPPFe7DjmO9RyrHOs4Vrna8YzySLlWucZxjXK1crVySXla
uCQ867igPOt65PqG0PzkI8Nf/sztjz7Md7gvH1fdI2n/QYffhbjriQUi5bAT0Jvf+09box9beOaz
KMAvHv0Xb3r3rw7gQrPZkMKRQgA42pCxVkjhsnAAhZSJtUQIwh0K0oMz8fKuurXtKglSCqkc+4bB
ECgESEHKZSXBUcKmoBPIMjKGARgEMLKQ6DiAkgCJQWgiAdZmbAmExDsPFARSnIDQMUWoU0ozcohE
Xl2JrNWUyxfD/KHzP/y91pnfQilKRDHkbpOFIxIlsH2j2QxSKscHkMSA+EapRQIqUB6pUhYLF3qO
TBmkFIhKkl9ht4gmFEkDTJ/wDXTLhpkt8P+9jwEkIKAEZHgjV2YCBgFWM1tAQOnH1gfhiiDn5j2E
jMFmaUxpCka7YJGMzgxEl6H/GqD6P/jrBAz8o0YrAAAAAElFTkSuQmCC""")


# Icone do Windows (.ico multi-tamanho 16-256, do Emblema Orion 3):
# sem ele, a barra de tarefas/bandeja mostra a pena padrao do Tk.
# Embutido em base64; gravado na pasta temporaria na abertura.
ICONE_ICO_B64 = ("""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
QmCC""")

# Avatar da Freya (96x96), embutido base64: arquivo unico continua.
FREYA_B64 = ("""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
sUT43mxm/w90bMyt9qZnBQAAAABJRU5ErkJggg==""")

def aplicar_icone(root):
    """Icone Orion na janela, barra de tarefas e bandeja."""
    import base64, tempfile
    import tkinter as tk
    try:
        logo_img = tk.PhotoImage(data=LOGO_B64)
        root.iconphoto(True, logo_img)
    except Exception:
        logo_img = None
    if platform.system() == "Windows":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "Orion.Ampliador4K")
        except Exception:
            pass
        try:
            ico = Path(tempfile.gettempdir()) / "orion-ampliador-4k.ico"
            dados = base64.b64decode(ICONE_ICO_B64)
            if not ico.exists() or ico.stat().st_size != len(dados):
                ico.write_bytes(dados)
            root.iconbitmap(default=str(ico))
        except Exception:
            pass
    return logo_img

# ---------------- temas (5, seletor na tela) ----------------
# Fieis aos mockups aprovados pelo Daniel, dentro do possivel do Tkinter
# (vidro/gradiente viram cores solidas elegantes).
TEMAS = {
    "Neon Espacial Orion": {
        "fundo": "#12102e", "cartao": "#1a1838", "borda": "#00c2d1",
        "texto": "#f4f6ff", "suave": "#a8b6e8", "acento": "#22d3ee",
        "primaria": "#1e2a8a", "roxo": "#7c3aed", "roxo_claro": "#a855f7",
        "verde": "#0e9f6e", "verde_claro": "#10b981",
        "botao": "#23204d", "botao_hover": "#2e2a63", "botao_texto": "#ffffff",
        "campo": "#171433", "campo_texto": "#eef1ff",
        "erro": "#fb7185", "ok": "#34d399", "aviso": "#fbbf24",
        "selecao": "#6d28d9", "sobre_acento": "#fff8ff",
        "log_fundo": "#100e28", "log_texto": "#dbe4ff",
    },
    "Vidro Aurora": {
        "fundo": "#862f9b", "cartao": "#9d47ad", "borda": "#c98bd6",
        "texto": "#fff5ff", "suave": "#f3d1f7", "acento": "#ffe3f6",
        "primaria": "#6d1f7d", "roxo": "#b8329e", "roxo_claro": "#1fbf75",
        "verde": "#16a34a", "verde_claro": "#22b45e",
        "botao": "#ffffff", "botao_hover": "#f6e3fa", "botao_texto": "#5e176e",
        "campo": "#fffafd", "campo_texto": "#3d1147",
        "erro": "#ffe4e6", "ok": "#bbf7d0", "aviso": "#fde68a",
        "selecao": "#c026d3", "sobre_acento": "#fff0fb",
        "log_fundo": "#2a0f38", "log_texto": "#f5e8ff",
    },
    "Preto Premium": {
        "fundo": "#0a0a0c", "cartao": "#141418", "borda": "#2a2a32",
        "texto": "#f5f5f7", "suave": "#a1a1aa", "acento": "#a78bfa",
        "primaria": "#3b2d8f", "roxo": "#7c3aed", "roxo_claro": "#8b5cf6",
        "verde": "#15803d", "verde_claro": "#16a34a",
        "botao": "#1f1f26", "botao_hover": "#2b2b35", "botao_texto": "#ffffff",
        "campo": "#101014", "campo_texto": "#f0f0f4",
        "erro": "#f87171", "ok": "#4ade80", "aviso": "#fbbf24",
        "selecao": "#6d28d9", "sobre_acento": "#faf5ff",
        "log_fundo": "#0d0d10", "log_texto": "#e7e7ee",
    },
    "Terminal Cyber": {
        "fundo": "#050807", "cartao": "#0a120c", "borda": "#1f7a3d",
        "texto": "#b6ffc6", "suave": "#57b06e", "acento": "#22ff88",
        "primaria": "#0f3d22", "roxo": "#92400e", "roxo_claro": "#22c55e",
        "verde": "#15803d", "verde_claro": "#16a34a",
        "botao": "#0d1f12", "botao_hover": "#14301b", "botao_texto": "#eaffea",
        "campo": "#07130a", "campo_texto": "#a7f3b8",
        "erro": "#f87171", "ok": "#4ade80", "aviso": "#f59e0b",
        "selecao": "#166534", "sobre_acento": "#fff7e6",
        "log_fundo": "#040a05", "log_texto": "#86efac",
    },
    "Claro Elegante": {
        "fundo": "#e9e4fb", "cartao": "#ffffff", "borda": "#cfc4f2",
        "texto": "#2e1065", "suave": "#6b5b95", "acento": "#7c3aed",
        "primaria": "#4c1d95", "roxo": "#6d28d9", "roxo_claro": "#8b5cf6",
        "verde": "#16a34a", "verde_claro": "#1db954",
        "botao": "#efe9fd", "botao_hover": "#e2d6fb", "botao_texto": "#451a8a",
        "campo": "#fbfaff", "campo_texto": "#2a0a54",
        "erro": "#dc2626", "ok": "#0f7a3d", "aviso": "#b45309",
        "selecao": "#c4b5fd", "sobre_acento": "#fffbff",
        "log_fundo": "#fefeff", "log_texto": "#334155",
    },
}
TEMA_PADRAO = "Neon Espacial Orion"
COR = dict(TEMAS[TEMA_PADRAO])  # paleta ativa; trocar_tema atualiza no lugar

def gui():
    esconder_console_windows()  # so a janela do app, sem console preto
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    cfg = carregar_config()
    tema_inicial = cfg.get("tema") if cfg.get("tema") in TEMAS else TEMA_PADRAO
    if os.environ.get("ORION_TESTE_TEMA") in TEMAS:
        tema_inicial = os.environ["ORION_TESTE_TEMA"]
    COR.clear(); COR.update(TEMAS[tema_inicial])
    tema_atual = {"nome": tema_inicial}
    try:
        from tkinterdnd2 import TkinterDnD
        root = TkinterDnD.Tk()  # habilita arrastar e soltar (opcional)
    except Exception:
        root = tk.Tk()
    root.title(f"{APP_NOME} — versão {VERSAO}")
    root.configure(bg=COR["fundo"])
    # Abre ja em tamanho confortavel e centralizado: nada cortado,
    # sem precisar "esticar" a janela para as letras aparecerem.
    largura, altura = 1100, 820
    root.update_idletasks()
    x = max(0, (root.winfo_screenwidth() - largura) // 2)
    y = max(0, (root.winfo_screenheight() - altura) // 2)
    root.geometry(f"{largura}x{altura}+{x}+{y}")
    root.minsize(820, 600)
    if os.environ.get("ORION_TESTE_TAMANHO"):
        root.geometry(os.environ["ORION_TESTE_TAMANHO"] + "+0+0")
    logo_img = aplicar_icone(root)

    # ---------- estilos ----------
    st = ttk.Style(root)
    try:
        st.theme_use("clam")
    except Exception:
        pass
    def aplicar_estilos():
        st.configure("Orion.TCombobox", fieldbackground=COR["campo"],
                     background=COR["botao"], foreground=COR["campo_texto"],
                     arrowcolor=COR["campo_texto"], bordercolor=COR["borda"],
                     lightcolor=COR["borda"], darkcolor=COR["borda"],
                     insertcolor=COR["campo_texto"], padding=5)
        st.map("Orion.TCombobox",
               fieldbackground=[("readonly", COR["campo"])],
               foreground=[("readonly", COR["campo_texto"])])
        st.configure("Orion.Horizontal.TProgressbar", troughcolor=COR["campo"],
                     background=COR["roxo_claro"], bordercolor=COR["borda"],
                     lightcolor=COR["roxo_claro"], darkcolor=COR["roxo_claro"],
                     thickness=20)
        st.configure("Orion.Vertical.TScrollbar", background=COR["botao"],
                     troughcolor=COR["fundo"], arrowcolor=COR["suave"],
                     bordercolor=COR["fundo"])
        root.option_add("*TCombobox*Listbox.background", COR["campo"])
        root.option_add("*TCombobox*Listbox.foreground", COR["campo_texto"])
        root.option_add("*TCombobox*Listbox.selectBackground", COR["selecao"])
        root.option_add("*TCombobox*Listbox.selectForeground", COR["sobre_acento"])
        root.option_add("*TCombobox*Listbox.font", ("Segoe UI", 10))
    aplicar_estilos()

    def rotulo(pai, texto, fonte=("Segoe UI", 10), cor="texto", **kw):
        return tk.Label(pai, text=texto, font=fonte, fg=COR[cor],
                        bg=kw.pop("bg", pai.cget("bg")), **kw)

    def botao(pai, texto, comando, fundo="botao", fonte=("Segoe UI", 10, "bold"),
              padx=12, pady=8):
        # Botoes de acao (verde/roxo) levam texto claro; os neutros seguem
        # a cor de texto de botao do tema (escuro nos temas claros).
        fg_botao = COR["sobre_acento"] if fundo in ("verde", "verde_claro", "roxo") \
            else COR["botao_texto"]
        b = tk.Button(pai, text=texto, command=comando, font=fonte,
                      bg=COR[fundo], fg=fg_botao,
                      activebackground=COR["botao_hover"],
                      activeforeground=fg_botao, relief="flat", bd=0,
                      padx=padx, pady=pady, cursor="hand2", wraplength=260)
        return b

    def cartao(pai, titulo):
        fora = tk.Frame(pai, bg=COR["cartao"], highlightbackground=COR["borda"],
                        highlightthickness=1)
        fora.pack(fill="x", padx=14, pady=(0, 12))
        rotulo(fora, titulo, ("Segoe UI", 11, "bold"), "acento",
               bg=COR["cartao"]).pack(anchor="w", padx=14, pady=(10, 4))
        dentro = tk.Frame(fora, bg=COR["cartao"])
        dentro.pack(fill="x", padx=14, pady=(0, 12))
        return dentro

    fila_log = queue.Queue()
    proc_ref = {"proc": None}
    # Último relatório/erro em texto, para o conselho opcional da nuvem.
    estado_nuvem = {"relatorio": None, "erro": ""}

    def log(msg):
        fila_log.put(str(msg))
    def drenar():
        try:
            while True:
                linha = fila_log.get_nowait()
                tag = ("ok" if linha.startswith(("✅", "✔")) else
                       "erro" if linha.startswith(("❌", "Erro")) else
                       "aviso" if linha.startswith("⚠") else None)
                txt.insert("end", linha + "\n", tag or ())
                txt.see("end")
        except queue.Empty:
            pass
        root.after(150, drenar)

    # ---------- cabecalho ----------
    cab = tk.Frame(root, bg=COR["fundo"])
    cab.pack(fill="x", padx=14, pady=(14, 10))
    if logo_img is not None:
        tk.Label(cab, image=logo_img, bg=COR["fundo"]).pack(side="left", padx=(0, 14))
    textos = tk.Frame(cab, bg=COR["fundo"]); textos.pack(side="left", fill="x", expand=True)
    rotulo(textos, APP_NOME, ("Segoe UI", 22, "bold")).pack(anchor="w")
    rotulo(textos, "IA local na sua placa de vídeo • lote sem limite • "
                   "suas fotos nunca saem do seu PC", ("Segoe UI", 10), "suave",
           wraplength=640, justify="left").pack(anchor="w")
    cab_dir = tk.Frame(cab, bg=COR["fundo"]); cab_dir.pack(side="right", anchor="n")
    rotulo(cab_dir, f"  versão {VERSAO}  ", ("Segoe UI", 9, "bold"),
           "sobre_acento", bg=COR["roxo"], padx=6, pady=3).pack(anchor="e")
    linha_tema = tk.Frame(cab_dir, bg=COR["fundo"])
    linha_tema.pack(anchor="e", pady=(8, 0))
    rotulo(linha_tema, "Tema:", ("Segoe UI", 10, "bold"),
           bg=COR["fundo"]).pack(side="left", padx=(0, 6))
    var_tema = tk.StringVar(value=tema_inicial)
    ttk.Combobox(linha_tema, textvariable=var_tema, values=list(TEMAS),
                 state="readonly", style="Orion.TCombobox", width=21,
                 font=("Segoe UI", 10)).pack(side="left")
    var_tema.trace_add("write", lambda *a: aplicar_tema(var_tema.get()))

    # ---------- area rolavel (nada fica cortado em janela menor) ----------
    area = tk.Frame(root, bg=COR["fundo"]); area.pack(fill="both", expand=True)
    tela = tk.Canvas(area, bg=COR["fundo"], highlightthickness=0)
    rol = ttk.Scrollbar(area, orient="vertical", command=tela.yview,
                        style="Orion.Vertical.TScrollbar")
    tela.configure(yscrollcommand=rol.set)
    rol.pack(side="right", fill="y"); tela.pack(side="left", fill="both", expand=True)
    corpo = tk.Frame(tela, bg=COR["fundo"])
    janela_corpo = tela.create_window((0, 0), window=corpo, anchor="nw")
    corpo.bind("<Configure>",
               lambda e: tela.configure(scrollregion=tela.bbox("all")))
    tela.bind("<Configure>",
              lambda e: tela.itemconfigure(janela_corpo, width=e.width))
    def _rodinha(evento):
        tela.yview_scroll(int(-evento.delta / 120) or (1 if evento.delta < 0 else -1),
                          "units")
    root.bind_all("<MouseWheel>", _rodinha)

    # ---------- 1) importar ----------
    frm = cartao(corpo, "1)  IMPORTAR FOTOS E PASTA DE SAÍDA")
    var_entrada = tk.StringVar(value=cfg.get("entrada", ""))
    var_saida = tk.StringVar(value=cfg.get("saida", ""))
    fila_entradas = []

    lbl_fila = rotulo(frm, "Nenhuma foto importada ainda. Clique em IMPORTAR PASTA TODA.",
                      ("Segoe UI", 10, "bold"), bg=COR["cartao"],
                      anchor="w", wraplength=900, justify="left")
    caixa_fila = tk.Frame(frm, bg=COR["cartao"])
    lista_fila = tk.Listbox(caixa_fila, height=6, bg=COR["campo"],
                            fg=COR["campo_texto"], selectbackground=COR["selecao"],
                            selectforeground=COR["sobre_acento"], relief="flat", bd=0,
                            font=("Consolas", 9), highlightthickness=1,
                            highlightbackground=COR["borda"])
    rol_fila = ttk.Scrollbar(caixa_fila, orient="vertical",
                             command=lista_fila.yview,
                             style="Orion.Vertical.TScrollbar")
    rol_fila_h = ttk.Scrollbar(caixa_fila, orient="horizontal",
                               command=lista_fila.xview)
    lista_fila.configure(yscrollcommand=rol_fila.set,
                         xscrollcommand=rol_fila_h.set)

    def atualizar_fila():
        lista_fila.delete(0, "end")
        if not fila_entradas:
            lbl_fila.configure(
                text="Nenhuma foto importada ainda. Clique em IMPORTAR PASTA TODA.")
            return
        resumo = importar_entradas(fila_entradas)
        for origem, relativo in resumo["itens"]:
            lista_fila.insert("end", str(relativo))
        lbl_fila.configure(
            text=(f"Fila: {resumo['quantidade']} imagem(ns) em "
                  f"{resumo['subpastas']} subpasta(s), "
                  f"{resumo['tamanho_texto']} no total — sem limite."))
        log(f"Importado: {resumo['quantidade']} imagem(ns), "
            f"{resumo['subpastas']} subpasta(s), {resumo['tamanho_texto']}.")

    def importar_pasta_toda():
        pasta = filedialog.askdirectory(
            title="Escolha a pasta — importa ela TODA, com todas as subpastas")
        if not pasta:
            return
        fila_entradas.append(pasta)
        var_entrada.set(pasta)
        atualizar_fila()

    def importar_arquivos():
        arqs = filedialog.askopenfilenames(
            title="Escolha fotos soltas (pode selecionar várias)",
            filetypes=[("Imagens", "*.jpg *.jpeg *.png *.webp *.bmp")])
        for arq in arqs:
            fila_entradas.append(arq)
        if arqs:
            atualizar_fila()

    def limpar_fila():
        fila_entradas.clear()
        atualizar_fila()
        log("Fila limpa. Nenhum arquivo foi apagado.")

    # Botoes em grade fluida: quebram para a linha de baixo, nunca cortam.
    linha_imp = tk.Frame(frm, bg=COR["cartao"]); linha_imp.pack(fill="x", pady=(2, 6))
    for c in range(4):
        linha_imp.columnconfigure(c, weight=1, uniform="imp")
    botao(linha_imp, "📁  IMPORTAR PASTA TODA", importar_pasta_toda,
          fundo="verde", fonte=("Segoe UI", 12, "bold"), pady=10).grid(
              row=0, column=0, columnspan=2, sticky="ew", padx=(0, 6))
    botao(linha_imp, "Adicionar outra pasta", importar_pasta_toda).grid(
        row=0, column=2, sticky="ew", padx=3)
    botao(linha_imp, "Adicionar fotos soltas...", importar_arquivos).grid(
        row=0, column=3, sticky="ew", padx=(3, 0))
    botao(linha_imp, "Limpar fila", limpar_fila).grid(
        row=1, column=3, sticky="ew", padx=(3, 0), pady=(6, 0))
    rotulo(linha_imp, "Importa a pasta inteira, com todas as subpastas, sem limite.",
           ("Segoe UI", 9), "suave", bg=COR["cartao"], wraplength=420,
           justify="left").grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))
    lbl_fila.pack(fill="x", pady=(2, 4))
    caixa_fila.pack(fill="x")
    caixa_fila.columnconfigure(0, weight=1)
    lista_fila.grid(row=0, column=0, sticky="ew")
    rol_fila.grid(row=0, column=1, sticky="ns")
    rol_fila_h.grid(row=1, column=0, sticky="ew")

    try:
        from tkinterdnd2 import DND_FILES, TkinterDnD  # noqa
        def ao_soltar(evento):
            for caminho in root.tk.splitlist(evento.data):
                fila_entradas.append(caminho)
            atualizar_fila()
        root.drop_target_register(DND_FILES)
        root.dnd_bind("<<Drop>>", ao_soltar)
        dica_dnd = "Dica: você também pode arrastar pasta/fotos para esta janela."
    except Exception:
        dica_dnd = ("Dica: use o botão IMPORTAR PASTA TODA (arrastar e soltar só "
                    "funciona se o pacote opcional tkinterdnd2 estiver instalado).")
    rotulo(frm, dica_dnd, ("Segoe UI", 9), "suave", bg=COR["cartao"],
           anchor="w", wraplength=900, justify="left").pack(fill="x", pady=(4, 0))

    linha = tk.Frame(frm, bg=COR["cartao"]); linha.pack(fill="x", pady=(10, 2))
    linha.columnconfigure(1, weight=1)
    rotulo(linha, "Pasta de saída:", ("Segoe UI", 10, "bold"),
           bg=COR["cartao"]).grid(row=0, column=0, sticky="w", padx=(0, 8))
    tk.Entry(linha, textvariable=var_saida, bg=COR["campo"], fg=COR["campo_texto"],
             insertbackground=COR["campo_texto"], relief="flat", bd=0,
             font=("Segoe UI", 10), highlightthickness=1,
             highlightbackground=COR["borda"]).grid(row=0, column=1, sticky="ew",
                                                    ipady=5)
    botao(linha, "Escolher...",
          lambda: var_saida.set(filedialog.askdirectory() or var_saida.get())
          ).grid(row=0, column=2, padx=(8, 0))


    # ---------- Freya: modo automático com foto ----------
    frm_freya = cartao(corpo, "FREYA  —  MODO AUTOMÁTICO")
    var_freya = tk.BooleanVar(value=bool(cfg.get("freya", True)))
    linha_freya = tk.Frame(frm_freya, bg=COR["cartao"])
    linha_freya.pack(fill="x")
    try:
        freya_img = tk.PhotoImage(data=FREYA_B64)
    except Exception:
        freya_img = None
    if freya_img is not None:
        lbl_avatar = tk.Label(linha_freya, image=freya_img, bg=COR["cartao"],
                              highlightbackground=COR["borda"],
                              highlightthickness=1)
        lbl_avatar.image = freya_img  # segura a referência
        lbl_avatar.pack(side="left", padx=(0, 14))
    textos_freya = tk.Frame(linha_freya, bg=COR["cartao"])
    textos_freya.pack(side="left", fill="x", expand=True)
    rotulo(textos_freya, "Freya no controle", ("Segoe UI", 13, "bold"),
           bg=COR["cartao"]).pack(anchor="w")
    rotulo(textos_freya,
           "Analiso cada foto (anime ou foto real, tamanho, proporção e "
           "ruído) e escolho modelo, resolução, orientação e ajustes. "
           "Desligue para mandar você nas opções abaixo.",
           ("Segoe UI", 9), "suave", bg=COR["cartao"], wraplength=430,
           justify="left").pack(anchor="w")
    lbl_decisao = rotulo(textos_freya, "", ("Segoe UI", 9, "bold"), "acento",
                         bg=COR["cartao"], wraplength=430, justify="left")
    lbl_decisao.pack(anchor="w", pady=(4, 0))
    def atualizar_freya(*_a):
        if var_freya.get():
            lbl_decisao.configure(
                text="Modo Automático Freya LIGADO — decisões foto a foto, "
                     "mostradas aqui e no registro.")
        else:
            lbl_decisao.configure(
                text="Modo Automático Freya desligado — valem as opções "
                     "manuais abaixo.")
        try:
            ler_cfg()
        except Exception:
            pass
    def analisar_primeira():
        itens = importar_entradas(fila_entradas)["itens"] if fila_entradas else []
        if not itens:
            lbl_decisao.configure(
                text="Importe fotos primeiro; aí eu analiso a primeira da fila.")
            return
        def trabalho():
            try:
                garantir_pillow(log)
                d = decidir_freya(itens[0][0], ler_cfg())
                texto = texto_decisao_freya(itens[0][0].name, d)
                log(texto)
                root.after(0, lambda: lbl_decisao.configure(text=texto))
            except Exception as e:
                root.after(0, lambda e=e: lbl_decisao.configure(
                    text=f"Não consegui analisar: {e}"))
        threading.Thread(target=trabalho, daemon=True).start()
    coluna_freya = tk.Frame(linha_freya, bg=COR["cartao"])
    coluna_freya.pack(side="right", padx=(14, 0))
    tk.Checkbutton(coluna_freya, text="Automático Freya", variable=var_freya,
                   command=atualizar_freya, bg=COR["cartao"], fg=COR["texto"],
                   activebackground=COR["cartao"],
                   activeforeground=COR["texto"], selectcolor=COR["selecao"],
                   font=("Segoe UI", 11, "bold")).pack(anchor="e")
    botao(coluna_freya, "Analisar 1ª foto da fila", analisar_primeira,
          fundo="roxo").pack(anchor="e", pady=(8, 0))

    # ---------- Freya na nuvem: só conselho em texto (opcional) ----------
    # Separado do modo automático LOCAL acima: aqui nada amplia, nada
    # decide foto a foto e a foto nunca sobe. Desligado por padrão; só
    # com a opção ligada E clique é que um texto curto vai ao serviço.
    frm_nuvem = cartao(corpo, "FREYA NA NUVEM  —  CONSELHO OPCIONAL (DESLIGADO POR PADRÃO)")
    var_nuvem = tk.BooleanVar(
        value=bool(cfg.get("freya_nuvem_conselho", False)))
    rotulo(frm_nuvem, AVISO_PRIVACIDADE_NUVEM, ("Segoe UI", 9), "suave",
           bg=COR["cartao"], wraplength=900, justify="left",
           anchor="w").pack(fill="x", pady=(2, 8))
    linha_nuvem = tk.Frame(frm_nuvem, bg=COR["cartao"])
    linha_nuvem.pack(fill="x")
    rotulo(linha_nuvem, "Destino (para o conselho de tamanho/formato):",
           ("Segoe UI", 10, "bold"), bg=COR["cartao"]).pack(side="left",
                                                            padx=(0, 8))
    var_destino_nuvem = tk.StringVar(value="")
    tk.Entry(linha_nuvem, textvariable=var_destino_nuvem, bg=COR["campo"],
             fg=COR["campo_texto"], insertbackground=COR["campo_texto"],
             relief="flat", bd=0, font=("Segoe UI", 10),
             highlightthickness=1,
             highlightbackground=COR["borda"]).pack(
                 side="left", fill="x", expand=True, ipady=5)
    rotulo(frm_nuvem, "Ex.: wallpaper 16:9, imprimir, postar no Instagram. "
                      "Pode deixar vazio.",
           ("Segoe UI", 9), "suave", bg=COR["cartao"], wraplength=900,
           justify="left", anchor="w").pack(fill="x", pady=(4, 0))
    lbl_nuvem = rotulo(frm_nuvem, "", ("Segoe UI", 10), "acento",
                       bg=COR["cartao"], wraplength=900, justify="left",
                       anchor="w")
    lbl_nuvem.pack(fill="x", pady=(8, 0))
    botoes_nuvem = []

    def _mostrar_nuvem(texto):
        lbl_nuvem.configure(text=texto)
        log(texto)

    def _sem_caminhos(texto):
        # Erro pode trazer caminho pessoal: tira antes de qualquer envio.
        texto = re.sub(r"[A-Za-z]:\\[^\s\"']+", "[caminho]", str(texto))
        return re.sub(r"/(?:home|Users)/[^\s\"']+", "[caminho]", texto)

    def pedir_conselho_nuvem(acao):
        """Só roda com a opção ligada e sob clique; nunca envia foto."""
        if not var_nuvem.get():
            _mostrar_nuvem("O conselho da Freya na nuvem está desligado. "
                           "Ligue a opção acima se quiser pedir um "
                           "conselho. A ampliação continua normal, 100% "
                           "no seu PC.")
            return
        if freya_nuvem is None:
            _mostrar_nuvem("O conselho da Freya na nuvem não está "
                           "disponível nesta cópia do programa (módulo "
                           "ausente). A ampliação continua normal, 100% "
                           "no seu PC.")
            return
        if acao == "relatorio":
            rel = estado_nuvem.get("relatorio")
            if not rel:
                _mostrar_nuvem("Ainda não há relatório para explicar: "
                               "amplie um lote primeiro. Nada foi "
                               "enviado.")
                return
            texto = freya_nuvem.texto_contagens(
                rel.get("feitas", 0), rel.get("puladas", 0),
                rel.get("suspeitas", 0), rel.get("erros", 0),
                rel.get("total", 0))
            funcao = freya_nuvem.explicar_relatorio
        elif acao == "erro":
            erro = (estado_nuvem.get("erro") or "").strip()
            if not erro:
                _mostrar_nuvem("Nenhum erro registrado para explicar. "
                               "Nada foi enviado.")
                return
            texto = "Erro no Orion Ampliador 4K: " + _sem_caminhos(erro)
            funcao = freya_nuvem.explicar_erro_ampliador
        else:
            destino = var_destino_nuvem.get().strip() or \
                "uso geral, sem destino específico"
            try:
                c = ler_cfg()
                escolhas = (f"resolução escolhida {c['resolucao']}, "
                            f"orientação {c['orientacao']}, formato "
                            f"{c['formato']}")
            except Exception:
                escolhas = "escolhas atuais da tela"
            texto = (f"Quero ampliar fotos para: {destino}. "
                     f"No programa: {escolhas}. Qual tamanho e formato "
                     f"você recomenda, sem pesar demais?")
            funcao = freya_nuvem.conselho_ampliador
        for b in botoes_nuvem:
            b.configure(state="disabled")
        lbl_nuvem.configure(text="Pedindo conselho à Freya na nuvem...")

        def trabalho():
            try:
                resposta = funcao(
                    texto, ligado=True,
                    arquivo_id=BASE / "orion-freya-instalacao.json")
                root.after(0, lambda: _mostrar_nuvem(
                    "Freya na nuvem: " + resposta))
            except Exception as e:
                # Erro já vem em português simples do módulo; nunca trava
                # a fila nem o lote.
                root.after(0, lambda e=e: _mostrar_nuvem(str(e)))
            finally:
                root.after(0, atualizar_botoes_nuvem)
        threading.Thread(target=trabalho, daemon=True).start()

    def atualizar_botoes_nuvem(*_a):
        estado = "normal" if var_nuvem.get() else "disabled"
        for b in botoes_nuvem:
            b.configure(state=estado)
        if not var_nuvem.get():
            lbl_nuvem.configure(
                text="Conselho da Freya na nuvem desligado — nada sai "
                     "do seu PC. A ampliação é 100% local.")

    def alternar_nuvem():
        if var_nuvem.get():
            # Aviso de privacidade ao ligar, antes de qualquer envio.
            ligou = messagebox.askokcancel(
                "Conselho da Freya na nuvem",
                AVISO_PRIVACIDADE_NUVEM +
                "\n\nLigar o conselho agora? Você pode desligar "
                "quando quiser; desligado, nada sai do seu PC.")
            if not ligou:
                var_nuvem.set(False)
        atualizar_botoes_nuvem()
        try:
            ler_cfg()  # salva a escolha (desligado continua o padrão)
        except Exception:
            pass
        log("Conselho da Freya na nuvem: " +
            ("ligado por você (só texto, sob clique; foto nunca sobe)."
             if var_nuvem.get() else
             "desligado — nada sai do seu PC."))

    linha_botoes_nuvem = tk.Frame(frm_nuvem, bg=COR["cartao"])
    linha_botoes_nuvem.pack(fill="x", pady=(10, 0))
    for c in range(4):
        linha_botoes_nuvem.columnconfigure(c, weight=1, uniform="nuvem")
    tk.Checkbutton(linha_botoes_nuvem,
                   text="Conselho da Freya na nuvem (opcional)",
                   variable=var_nuvem, command=alternar_nuvem,
                   bg=COR["cartao"], fg=COR["texto"],
                   activebackground=COR["cartao"],
                   activeforeground=COR["texto"],
                   selectcolor=COR["selecao"],
                   font=("Segoe UI", 11, "bold"), wraplength=260,
                   justify="left", anchor="w").grid(
                       row=0, column=0, sticky="ew", padx=(0, 6))
    for coluna, (rotulo_botao, acao) in enumerate((
            ("Explicar o relatório", "relatorio"),
            ("Pedir conselho de tamanho/formato", "conselho"),
            ("Explicar este erro", "erro")), start=1):
        b = botao(linha_botoes_nuvem, rotulo_botao,
                  lambda a=acao: pedir_conselho_nuvem(a), fundo="roxo")
        b.configure(wraplength=205)  # texto inteiro, sem cortar nas bordas
        b.grid(row=0, column=coluna, sticky="ew", padx=3)
        botoes_nuvem.append(b)
    atualizar_botoes_nuvem()

    # ---------- 2) como ampliar ----------
    frm2 = cartao(corpo, "2)  COMO AMPLIAR  (vale para o lote inteiro)")
    var_res = tk.StringVar(value=cfg["resolucao"]); var_custom = tk.StringVar(value=str(cfg["custom"]))
    var_ori = tk.StringVar(value=cfg["orientacao"]); var_preen = tk.StringVar(value=cfg["preenchimento"])
    var_mod = tk.StringVar(value=cfg["modelo"]); var_fmt = tk.StringVar(value=cfg["formato"])
    var_gfp = tk.BooleanVar(value=bool(cfg["gfpgan"]))

    grade = tk.Frame(frm2, bg=COR["cartao"]); grade.pack(fill="x")
    grade.columnconfigure(1, weight=1)
    grade.columnconfigure(3, weight=1)
    def combo(linha_n, coluna, rotulo_txt, var, valores, dica=""):
        rotulo(grade, rotulo_txt, ("Segoe UI", 10, "bold"), bg=COR["cartao"],
               anchor="w").grid(row=linha_n, column=coluna, sticky="w",
                                padx=(0, 8), pady=5)
        ttk.Combobox(grade, textvariable=var, values=valores, state="readonly",
                     style="Orion.TCombobox", font=("Segoe UI", 10)).grid(
                         row=linha_n, column=coluna + 1, sticky="ew", pady=5,
                         padx=(0, 18 if coluna == 0 else 0))
        if dica:
            rotulo(grade, dica, ("Segoe UI", 9), "suave", bg=COR["cartao"],
                   anchor="w", wraplength=300, justify="left").grid(
                       row=linha_n + 1, column=coluna + 1, sticky="w", pady=(0, 4))
    combo(0, 0, "Resolução:", var_res, list(RESOLUCOES),
          "8K pesa muito no disco e demora mais — 4K é o ponto certo.")
    combo(0, 2, "Orientação:", var_ori, ORIENTACOES,
          "Paisagem 16:9 / Retrato 9:16 exatos no pixel.")
    combo(2, 0, "Se não couber:", var_preen, PREENCHIMENTOS)
    combo(2, 2, "Tipo de imagem:", var_mod, MODELOS_UI,
          "Automático detecta anime ou foto, foto a foto.")
    rotulo(grade, "Personalizado:", ("Segoe UI", 10, "bold"), bg=COR["cartao"],
           anchor="w").grid(row=4, column=0, sticky="w", padx=(0, 8), pady=5)
    caixa_custom = tk.Frame(grade, bg=COR["cartao"])
    caixa_custom.grid(row=4, column=1, sticky="w", pady=5)
    tk.Entry(caixa_custom, textvariable=var_custom, width=9, bg=COR["campo"],
             fg=COR["campo_texto"], insertbackground=COR["campo_texto"], relief="flat",
             bd=0, font=("Segoe UI", 10), highlightthickness=1,
             highlightbackground=COR["borda"]).pack(side="left", ipady=5)
    rotulo(caixa_custom, "  px no lado maior (só se escolher Personalizado)",
           ("Segoe UI", 9), "suave", bg=COR["cartao"], wraplength=280,
           justify="left").pack(side="left")
    rotulo(grade, "Formato de saída:", ("Segoe UI", 10, "bold"), bg=COR["cartao"],
           anchor="w").grid(row=4, column=2, sticky="w", padx=(0, 8), pady=5)
    ttk.Combobox(grade, textvariable=var_fmt, values=["JPG", "PNG"],
                 state="readonly", style="Orion.TCombobox",
                 font=("Segoe UI", 10)).grid(row=4, column=3, sticky="ew", pady=5)
    tk.Checkbutton(frm2, text="Restaurar rosto com GFPGAN (só foto real; "
                              "desligado por padrão)",
                   variable=var_gfp, bg=COR["cartao"], fg=COR["texto"],
                   activebackground=COR["cartao"], activeforeground=COR["texto"],
                   selectcolor=COR["selecao"], font=("Segoe UI", 10),
                   wraplength=900, justify="left", anchor="w").pack(
                       fill="x", pady=(8, 0))

    def ler_cfg():
        c = {"resolucao": var_res.get(), "custom": int(var_custom.get() or 3840),
             "orientacao": var_ori.get(), "preenchimento": var_preen.get(),
             "modelo": var_mod.get(), "formato": var_fmt.get(), "gfpgan": var_gfp.get(),
             "entrada": var_entrada.get(), "saida": var_saida.get(),
             "tema": var_tema.get(), "freya": var_freya.get(),
             "freya_nuvem_conselho": var_nuvem.get()}
        salvar_config(c); return c
    lbl_decisao.configure(text=(
        "Modo Automático Freya LIGADO — decisões foto a foto, mostradas "
        "aqui e no registro." if var_freya.get() else
        "Modo Automático Freya desligado — valem as opções manuais abaixo."))

    # ---------- progresso + acoes ----------
    frm3 = cartao(corpo, "3)  AMPLIAR")
    barra = ttk.Progressbar(frm3, mode="determinate", maximum=100,
                            style="Orion.Horizontal.TProgressbar")
    barra.pack(fill="x", pady=(2, 6))
    lbl_status = rotulo(frm3, "Pronto.", ("Segoe UI", 10, "bold"),
                        bg=COR["cartao"], anchor="w", wraplength=900,
                        justify="left")
    lbl_status.pack(fill="x", pady=(0, 10))
    def progresso(i, total, nome):
        root.after(0, lambda: (barra.configure(maximum=total, value=i),
                               lbl_status.configure(fg=COR["texto"],
                                   text=f"{i} de {total} — {nome}")))

    botoes = {}
    def em_thread(fn):
        threading.Thread(target=fn, daemon=True).start()

    def atualizar_estado_motores(concluido, popup=False, erro=None):
        """Roda SO na thread da tela: barra, status, botoes e popup final."""
        if erro:
            barra.configure(maximum=100, value=0)
            lbl_status.configure(fg=COR["erro"],
                text=f"❌ Não consegui baixar todos os motores: {erro}")
            if "instalar" in botoes:
                botoes["instalar"].configure(text="Tentar instalar de novo",
                                             state="normal", bg=COR["botao"])
            if popup:
                messagebox.showerror(APP_NOME,
                    "Não consegui baixar todos os motores.\n\n"
                    f"{erro}\n\nConfira a internet e clique em "
                    "\"Tentar instalar de novo\". O que já baixou não baixa outra vez.")
            return
        if concluido:
            barra.configure(maximum=100, value=100)
            lbl_status.configure(fg=COR["ok"],
                text="✅ Todos os motores baixados e instalados (100%) — pronto para ampliar!")
            if "instalar" in botoes:
                botoes["instalar"].configure(text="Motores instalados ✓ (verificar)",
                                             state="normal", bg=COR["botao"])
            if "ampliar" in botoes:
                botoes["ampliar"].configure(bg=COR["verde_claro"])
            if popup:
                messagebox.showinfo(APP_NOME,
                    "✅ Pronto! Já baixei TODOS os motores.\n\n"
                    "Agora é só importar a pasta e clicar em AMPLIAR LOTE.")
        else:
            barra.configure(maximum=100, value=0)
            lbl_status.configure(fg=COR["texto"],
                text="Motores ainda não instalados — clique em \"Instalar motores\".")
            if "instalar" in botoes:
                botoes["instalar"].configure(text="Instalar motores",
                                             state="normal", bg=COR["roxo"])

    def progresso_instalacao(etapa, total_etapas, descricao, fracao, feito, total):
        """Chamado da thread de download; agenda a atualizacao na tela."""
        def aplicar():
            parte = fracao if fracao is not None else 0.0
            pct_geral = ((etapa - 1) + parte) * 100.0 / total_etapas
            barra.configure(maximum=100, value=pct_geral)
            if fracao is not None and total:
                detalhe = (f"{int(fracao * 100)}% "
                           f"({formatar_tamanho(feito)} de {formatar_tamanho(total)})")
            elif feito:
                detalhe = f"{formatar_tamanho(feito)} baixados..."
            else:
                detalhe = "começando..."
            lbl_status.configure(fg=COR["texto"],
                text=f"Baixando motor {etapa} de {total_etapas}: {descricao} — {detalhe}")
        root.after(0, aplicar)

    def instalar_com_aviso(popup_final=True):
        """Roda na thread de trabalho; avisa a tela ao concluir ou falhar."""
        try:
            if not garantir_pillow(log):
                raise RuntimeError("não consegui instalar a biblioteca Pillow.")
            instalar_motores(log, progresso_instalacao)
        except Exception as e:
            log(f"❌ Erro instalando motores: {e}")
            root.after(0, lambda e=e: atualizar_estado_motores(
                False, popup=popup_final, erro=str(e)))
            raise
        root.after(0, lambda: atualizar_estado_motores(True, popup=popup_final))

    def acao_instalar():
        if "instalar" in botoes:
            botoes["instalar"].configure(text="Baixando motores...", state="disabled")
        barra.configure(maximum=100, value=0)
        lbl_status.configure(fg=COR["texto"], text="Baixando motores, aguarde...")
        def trabalho():
            try:
                instalar_com_aviso(popup_final=True)
            except Exception:
                pass  # erro ja avisado na tela e no log
        em_thread(trabalho)
    def acao_gfpgan():
        if messagebox.askyesno(APP_NOME, "O GFPGAN é opcional e pesado (PyTorch, pode passar de 2 GB). "
                                         "Só serve para rosto em foto real. Instalar mesmo assim?"):
            em_thread(lambda: instalar_gfpgan_pytorch(log))
    def acao_previa():
        arq = filedialog.askopenfilename(title="Escolha 1 foto de teste",
                filetypes=[("Imagens", "*.jpg *.jpeg *.png *.webp *.bmp")])
        if not arq: return
        def trabalho():
            try:
                garantir_pillow(log)
                if not motores_prontos():
                    log("Instalando motores primeiro..."); instalar_com_aviso(popup_final=False)
                saida = Path(var_saida.get() or (BASE / "previa")); saida.mkdir(parents=True, exist_ok=True)
                destino = saida / (Path(arq).stem + "-previa.jpg")
                Processador(ler_cfg(), log).processar_uma(Path(arq), destino)
                estado_nuvem["erro"] = ""
                log(f"Prévia salva em {destino}. Abra para comparar antes/depois.")
                mostrar_previa(Path(arq), destino)
            except Exception as e:
                estado_nuvem["erro"] = str(e)
                log(f"Erro na prévia: {e}")
        em_thread(trabalho)
    def mostrar_previa(antes, depois):
        pil = pillow()
        if not pil: return
        Image, _, _ = pil
        from PIL import ImageTk
        def montar():
            win = tk.Toplevel(root); win.title("Antes / Depois")
            win.configure(bg=COR["fundo"])
            fotos = []
            for caminho, titulo in ((antes, "ANTES"), (depois, "DEPOIS")):
                im = Image.open(caminho).convert("RGB"); im.thumbnail((400, 400))
                foto = ImageTk.PhotoImage(im); fotos.append(foto)
                caixa = tk.Frame(win, bg=COR["fundo"])
                caixa.pack(side="left", padx=6, pady=6)
                rotulo(caixa, titulo, ("Segoe UI", 11, "bold"),
                       bg=COR["fundo"]).pack()
                tk.Label(caixa, image=foto, bg=COR["fundo"]).pack()
            win._fotos = fotos
        root.after(0, montar)
    def acao_ampliar():
        entradas = list(fila_entradas) or ([var_entrada.get()] if var_entrada.get() else [])
        if not entradas or not var_saida.get():
            messagebox.showwarning(APP_NOME, "Clique em IMPORTAR PASTA TODA (ou adicione fotos) "
                                             "e escolha a pasta de saída.")
            return
        def trabalho():
            try:
                garantir_pillow(log)
                if not motores_prontos():
                    log("Primeira vez: instalando motores..."); instalar_com_aviso(popup_final=False)
                proc = Processador(ler_cfg(), log, progresso)
                proc_ref["proc"] = proc
                estado_nuvem["relatorio"] = proc.rodar_lote(
                    entradas, var_saida.get())
                estado_nuvem["erro"] = \
                    estado_nuvem["relatorio"].get("ultimo_erro", "")
            except Exception as e:
                estado_nuvem["erro"] = str(e)
                log(f"Erro: {e}")
        em_thread(trabalho)
    def acao_pausar():
        p = proc_ref["proc"]
        if p:
            if p.pausado.is_set(): p.pausado.clear(); log("Pausado. Clique de novo para continuar.")
            else: p.pausado.set(); log("Continuando...")

    # Grade 3x2 fluida: todos os botoes inteiros, inclusive o GFPGAN.
    grade_b = tk.Frame(frm3, bg=COR["cartao"]); grade_b.pack(fill="x")
    for c in range(3):
        grade_b.columnconfigure(c, weight=1, uniform="acoes")
    botoes["ampliar"] = botao(grade_b, "▶  AMPLIAR LOTE (sem limite)",
                              acao_ampliar, fundo="verde",
                              fonte=("Segoe UI", 13, "bold"), pady=12)
    botoes["ampliar"].grid(row=0, column=0, columnspan=2, sticky="ew", padx=(0, 6))
    botoes["instalar"] = botao(grade_b, "Instalar motores", acao_instalar,
                               fundo="roxo")
    botoes["instalar"].grid(row=0, column=2, sticky="ew", padx=(6, 0))
    botao(grade_b, "Prévia antes/depois (1 foto)", acao_previa).grid(
        row=1, column=0, sticky="ew", padx=(0, 6), pady=(8, 0))
    botao(grade_b, "Pausar / Continuar", acao_pausar).grid(
        row=1, column=1, sticky="ew", padx=3, pady=(8, 0))
    botao(grade_b, "Cancelar",
          lambda: proc_ref["proc"] and proc_ref["proc"].cancelar.set()).grid(
              row=1, column=2, sticky="ew", padx=(6, 0), pady=(8, 0))
    botao(grade_b, "Instalar GFPGAN (opcional, rosto em foto real)",
          acao_gfpgan).grid(row=2, column=0, columnspan=3, sticky="ew",
                            pady=(8, 0))

    # ---------- registro ----------
    frm4 = cartao(corpo, "REGISTRO")
    caixa_log = tk.Frame(frm4, bg=COR["cartao"]); caixa_log.pack(fill="both", expand=True)
    caixa_log.columnconfigure(0, weight=1)
    txt = tk.Text(caixa_log, height=13, wrap="word", bg=COR["log_fundo"],
                  fg=COR["log_texto"], insertbackground=COR["log_texto"], relief="flat",
                  bd=0, font=("Consolas", 9), padx=8, pady=6,
                  highlightthickness=1, highlightbackground=COR["borda"])
    rol_log = ttk.Scrollbar(caixa_log, orient="vertical", command=txt.yview,
                            style="Orion.Vertical.TScrollbar")
    txt.configure(yscrollcommand=rol_log.set)
    txt.tag_configure("ok", foreground=COR["ok"])
    txt.tag_configure("erro", foreground=COR["erro"])
    txt.tag_configure("aviso", foreground=COR["aviso"])
    txt.grid(row=0, column=0, sticky="ew")
    rol_log.grid(row=0, column=1, sticky="ns")

    # ---------- troca de tema ao vivo ----------
    _fontes_originais = {}
    def aplicar_tema(nome):
        """Recolore a janela inteira para o tema escolhido, na hora, e
        salva a escolha. Mapeia cada cor da paleta antiga para a nova."""
        if nome not in TEMAS or nome == tema_atual["nome"]:
            return
        antiga = dict(COR); nova = TEMAS[nome]
        mapa = {antiga[k].lower(): nova[k] for k in nova if k in antiga}
        # So nomes canonicos: "background"/"foreground" sao apelidos de
        # bg/fg e remapeariam a cor recem-trocada (bug do tema Aurora).
        opcoes_cor = ("bg", "fg",
                      "activebackground", "activeforeground",
                      "insertbackground", "selectbackground",
                      "selectforeground", "selectcolor",
                      "highlightbackground", "highlightcolor",
                      "disabledforeground")
        import tkinter.font as tkfont
        def visitar(w):
            for opt in opcoes_cor:
                try:
                    atual = str(w.cget(opt)).lower()
                except Exception:
                    continue
                if atual in mapa:
                    try: w.configure(**{opt: mapa[atual]})
                    except Exception: pass
            # Terminal Cyber usa fonte mono; os outros restauram a original.
            try:
                fonte_atual = str(w.cget("font"))
            except Exception:
                fonte_atual = ""
            if fonte_atual:
                if id(w) not in _fontes_originais:
                    _fontes_originais[id(w)] = fonte_atual
                try:
                    if nome == "Terminal Cyber":
                        f = tkfont.Font(font=_fontes_originais[id(w)]).actual()
                        w.configure(font=("Consolas", f["size"],
                                          "bold" if f["weight"] == "bold" else "normal"))
                    else:
                        w.configure(font=_fontes_originais[id(w)])
                except Exception:
                    pass
            for filho in w.winfo_children():
                visitar(filho)
        visitar(root)
        COR.clear(); COR.update(nova)
        tema_atual["nome"] = nome
        aplicar_estilos()
        txt.tag_configure("ok", foreground=COR["ok"])
        txt.tag_configure("erro", foreground=COR["erro"])
        txt.tag_configure("aviso", foreground=COR["aviso"])
        try:
            ler_cfg()  # salva tema + escolhas atuais
        except Exception:
            salvo = carregar_config(); salvo["tema"] = nome; salvar_config(salvo)
        log(f"Tema aplicado: {nome} (fica salvo para a proxima vez).")

    ja_instalados = todos_motores_instalados()
    atualizar_estado_motores(ja_instalados, popup=False)
    log(f"{APP_NOME} versão {VERSAO}. "
        + ("✅ Motores já instalados ✓ — pronto para ampliar!"
           if ja_instalados else
           "Motores ainda não instalados: clique em \"Instalar motores\" "
           "e aguarde o aviso de conclusão.")
        + f" Pillow: {'ok' if pillow() else 'será instalado na primeira vez'}.")
    log("Freya no controle: " + ("modo automático ligado, decisões foto a foto no registro." if var_freya.get() else "modo automático desligado, opções manuais valem.") + " Originais nunca são mexidos.")
    log("Conselho da Freya na nuvem: " + ("ligado (só texto, sob clique; foto nunca sobe)." if var_nuvem.get() else "desligado por padrão — nada sai do seu PC."))
    drenar()
    if os.environ.get("ORION_TESTE_INSTALAR"):
        root.after(300, acao_instalar)
        root.after(8000, root.destroy)
    if os.environ.get("ORION_TESTE_ROLAR"):
        root.after(900, lambda: tela.yview_moveto(1.0))
    if os.environ.get("ORION_TESTE_TROCAR_TEMA") in TEMAS:
        root.after(600, lambda: var_tema.set(os.environ["ORION_TESTE_TROCAR_TEMA"]))
    if os.environ.get("ORION_TESTE_GUI"):
        root.after(int(os.environ.get("ORION_TESTE_GUI_MS", "1200")), root.destroy)
    root.mainloop()


# ---------------- linha de comando ----------------
def main():
    ap = argparse.ArgumentParser(prog="Orion Ampliador 4K",
        description=f"{APP_NOME} v{VERSAO} — ampliação com IA local, lote sem limite.",
        epilog=("Importar a pasta toda: --entrada aceita uma pasta inteira e varre "
                "TODAS as subpastas, sem limite de imagens (arquivos que não são "
                "imagem são ignorados). Pode passar várias pastas e/ou fotos soltas "
                "de uma vez. Exemplo:\n"
                '  python "Orion Ampliador 4K.py" --entrada D:\\Fotos --saida D:\\Fotos4K\n'
                '  python "Orion Ampliador 4K.py" --entrada D:\\Fotos D:\\Outras --listar'))
    ap.add_argument("--ajuda", action="store_true", help="mostra esta ajuda")
    ap.add_argument("--instalar-motores", action="store_true", help="baixa motores/modelos oficiais")
    ap.add_argument("--instalar-gfpgan", action="store_true", help="instala PyTorch+GFPGAN (opcional, pesado)")
    ap.add_argument("--entrada", nargs="+",
                    help="pasta(s) INTEIRA(s) (varre todas as subpastas, sem limite) e/ou foto(s) solta(s)")
    ap.add_argument("--listar", action="store_true",
                    help="só importa e mostra quantas imagens/subpastas/tamanho, sem ampliar")
    ap.add_argument("--saida", help="pasta de saída (originais intactos)")
    ap.add_argument("--resolucao", default="4K (3840)", choices=list(RESOLUCOES),
                    help="resolução de saída (lado maior)")
    ap.add_argument("--custom", type=int, default=3840, help="lado maior personalizado em px")
    ap.add_argument("--orientacao", default=ORIENTACOES[0], choices=ORIENTACOES)
    ap.add_argument("--preenchimento", default=PREENCHIMENTOS[0], choices=PREENCHIMENTOS)
    ap.add_argument("--modelo", default=MODELOS_UI[0], choices=MODELOS_UI)
    ap.add_argument("--formato", default="JPG", choices=["JPG", "PNG"])
    ap.add_argument("--gfpgan", action="store_true", help="restaurar rosto (só foto real)")
    ap.add_argument("--freya", action="store_true", default=True,
                    help="modo automático Freya (padrão): decide foto a foto")
    ap.add_argument("--sem-freya", dest="freya", action="store_false",
                    help="desliga a Freya e usa as opções manuais")
    ap.add_argument("--detectar", metavar="FOTO", help="só detecta anime x foto e sai")
    args = ap.parse_args()
    if args.ajuda:
        ap.print_help(); return 0
    log = print
    if args.detectar:
        tipo, pontos, detalhes = detectar_tipo(args.detectar)
        print(f"{args.detectar}: {tipo} (pontos={pontos}; {detalhes})"); return 0
    if args.listar:
        if not args.entrada:
            print("Use --listar junto com --entrada PASTA."); return 2
        resumo = importar_entradas(args.entrada)
        for _, relativo in resumo["itens"]:
            print(relativo)
        print(f"Total: {resumo['quantidade']} imagem(ns) em {resumo['subpastas']} "
              f"subpasta(s), {resumo['tamanho_texto']}.")
        return 0
    if args.instalar_motores:
        try:
            if not garantir_pillow(log):
                print("❌ Não consegui instalar a biblioteca Pillow."); return 1
            instalar_motores(log)
        except Exception as e:
            print(f"❌ Não consegui baixar todos os motores: {e}")
            print("Confira a internet e tente de novo; o que já baixou não baixa outra vez.")
            return 1
        return 0
    if args.instalar_gfpgan:
        instalar_gfpgan_pytorch(log); return 0
    if args.entrada and args.saida:
        garantir_pillow(log)
        if not motores_prontos():
            instalar_motores(log)
        cfg = config_padrao()
        cfg.update(resolucao=args.resolucao, custom=args.custom, orientacao=args.orientacao,
                   preenchimento=args.preenchimento, modelo=args.modelo,
                   formato=args.formato, gfpgan=args.gfpgan, freya=args.freya)
        salvo = carregar_config()
        cfg["tema"] = salvo.get("tema", cfg["tema"])
        cfg["freya_nuvem_conselho"] = bool(
            salvo.get("freya_nuvem_conselho", False))
        salvar_config({**cfg, "entrada": args.entrada[0], "saida": args.saida})
        Processador(cfg, log).rodar_lote(args.entrada, args.saida)
        return 0
    gui()
    return 0

if __name__ == "__main__":
    sys.exit(main())
