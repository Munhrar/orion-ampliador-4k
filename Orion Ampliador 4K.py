#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Orion Ampliador 4K — ampliação de imagens com IA, 100% local.
Código original nosso. Motores abertos baixados das fontes oficiais:
  - Real-ESRGAN (xinntao, BSD-3): anime + foto, via ncnn/Vulkan na GPU.
  - GFPGAN (TencentARC, Apache-2.0): restaurador de rosto opcional (PyTorch).
Sem telemetria, sem upload. Suas fotos nunca saem do seu PC.
"""
import argparse, csv, hashlib, json, math, os, platform, queue, shutil
import subprocess, sys, threading, time, urllib.request, warnings, zipfile
from pathlib import Path

VERSAO = "27/12/2026 22:19"
APP_NOME = "Orion Ampliador 4K"
# No .exe (PyInstaller) os motores/config ficam ao lado do executavel,
# nao na pasta temporaria de extracao.
BASE = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent)
MOTORES = BASE / "motores"
MODELOS_PYTORCH = MOTORES / "modelos-pytorch"
CONFIG_ARQ = BASE / "orion-ampliador-config.json"
EXTENSOES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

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
                       check=True, capture_output=True, text=True, timeout=600)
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
        p = subprocess.Popen(c, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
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

    def assinatura(self):
        c = self.cfg
        return "|".join(str(c[k]) for k in ("resolucao", "custom", "orientacao",
                        "preenchimento", "modelo", "formato", "gfpgan"))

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
                self.log(f"  ✗ erro em {relativo}: {e}")
            self.progresso(i, total, str(relativo))
        self.log(f"Fim: {feitas} ampliada(s), {puladas} pulada(s) (já feitas), "
                 f"{suspeitas} para revisar, {erros} erro(s), de {total}.")
        return {"feitas": feitas, "puladas": puladas, "suspeitas": suspeitas,
                "erros": erros, "total": total}

    def processar_uma(self, origem, destino):
        pil = pillow()
        if not pil:
            raise RuntimeError("Pillow não instalado (necessário para tamanho exato).")
        Image, _, _ = pil
        destino.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(origem) as im0:
            w, h = im0.size
        # modelo: automático detecta sozinho, foto a foto
        if self.cfg["modelo"].startswith("Automático"):
            tipo, pontos, detalhes = detectar_tipo(origem)
            self.log(f"Detectado: {origem.name} -> {'ANIME/desenho' if tipo=='anime' else 'FOTO real'} ({detalhes})")
        elif self.cfg["modelo"].startswith("Anime"):
            tipo = "anime"
        else:
            tipo = "foto"
        modelo_ncnn = "realesrgan-x4plus-anime" if tipo == "anime" else "realesrgan-x4plus"
        alvo_w, alvo_h = tamanho_final(w, h, self.cfg["resolucao"], self.cfg["custom"],
                                       self.cfg["orientacao"])
        tmp = destino.with_suffix(".tmp.png")
        precisa_ia = max(w, h) < max(alvo_w, alvo_h)
        if precisa_ia:
            motor = caminho_motor()
            if not motor.exists():
                raise RuntimeError("Motor não instalado. Clique em 'Instalar motores' primeiro.")
            cmd = [str(motor), "-i", str(origem), "-o", str(tmp), "-n", modelo_ncnn,
                   "-s", "4", "-t", "256", "-f", "png"]
            if str(motor).endswith(".py"):
                cmd = [sys.executable] + cmd
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600,
                               cwd=str(motor.parent))
            if r.returncode != 0 or not tmp.exists():
                raise RuntimeError(f"motor falhou: {(r.stderr or r.stdout)[-300:]}")
            base = Image.open(tmp).convert("RGB")
        else:
            self.log(f"  {origem.name} já é grande ({w}x{h}); só ajustando enquadramento.")
            base = Image.open(origem).convert("RGB")
        if self.cfg.get("gfpgan") and tipo == "foto":
            base = self.aplicar_gfpgan(base, origem.name)
        # tamanho exato + orientação/preenchimento (IA já rodou antes)
        if self.cfg["orientacao"].startswith("Original"):
            final = base.resize((alvo_w, alvo_h), Image.LANCZOS)
        else:
            final = enquadrar(base, alvo_w, alvo_h, self.cfg["preenchimento"])
        if destino.suffix.lower() == ".jpg":
            final.save(destino, "JPEG", quality=97, subsampling=0)
        else:
            final.save(destino, "PNG", optimize=True)
        tmp.unlink(missing_ok=True)
        # confere a ampliação em si (antes do enquadramento mudar a proporção)
        dif, ssim = conferir(origem, base)
        suspeita = ssim < 0.55 or dif > 28
        self.log(f"  ✓ {origem.name} {w}x{h} -> {alvo_w}x{alvo_h} [{tipo}] dif={dif} ssim={ssim}")
        return {"tipo": tipo, "dif": dif, "ssim": ssim, "suspeita": suspeita,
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
            "entrada": "", "saida": "", "tema": "Neon Espacial Orion"}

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
LOGO_B64 = ("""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""")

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
    try:
        logo_img = tk.PhotoImage(data=LOGO_B64)
        root.iconphoto(True, logo_img)
    except Exception:
        logo_img = None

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
                   "nada sai do seu PC", ("Segoe UI", 10), "suave",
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
             "tema": var_tema.get()}
        salvar_config(c); return c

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
                log(f"Prévia salva em {destino}. Abra para comparar antes/depois.")
                mostrar_previa(Path(arq), destino)
            except Exception as e:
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
                proc.rodar_lote(entradas, var_saida.get())
            except Exception as e:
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
    log("Automático detecta sozinho se cada foto é anime ou foto real. Originais nunca são mexidos.")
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
                   formato=args.formato, gfpgan=args.gfpgan)
        cfg["tema"] = carregar_config().get("tema", cfg["tema"])
        salvar_config({**cfg, "entrada": args.entrada[0], "saida": args.saida})
        Processador(cfg, log).rodar_lote(args.entrada, args.saida)
        return 0
    gui()
    return 0

if __name__ == "__main__":
    sys.exit(main())
