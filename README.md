<p align="center">
  <img src="banner.png" alt="Orion Ampliador 4K — Amplie suas fotos com IA local, lote sem limite, até 8K" width="100%">
</p>

Ampliação de imagens com IA, **100% local no seu PC**. Sem limite de fotos
e sem telemetria: suas fotos nunca saem do computador.

**Versão atual: v1.4** — com o **Conselho da Freya na nuvem** (opcional e
desligado por padrão): conselho em texto, automático e gratuito, sem conta
e sem chave. A foto nunca sobe; veja a seção própria abaixo.

Feito para lotes grandes (centenas ou milhares de imagens): importa a pasta
inteira com todas as subpastas, detecta sozinho se cada foto é anime/desenho
ou foto real, amplia com o modelo certo na placa de vídeo e confere o
resultado contra o original para marcar possíveis distorções.

## Destaques

- **Lote sem limite** — importa pasta toda (com subpastas), várias pastas e
  fotos soltas na mesma fila; pausa, cancela e **retoma de onde parou**
  (pula as já feitas). Originais nunca são mexidos.
- **Detecção automática anime × foto**, foto a foto, escolhendo o modelo
  Real-ESRGAN adequado para cada uma.
- **Resolução à escolha**: Full HD 1920, 2K/QHD 2560, **4K 3840 (padrão)**,
  8K 7680, 2x, 4x ou personalizada (lado maior em pixels).
- **Orientação exata no pixel**: original, paisagem 16:9 (4K = 3840×2160) ou
  retrato 9:16 (4K = 2160×3840), com preenchimento por fundo desfocado
  (não corta nada), corte central ou bordas estendidas.
- **Conferência anti-distorção**: compara o resultado reduzido com o
  original (diferença média + SSIM) e lista as suspeitas em
  `relatorio-revisao.csv`, sem apagar nada.
- **5 temas** com seletor na tela, troca instantânea e escolha salva:
  Neon Espacial Orion, Vidro Aurora, Preto Premium, Terminal Cyber e
  Claro Elegante.
- **Prévia antes/depois** de 1 foto antes de soltar o lote inteiro.
- Roda leve na GPU via **ncnn/Vulkan** (testado numa RTX 2060 de 6 GB:
  ~0,8 GB de VRAM, PC livre para usar enquanto converte).
- **Automático Freya (local)**: analisa cada foto no seu PC e escolhe
  modelo, resolução, orientação e ajustes, foto a foto, com a decisão
  mostrada no registro. Desligável a qualquer momento.
- **Conselho da Freya na nuvem (opcional, desligado por padrão)**: só
  conselho em texto — explicar o relatório do lote, recomendar
  tamanho/formato pelo destino e traduzir um erro em passo a passo.
  Automático e gratuito, **sem conta, sem chave e sem configurar nada**;
  a ampliação continua 100% local e a foto nunca é enviada.

## Conselho da Freya na nuvem (opcional, v1.4)

É um conselho em texto, separado do Automático Freya local. Ele **não
amplia, não decide modelo/resolução por você e não toca no lote** — a
ampliação segue 100% local, na sua placa de vídeo.

- **Desligado por padrão.** Sem você ligar a opção
  "Conselho da Freya na nuvem (opcional)" e clicar em um botão, nenhuma
  chamada de rede acontece. Ao ligar, o programa mostra o aviso de
  privacidade antes de qualquer envio.
- **Sua foto nunca sobe.** O que pode ir, só sob clique, é um texto
  curto: as contagens do lote (feitas/puladas/suspeitas/erros, sem nome
  de arquivo), o destino que você digitar (ex.: "wallpaper 16:9") com as
  escolhas da tela, ou a mensagem de erro sem caminhos pessoais.
- **Automático e gratuito, sem chave**: você não cria conta, não cola
  chave e não configura nada — o serviço do Orion guarda as chaves no
  servidor. Vai apenas um identificador anônimo de instalação, gerado no
  seu aparelho, para contar o limite gratuito por instalação. O texto
  enviado não fica guardado no serviço.
- **Limites honestos**: é um serviço gratuito, então há limite de
  pedidos por dia por instalação e ele pode estar indisponível ou
  demorar; o conselho é uma sugestão e pode errar. Se falhar, o programa
  avisa em português simples e a ampliação continua normal, sem a nuvem.
  Desligando a opção, nada sai do seu PC.

## Como usar

### Opção 1 — pacote pronto (sem instalar Python)

Na página de **Releases**, baixe o pacote do seu sistema da v1.4
(`Orion-Ampliador-4K-Windows.zip`, `Orion-Ampliador-4K-macOS.zip` ou
`Orion-Ampliador-4K-Linux.zip`), descompacte e abra o programa. O ícone é
o emblema Orion padrão, o mesmo de todos os aplicativos Orion.

### Opção 2 — Python

Requer Python 3.10+. Mantenha os dois arquivos juntos na mesma pasta
(`Orion Ampliador 4K.py` e `freya_nuvem_ampliador.py`):

```bash
python "Orion Ampliador 4K.py"
```

Na primeira vez, clique em **Instalar motores**: o programa baixa os
motores oficiais (Real-ESRGAN ncnn/Vulkan + modelos, com conferência
SHA-256) mostrando o progresso de cada um e avisa quando **todos**
estiverem instalados. Depois disso funciona offline.

1. **IMPORTAR PASTA TODA** e escolha a pasta (entra tudo, com subpastas).
2. Escolha a pasta de saída, resolução e orientação.
3. **AMPLIAR LOTE** — pode pausar, fechar no meio e continuar depois.

### Linha de comando

```bash
python "Orion Ampliador 4K.py" --ajuda
python "Orion Ampliador 4K.py" --entrada D:\Fotos --saida D:\Fotos4K --orientacao "Paisagem 16:9"
python "Orion Ampliador 4K.py" --entrada D:\Fotos --listar   # só confere a importação
python "Orion Ampliador 4K.py" --detectar foto.jpg           # anime ou foto?
```

## Motores (baixados das fontes oficiais na 1ª execução)

| Motor | Uso | Licença |
|---|---|---|
| [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) ncnn/Vulkan (`realesrgan-x4plus-anime`, `realesrgan-x4plus`) | ampliação anime e foto na GPU | BSD-3-Clause |
| `realesr-general-x4v3.pth` (+ wdn) | modelo de foto leve | BSD-3-Clause |
| [GFPGAN](https://github.com/TencentARC/GFPGAN) v1.4 (opcional, pesado) | restauração de rosto em foto real | Apache-2.0 |

O GFPGAN é opcional e vem desligado: exige PyTorch (download pode passar
de 2 GB) e só é usado em foto real, nunca em anime.

## Limites honestos

A IA **inventa** os detalhes que faltam — ela não recupera a foto original,
ela adivinha o que provavelmente estava ali. Erro zero não existe em nenhum
programa: foto muito pequena ou borrada pode ganhar detalhe falso e texto
pode sair deformado. Por isso existem a prévia antes/depois e o relatório
de revisão. E 8K a partir de foto pequena só pesa no disco: para lote
grande, 4K é o ponto certo. O conselho da Freya na nuvem também não é
infalível: é sugestão em texto, com limite gratuito diário, e pode estar
indisponível — ele nunca substitui a prévia nem a sua conferência.

## Requisitos

- Windows 10/11 (Linux/macOS também funcionam via Python)
- Placa de vídeo com Vulkan (RTX 2060 ou similar serve bem)
- Internet na primeira instalação dos motores; depois, só se você ligar
  o conselho opcional da Freya na nuvem e clicar em um botão dele
- Python 3.10+ apenas se for rodar pelo código-fonte

## Licença

O código deste repositório é MIT (veja [LICENSE](LICENSE)). Os motores e
modelos de terceiros baixados pelo programa mantêm suas próprias licenças
(BSD-3-Clause do Real-ESRGAN, Apache-2.0 do GFPGAN), conforme a tabela
acima.
