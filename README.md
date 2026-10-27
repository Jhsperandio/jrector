# Jrector

**Jrector** é a versão pessoal e privada do Jcut, criada a partir do **Jcut 3.7.3**. É um programa para Windows que junta várias ferramentas de edição num só lugar e conversa direto com o **Adobe Premiere Pro** (pela extensão *Jrector Link*) e com o **DaVinci Resolve**. Ele fica rodando em segundo plano, com o ícone nos ícones ocultos da barra de tarefas.

Criado por **Jhsperandio**. Uso pessoal: não há releases públicas nem atualização automática.

## Funções

| Aba | O que faz |
| --- | --- |
| ✂ **Autocut** | Corta silêncios, respirações e repetições direto na sequência aberta (com backup opcional na pasta "Jrector" do projeto). Pode alinhar o corte a um roteiro. |
| ↓ **Downloader** | Baixa vídeos e áudios (yt-dlp) e já importa no editor. Com **✂ Trecho**, você assiste ao vídeo direto do YouTube, marca início e fim e baixa só esse pedaço. |
| ✦ **Finder** | Procura e aplica efeitos, transições e presets por atalho de teclado (F3), inclusive presets da Galeria. |
| ⚑ **CapMarker** | Marca os capítulos do vídeo na timeline, com uma cor por capítulo, opcionalmente alinhados ao roteiro. |
| ∿ **SpeedRamp** | Editor de curvas (estilo Easify) que aplica a curva nos keyframes do clipe selecionado. |
| ▦ **Galeria** | Biblioteca de presets (SFX, MOGRTs, vídeos, zooms, transições e camadas de ajuste) ligada à pasta **"Jrector Galeria"** do projeto. |

## Configurações

Botão direito na logo do Jrector (canto superior esquerdo) ou no ícone perto do relógio > **Configurações…**:

- **Idioma:** Português, English ou Español. A tradução fica em `autocut/assets/lang/<idioma>.json` e é aplicada aos textos da tela sem mudar o código, que continua em português (`autocut/i18n.py`). Textos novos precisam entrar nesses arquivos.
- **Tema:** Black (cinzas neutros, estilo Premiere), DaVinci (cinza médio com laranja) ou Liquid Glass (claro e prateado, estilo Apple, com cantos em pílula, borda de vidro e janela levemente transparente). Os temas derivam dos cinzas do Black pela função `G()` em `autocut/app.py`.
- **Tamanho da interface:** Pequeno, Médio ou Grande (escala das fontes, ícones e janela).

As escolhas ficam em `settings.json` na pasta de dados e valem quando o Jrector reinicia (a janela oferece **Reiniciar agora**).

## Convive com o Jcut

O Jrector foi separado do Jcut para os dois poderem ficar instalados na mesma máquina:

| | Jcut | Jrector |
| --- | --- | --- |
| Programa | `%LOCALAPPDATA%\Programs\Jcut` | `%LOCALAPPDATA%\Programs\Jrector` |
| Dados (configurações, modelos, cache) | `%APPDATA%\AutoCut` | `%APPDATA%\Jrector` |
| Registro | `HKCU\Software\Jcut` | `HKCU\Software\Jrector` |
| Extensão do Premiere | `AutoCutLink` (`com.stlflix.autocutlink`) | `JrectorLink` (`com.jhsperandio.jrectorlink`) |
| Portas locais | 47321–47323 | 47331–47333 |
| Pasta da Galeria no projeto | "Jcut Galeria" | "Jrector Galeria" |
| Atualização automática | jcut-releases | desligada |

Os dados não são compartilhados: o Jrector começa com as configurações padrão. Para levar as do Jcut, copie o conteúdo de `%APPDATA%\AutoCut` para `%APPDATA%\Jrector` com os dois fechados. Os presets da Galeria precisam estar numa pasta **"Jrector Galeria"** ao lado do projeto (renomeie ou copie a "Jcut Galeria").

## A extensão Jrector Link não é assinada

A extensão mudou de nome, de ID e de portas, então a assinatura do Jcut Link não vale para ela. O Premiere só carrega extensões sem assinatura com o modo de depuração do CEP ligado. Rode uma vez (de CSXS.9 a CSXS.12 cobre o Premiere 2020 em diante):

```powershell
9..12 | ForEach-Object { reg add "HKCU\Software\Adobe\CSXS.$_" /v PlayerDebugMode /t REG_SZ /d 1 /f }
```

Reinicie o Premiere depois. Se um dia quiser assinar, o `build\sign_extension.ps1` faz isso com o seu certificado (`$env:JRECTOR_CERT_PASSWORD` com a senha).

## Instalação

1. Gere o instalador (veja [Build](#build)) e rode o `build\out\Jrector-Setup.exe`.
2. Ele instala o Jrector (sem pedir administrador), a extensão *Jrector Link*, o ffmpeg e o node, e cria os atalhos.
3. No Premiere, abra **Janela > Extensões > Jrector Link**. No DaVinci, ative *Preferências > Sistema > Geral > Script externo: Local*.

Para atualizar, gere um build novo e instale por cima.

## Desenvolvimento

| Pasta / arquivo | O que é |
| --- | --- |
| `autocut/` | Código (Python + Tkinter). `jrector.py` é a janela com as abas; cada aba tem o seu módulo (`app.py` Autocut, `downloader.py`, `finder.py`, `capmarker.py`, `ramp.py`, `gallery.py`). |
| `autocut/link.py` | Conversa com o Premiere (extensão *Jrector Link*, porta local) e com o DaVinci (API de scripts). |
| `autocut/paths.py` | Pasta de dados (configurações, modelos do Whisper, cache) e a mudança dela de lugar. |
| `autocut/assets/premiere_ext/` | A extensão *Jrector Link* do Premiere (`host.jsx` faz o trabalho na timeline). |
| `autocut/installer.py` | O instalador (`Setup.pyw`): extrai o pacote, instala a extensão, cria atalhos e registra no Windows. |
| `autocut/version.py` | O número da versão. |
| `build/` | Receitas do PyInstaller e scripts para gerar o instalador e assinar a extensão. |
| `Jrector.pyw`, `Setup.pyw` | Pontos de entrada do programa e do instalador. |

### Rodar a partir do código

```powershell
py -3.13 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\pythonw Jrector.pyw
```

Use o Python 3.13: a API de scripts do DaVinci Resolve 20.3 (`fusionscript.dll`) derruba o Python 3.12. Rodando pelo código, o `ffmpeg.exe`/`ffprobe.exe` e o `node.exe` precisam estar no PATH; o Jrector instalado usa os que vêm na pasta dele.

Ao abrir, o Jrector copia a extensão de `autocut/assets/premiere_ext/` para `%APPDATA%\Adobe\CEP\extensions\JrectorLink` sempre que ela mudou. Mudou o `host.jsx`: basta reabrir o Jrector. Mudou o `index.html` ou o `manifest.xml`: reabra o Jrector e reinicie o Premiere.

## Build

| Item | Onde o build procura |
| --- | --- |
| Python 3.13 (64 bits) + `.venv` com o `requirements.txt` | `python` e `pyinstaller` no PATH: ative o `.venv` antes |
| Node.js | `node.exe` no PATH |
| ffmpeg para Windows (`ffmpeg.exe` e `ffprobe.exe`) | Pasta passada em `-Ffmpeg` (padrão `C:\Jcut\ffmpeg`; serve a do Jcut instalado, `%LOCALAPPDATA%\Programs\Jcut\ffmpeg`) |

```powershell
.venv\Scripts\Activate.ps1
powershell -ExecutionPolicy Bypass -File build\build.ps1 -Ffmpeg "$env:LOCALAPPDATA\Programs\Jcut\ffmpeg"
```

O resultado é `build\out\Jrector-Setup.exe`. Antes de um build novo, suba o número em `autocut/version.py` e anote a mudança no `CHANGELOG.md`.
