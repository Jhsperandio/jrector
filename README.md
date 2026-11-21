# Jrector

**Jrector** é a versão pessoal e privada do Jcut, criada a partir do **Jcut 3.7.3**. É um programa para Windows que junta várias ferramentas de edição num só lugar e conversa direto com o **Adobe Premiere Pro** (pela extensão *Jrector Link*), com o **DaVinci Resolve** e com o **FilmCraft** (pelo canal de controle dele: abra o FilmCraft com `--control <porta>`). Ele fica rodando em segundo plano, com o ícone nos ícones ocultos da barra de tarefas.

Criado por **Jhsperandio**. Uso pessoal: as versões ficam no repositório privado [jrector-releases](https://github.com/Jhsperandio/jrector-releases), de onde o Jrector se atualiza sozinho.

## Funções

| Aba | O que faz |
| --- | --- |
| ✂ **Autocut** | Corta silêncios, respirações e repetições direto na sequência aberta (com backup opcional na pasta "Jrector" do projeto). Pode alinhar o corte a um roteiro. |
| ↓ **Downloader** | Baixa vídeos e áudios (yt-dlp) e já importa no editor. Com **✂ Trecho**, você assiste ao vídeo direto do YouTube, marca início e fim e baixa só esse pedaço. |
| ✦ **Finder** | Procura e aplica efeitos, transições e presets por atalho de teclado (F3), inclusive presets da Galeria. |
| ⚑ **CapMarker** | Marca os capítulos do vídeo na timeline, com uma cor por capítulo, opcionalmente alinhados ao roteiro. |
| ∿ **SpeedRamp** | Editor de curvas (estilo Easify) que aplica a curva nos keyframes do clipe selecionado. |
| ▦ **Galeria** | Biblioteca de presets (SFX, MOGRTs, vídeos, zooms, transições e camadas de ajuste) ligada à pasta **"Jrector Galeria"** do projeto. |
| ◐ **Color** | Copia a cor de um clipe do DaVinci para o Premiere: a cor vira um LUT renderizado pelo próprio DaVinci, fiel ao que ele mostra (na pasta **"LUTs DaVinci"** ao lado do projeto do Premiere), a prévia mostra o clipe do DaVinci com a cor e, embaixo, o clipe selecionado no Premiere como vai ficar; o clipe do Premiere ganha um Lumetri. Falta só escolher o LUT em Lumetri > Criativo > Aparência > Procurar… (o caminho já fica copiado). |
| ⛁ **Davinci BKP** | Organiza um vídeo do DaVinci como um projeto do Premiere: copia as mídias do projeto aberto (cartão da câmera, Desktop, Downloads, Epidemic Sound, prints) para a pasta padrão do vídeo (1. Projeto, 2. Brutas, 3. Assets, 4. Preview, 5. Finalizados, 6. Thumb), reaponta os clipes para as cópias, organiza os bins do Media Pool e exporta um `.drp` com tudo vinculado. Nunca move nem apaga os originais. Precisa do Resolve Studio com *Script externo: Local*. |

## Configurações

Botão direito na logo do Jrector (canto superior esquerdo) ou no ícone perto do relógio > **Configurações…**:

- **Idioma:** Português, English ou Español. A tradução fica em `autocut/assets/lang/<idioma>.json` e é aplicada aos textos da tela sem mudar o código, que continua em português (`autocut/i18n.py`). Textos novos precisam entrar nesses arquivos.
- **Tema:** Black (cinzas neutros, estilo Premiere), DaVinci (cinza médio com laranja) ou Liquid Glass (estilo Apple: painéis brancos, cantos bem redondos e borda de vidro). Os temas derivam dos cinzas do Black pela função `G()` em `autocut/app.py`.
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
| Atualização automática | jcut-releases | jrector-releases |

Os dados não são compartilhados: o Jrector começa com as configurações padrão. Para levar as do Jcut, copie o conteúdo de `%APPDATA%\AutoCut` para `%APPDATA%\Jrector` com os dois fechados. Os presets da Galeria precisam estar numa pasta **"Jrector Galeria"** ao lado do projeto (renomeie ou copie a "Jcut Galeria").

## Assinatura da extensão Jrector Link

O Premiere 26.5 em diante recusa extensões sem assinatura **mesmo com o modo de depuração do CEP ligado** (o `CEP12-PPRO.log`, na pasta temporária, mostra "Signature verification failed"). Por isso a Jrector Link é assinada, com um certificado autoassinado próprio (`CN=Joao Henrique Sperandio`, válido até 2036). O `.p12` e a senha ficam fora do git.

- **Ferramenta:** o `ZXPSignCmd.exe` da Adobe, de [Adobe-CEP/CEP-Resources › ZXPSignCMD › 4.1.103 › win64](https://github.com/Adobe-CEP/CEP-Resources/tree/master/ZXPSignCMD/4.1.103/win64). Em *Propriedades > Assinaturas Digitais*, o arquivo tem que mostrar a Adobe Inc.
- **Certificado novo** (só se perder o atual ou a senha): a senha é pedida na hora e não aparece na tela.
  ```powershell
  powershell -ExecutionPolicy Bypass -File build\new_cert.ps1 -Out C:\caminho\jrector-link.p12 -ZXPSignCmd C:\caminho\ZXPSignCmd.exe
  ```
- **Assinar de novo** sempre que mudar o `host.jsx`, o `index.html` ou o `manifest.xml` (suba antes a versão no `CSXS\manifest.xml`). Também pede a senha na hora e grava a assinatura em `autocut\assets\premiere_ext\META-INF`, que vai para o git:
  ```powershell
  powershell -ExecutionPolicy Bypass -File build\sign_extension.ps1 -Cert C:\caminho\jrector-link.p12 -ZXPSignCmd C:\caminho\ZXPSignCmd.exe
  ```

O modo de depuração do CEP ainda ajuda no Premiere 2025 e anteriores, enquanto você mexe na extensão:

```powershell
9..14 | ForEach-Object { reg add "HKCU\Software\Adobe\CSXS.$_" /v PlayerDebugMode /t REG_SZ /d 1 /f }
```

## Instalação

1. Gere o instalador (veja [Build](#build)) e rode o `build\out\Jrector-Setup.exe`.
2. Ele instala o Jrector (sem pedir administrador), a extensão *Jrector Link*, o ffmpeg e o node, e cria os atalhos.
3. No Premiere, abra **Janela > Extensões > Jrector Link**. No DaVinci, ative *Preferências > Sistema > Geral > Script externo: Local*.

## Atualização automática

O Jrector confere sozinho se há uma versão nova nas Releases do **jrector-releases** (20 segundos depois de abrir e a cada 6 horas; também pelo ícone perto do relógio > **Procurar atualizações**). Quando há, ele mostra as novidades e pergunta se quer atualizar; aceitando, baixa o instalador, fecha, instala por cima e abre de novo. "Depois" só volta a perguntar daquela versão na próxima vez que o Jrector abrir.

As versões ficam num repositório separado do código de propósito: o token **só de leitura** que vai dentro do Jrector enxerga apenas o jrector-releases (os instaladores), nunca este código. Sem o token, o atualizador fica desligado.

## Desenvolvimento

| Pasta / arquivo | O que é |
| --- | --- |
| `autocut/` | Código (Python + Tkinter). `jrector.py` é a janela com as abas; cada aba tem o seu módulo (`app.py` Autocut, `downloader.py`, `finder.py`, `capmarker.py`, `ramp.py`, `gallery.py`). |
| `autocut/link.py` | Conversa com o Premiere (extensão *Jrector Link*, porta local) e com o DaVinci (API de scripts). |
| `autocut/filmcraft.py` | Conversa com o FilmCraft pelo canal de controle (porta e credencial do `control.json` na pasta de dados do FilmCraft). |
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
| Token do atualizador: token *fine-grained* do GitHub só com **Contents: Read-only** no `jrector-releases` | `%APPDATA%\Jrector\update_token.txt` (sem ele, o `build.ps1` para logo no início) |

```powershell
.venv\Scripts\Activate.ps1
powershell -ExecutionPolicy Bypass -File build\build.ps1 -Ffmpeg "$env:LOCALAPPDATA\Programs\Jcut\ffmpeg"
```

O resultado é `build\out\Jrector-Setup.exe`. Antes de um build novo, suba o número em `autocut/version.py` e anote a mudança no `CHANGELOG.md`. O token entra no build e é apagado de `autocut\assets` logo depois, mesmo se o PyInstaller falhar; o `.gitignore` bloqueia `update_token.txt`.

**Publicar:** em [jrector-releases › Draft a new release](https://github.com/Jhsperandio/jrector-releases/releases/new), crie a tag `vX.Y.Z` com o título `Jrector X.Y.Z`, cole as notas da versão do `CHANGELOG.md` (elas aparecem na janela de atualização) e anexe o `Jrector-Setup.exe` com esse nome. O atualizador lê a release marcada como *Latest*.
