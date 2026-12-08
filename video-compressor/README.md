# Compressor de Vídeo

Reduz um vídeo para o tamanho que você quiser (ex: **70 MB → 35 MB**).

## Instalação

1. Instale o [Python 3](https://www.python.org/downloads/) (no Windows, marque *"Add Python to PATH"*).
2. Instale o FFmpeg — escolha **uma** opção:
   - `pip install imageio-ffmpeg` (mais fácil), ou
   - Windows: `winget install ffmpeg` · macOS: `brew install ffmpeg` · Linux: `sudo apt install ffmpeg`

## Uso

**Com janela (interface gráfica):**

```
python compressor.py
```

Clique em *Escolher…*, selecione o vídeo, digite o tamanho final em MB e clique em *Comprimir*.

**Pelo terminal:**

```
python compressor.py meu_video.mp4 35
python compressor.py meu_video.mp4 35 -o resultado.mp4
```

## Como funciona

- Calcula o bitrate exato para caber no tamanho: `bitrate = tamanho ÷ duração` (menos o áudio).
- Codifica em H.264 com **duas passadas**, o método mais preciso para acertar o tamanho.
- Se o alvo for muito pequeno, diminui a resolução (1080p → 720p → 480p…) para manter a imagem nítida.
- Se o arquivo final passar do alvo, refaz automaticamente com um bitrate um pouco menor.

## Versão para celular (navegador)

`web/index.html` é uma página única que comprime o vídeo no próprio aparelho (WebCodecs),
sem enviar nada para servidor. Funciona no Chrome (Android) e no Safari (iOS 17+).
`web/app.html` é o código-fonte; `web/build.py` embute as bibliotecas
(mp4box.js 0.5.2 e mp4-muxer 5.2.2) e gera o `index.html`.
