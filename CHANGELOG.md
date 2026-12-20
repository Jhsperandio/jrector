# Changelog

Mudanças do Jrector. O formato segue o [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e as versões seguem o [Versionamento Semântico](https://semver.org/lang/pt-BR/).

## [Não lançado]

## [3.21.1] - 2026-12-20

### Mudado
- **Seletor de editor com visual novo.** O menu da cápsula do status (Automático, Premiere, DaVinci) deixou de ser uma caixa quadrada: agora é um pop-up de cantos arredondados, com ✓ na opção escolhida e uma bolinha verde no editor conectado. Fecha ao clicar fora, com Esc ou clicando de novo na cápsula.

## [3.21.0] - 2026-12-20

### Adicionado
- **Botão “Forçar conexão” ao lado do status.** O ↻ no canto de cima, junto da cápsula verde/vermelha, conecta ao DaVinci na hora: pula a espera de 20 s depois de o DaVinci abrir e o intervalo entre tentativas, esquece a conexão antiga e testa a API de scripts de novo. Um aviso diz o resultado (conectado, DaVinci fechado, sem projeto aberto, scripts desligados…) e o balão da cápsula passa a explicar por que não conectou.

### Adicionado (editor)
- **Escolher o editor na cápsula do status.** Clique na cápsula (“Pr”/“Dv”) e escolha Automático (o que estiver aberto, como antes), só Premiere ou só DaVinci. Com um editor escolhido, o Autocut, o Downloader e as outras telas ignoram o outro; a escolha fica salva.

### Mudado
- **Conexão com o DaVinci mais robusta.** O Jrector acha o DaVinci mesmo instalado fora da pasta padrão (usa o caminho do Resolve.exe aberto e respeita `RESOLVE_SCRIPT_LIB`/`RESOLVE_SCRIPT_API`), detecta o processo sem abrir o `tasklist` a cada 2 s, não pisca “desconectado” numa falha passageira (mantém a última leitura por até 3 tentativas) e diferencia “DaVinci no Gerenciador de Projetos” de “scripts desligados”.

- **Instalador bem menor.** O pacote levava o `ffplay.exe` (~230 MB, o Jrector nunca o usa): agora só vão o `ffmpeg.exe` e o `ffprobe.exe` (a instalação perde ~230 MB e o instalador também). O pacote é compactado no nível máximo, e o build deixa de empacotar as bibliotecas de arrastar-e-soltar de Linux/macOS/Windows ARM e o `hf_xet`, que o Jrector não usa.

### Removido
- **FilmCraft.** O Jrector não conversa mais com o FilmCraft: saíram o módulo `filmcraft.py`, o editor “FilmCraft” do ⇄, os itens dele no Finder (efeitos, transições, presets e looks), a cor no Lumetri dele, o ease do SpeedRamp, a Galeria, o Downloader e o Ctrl+V de prints. Atalhos do Finder que eram do FilmCraft são descartados ao abrir.

## [3.20.1] - 2026-12-16

### Corrigido
- **Downloader: vídeos do YouTube voltaram a baixar.** O YouTube mudou o player e o yt-dlp do Jrector não resolvia mais o desafio dele (formatos sumiam). Atualizados o yt-dlp (2026.12.12) e o resolvedor de desafios yt-dlp-ejs (0.9.0).

### Adicionado
- **Downloader: Login do YouTube.** Quando o YouTube pede para confirmar que não é um robô, escolha em Download › Login do YouTube o navegador em que você está logado (Firefox, Chrome, Edge, Brave ou Opera): o Jrector usa esse login para ler e baixar o vídeo. O erro do YouTube agora aparece em português, dizendo o que fazer.

## [3.20.0] - 2026-11-26

### Mudado
- **Color: o DaVinci não é mais interrompido sozinho.** Ao abrir o DaVinci com o Jrector aberto, ou ao escolher um clipe na tela Color, o Jrector só lista os clipes: não troca a página nem a timeline do DaVinci e não importa as imagens de cores. A cor só é lida no DaVinci quando você clica em **Atualizar cor** ou **Copiar cor**; até lá, a prévia mostra o aviso.

### Removido
- **Davinci BKP e CapMarker.** As duas telas saíram do Jrector: não aparecem mais na barra de cima, nos Ajustes nem no menu do ícone perto do relógio, e o código delas foi apagado. As pastas e os marcadores que elas já criaram nos seus projetos continuam como estão.

## [3.19.1] - 2026-11-25

### Corrigido
- **Finder: Ctrl+Espaço não abria a busca desde a 3.16.** A parte que escuta o atalho avisava a janela antes de ela terminar de abrir; o aviso dava erro e derrubava essa parte, e o Windows soltava o atalho. Agora os avisos esperam numa fila que a janela lê, e um erro neles não derruba mais o atalho. O mesmo vale para as teclas de presets.

## [3.19.0] - 2026-11-21

### Adicionado
- **Davinci BKP.** Tela nova que organiza um vídeo do DaVinci como se ele tivesse um arquivo de projeto igual ao do Premiere. **Criar estrutura** monta a pasta do vídeo (1. Projeto, 2. Brutas, 3. Assets com SFX, Trilha, Prints e Capturas de tela, 4. Preview, 5. Finalizados e 6. Thumb) sem mexer no que já existe. Em **Onde salvar** você escolhe a pasta dos vídeos: o BKP cria dentro dela a pasta do vídeo com o nome do projeto (ou outro nome, digitado na seção Mídias) e as pastas padrão; se a pasta escolhida já tem a estrutura, ele usa ela direto. **Analisar** lista as mídias do projeto aberto por categoria (Locução, Câmera, Trilha, SFX, Print, Captura de tela, Não classificado), com a troca de categoria em cada item e os offline à parte. **Fazer BKP** exporta antes um `_antes_do_bkp` em 1. Projeto › Backup, copia cada arquivo (nunca move) para a pasta da categoria conferindo o tamanho, reaponta o clipe no DaVinci, organiza os bins (Projeto/Locução, Brutas, Assets/…, Timelines), apaga só os bins antigos que ficaram vazios e exporta o `.drp` do projeto em 1. Projeto. As locuções vão para 1. Projeto › <projeto> › Capture › <timeline>, a mesma pasta que o DaVinci cria ao gravar. A cada BKP o `.drp` do projeto é substituído, e o de antes vai para 1. Projeto › Backup com a data dele. Arquivo igual já no destino é reaproveitado; com o mesmo nome e outro tamanho, vira “nome (2)”. Rodar de novo não duplica arquivos nem bins. Precisa do Resolve Studio com Script externo: Local; a pasta onde o DaVinci grava as locuções novas continua sendo escolhida no próprio DaVinci.

## [3.18.0] - 2026-11-20

### Adicionado
- **Downloader: escolher pasta e abrir pasta.** Na seção Download, a linha "Pasta" mostra onde o arquivo vai ser salvo (a pasta do projeto quando a sincronização está ligada), com um botão para escolher outra pasta e outro para abrir a pasta no Explorer. A pasta escolhida fica guardada na hora.

## [3.17.0] - 2026-11-18

### Mudado
- **Finder: a busca abre só com a barra de pesquisa.** A lista aparece quando você começa a digitar (os recentes não aparecem mais com o campo vazio). O painel tem cantos bem arredondados com a borda lisa (sem serrilhado) e uma sombra suave, no visual do Spotlight.

## [3.16.1] - 2026-11-18

### Corrigido
- **Finder: o atalho voltava a não abrir a busca depois de uma atualização.** Se o Windows recusa a combinação na hora em que o Jrector abre (a cópia anterior ainda fechando, por exemplo), o Jrector tenta de novo a cada 3 segundos até conseguir, em vez de ficar sem atalho até ser reaberto.

## [3.16.0] - 2026-11-18

### Adicionado
- **Ajustes: escolher as abas.** Na engrenagem, a seção Abas tem um interruptor para cada tela (Autocut, Color, SpeedRamp, Downloader, Galeria e CapMarker): a desligada sai da barra de cima, e a barra encolhe. A escolha fica salva; a engrenagem aparece sempre.
- **Color: botão Atualizar cor.** Ao lado de Copiar cor, lê de novo a lista de clipes e a cor do clipe escolhido no DaVinci (depois de mexer na grade). A cor nova fica pronta em segundo plano, e o Copiar cor seguinte já usa ela, sem esperar o DaVinci.

### Mudado
- **Color: Copiar cor mais rápido.** O leitor de tela que acha o LUT de entrada do Lumetri abre junto com a tela Color (antes abria no clique), e da segunda cópia em diante ele lê primeiro só o trecho da tela onde o LUT de entrada estava, em vez da janela inteira do Premiere.
- **Visual no estilo Apple (macOS, modo escuro).** A janela ganhou os três botões coloridos do Mac (fechar, minimizar e maximizar; duplo clique na barra também maximiza), a navegação num controle de segmentos e a conexão numa cápsula "● Pr". Cada tela tem o título grande em cima e as opções em blocos agrupados com linhas finas entre elas, como nos Ajustes da Apple: nome à esquerda e valor em cinza à direita, interruptores verdes, sliders finos com bolinha branca, escolhas num controle de segmentos e ícones coloridos em quadradinhos. O botão principal de cada tela é azul preenchido e fica fixo embaixo; o resto da tela rola. A busca do Finder ficou no estilo Spotlight. Fonte Segoe UI Variable (a mais parecida com a da Apple) quando o Windows tem. Os temas DaVinci e Liquid Glass continuam com as cores deles.

## [3.15.0] - 2026-11-17

### Adicionado
- **Colar print na timeline (Ctrl+V).** Tire um print (Win+Shift+S, Print Screen ou Ctrl+C numa imagem), clique no Premiere, no DaVinci ou no FilmCraft e aperte Ctrl+V: a imagem entra no cursor, numa trilha livre (no Premiere já escalada para caber inteira no quadro). O print é salvo em Imagens › Jrector Prints e fica no projeto na pasta "Prints" da Galeria. Cada print é colado uma vez só, e um Ctrl+C ou Ctrl+X dentro do editor faz o próximo Ctrl+V colar o que foi copiado no editor (texto e clipes colam como sempre); um print tirado antes de o Jrector abrir não é colado. Liga/desliga em Configurações › Prints.

## [3.14.0] - 2026-11-15

### Adicionado
- **SpeedRamp: prévia do movimento.** Embaixo da força, uma bolinha azul anda de um lado ao outro seguindo a curva escolhida (o elástico passa do fim e volta), ao lado de uma bolinha cinza em velocidade constante, para comparar. Repete sozinha enquanto a tela está aberta e acompanha na hora a troca de curva, a força e as alças arrastadas.

## [3.13.0] - 2026-11-13

### Adicionado
- **Autocut: volume mínimo e volume máximo** de volta na tela, embaixo das margens, para cortar com mais precisão. Abaixo do volume mínimo começa um silêncio; ele só termina quando o volume passa do máximo (a faixa entre os dois evita cortes picotados quando a voz oscila). As duas linhas aparecem tracejadas na onda, nas mesmas cores. **Volume automático** calcula os dois pelo ruído de fundo e pelo nível da fala de cada arquivo; mexer num deles desliga o automático.

### Mudado
- **Autocut: "Pausa mínima para cortar" no lugar do controle de intensidade (Leve → Forte).** Você escolhe direto, em ms, a partir de quanto tempo uma pausa abaixo do volume mínimo é cortada; as margens e os volumes continuam nos controles de sempre.
- **Autocut: tudo o que fica abaixo do volume mínimo é cortado.** Antes, o detector de voz protegia trechos que ele achava que eram fala, mesmo abaixo do volume mínimo; agora quem decide é o volume que você escolheu. Um trecho curto entre duas pausas só entra no corte se não passar do volume máximo: palavra curta (mais de 60 ms acima do máximo) fica.

## [3.12.0] - 2026-11-12

### Mudado
- **Visual minimalista numa coluna de 360 px.** A barra de cima tem só ícones (Autocut, Color, SpeedRamp, Downloader e a engrenagem; o nome aparece passando o mouse) e um "Pr" verde ou vermelho com a conexão. Cada tela tem um só botão azul, embaixo:
  - **Autocut:** o arquivo, a onda com os cortes em vermelho, um controle de intensidade (Leve → Forte, os cinco ritmos de antes), a margem antes e depois da fala (0 a 500 ms), Original/Final/Removido e "Aplicar no Premiere". O corte de repetições e de erros de fala saiu.
  - **Color:** os clipes do DaVinci em miniaturas, a comparação com a cor × o Premiere agora (arraste a linha), "Copiar cor" e um botão redondo para só exportar o LUT.
  - **SpeedRamp:** a curva grande, cinco curvas em ícones (linear, entrada, suave, saída, elástico), a força e "Aplicar no trecho".
  - **Downloader:** o link, o cartão do vídeo, Vídeo / Só áudio / Trecho, o progresso e "Baixar para o Premiere".
  - **Autocut:** também tem o crossfade (desligado, só no áudio, ou no áudio e no vídeo). Ligado, aparecem o slider da duração (20 a 1000 ms) e um exemplo da emenda entre dois clipes, com o fade do tamanho escolhido.
  - **SpeedRamp:** as alças da curva se arrastam à mão.
  - **Downloader:** o Trecho abre a prévia do vídeo com a barra de início e fim, tocar o trecho, "Início aqui" e "Fim aqui".
  - **Galeria:** busca, categorias, modo de inserir em ícones, grade de presets, o trecho de cada preset com o ponto de início (arraste) e "Inserir".
  - **CapMarker:** a sequência, a copy (opcional), os capítulos (clique para renomear) e "Marcar capítulos no Premiere".
  - **Engrenagem:** o Finder como configuração (ligar, atalho da busca, teclas para presets). Idioma/tema/tamanho, iniciar com o Windows, pasta de dados e atualizações ficam no menu do ícone perto do relógio.
  - **Busca do Finder:** cartão arredondado com a lupa, linhas com ícone, a escolhida em azul e a tecla do preset à direita.
  - O Autocut completo de antes não aparece mais.

### Corrigido
- **Premiere: sem eco nas emendas com crossfade.** O crossfade do Premiere usa um pedaço do que foi cortado, por baixo da emenda; quando ali tinha fala (cortes da versão curta, repetições) ou o corte era mais curto que o crossfade, a fala cortada tocava junto e soava como áudio duplicado. Agora só leva crossfade o corte que tem silêncio de verdade (perto do ruído de fundo, com folga) nas duas pontas; os outros vão sem. Os cortes sem crossfade entram primeiro e os com crossfade por último: a extensão move os clipes mas não as transições, e na ordem inversa os crossfades ficavam soltos no meio dos clipes (eco e o erro "Player:55" do Premiere).
- **Autocut: sem fala picotada.** Pedaços mantidos muito curtos entre dois cortes (restos de pausa, respiração, menos de 200 ms sem fala ou menos de 60 ms de qualquer coisa) agora entram no corte.
- **Autocut: o corte não come mais fim (nem começo) de frase.** Além do volume, o Autocut usa o detector de voz que já vem com a transcrição (Silero) e nenhum corte pode passar por cima de fala: antes, a última palavra dita baixo ou isolada entre duas pausas entrava no corte junto com o silêncio. Num vídeo de teste, o ritmo Calmo cortava 20 palavras; agora, nenhuma. As pontas de cada corte caem no ponto mais quieto ali perto, para não estalar. Sem o detector (ou num arquivo sem fala), o corte volta a ser só pelo volume.

### Adicionado
- **Autocut: versão curta com IA.** Em "Versão curta com IA", escolha a duração final (20% a 95% do vídeo já sem os silêncios) e, se quiser, o objetivo ("tire as partes técnicas", "mantenha só as dicas"). O Claude (Opus 5.5) lê a transcrição frase a frase e escolhe o que tirar sem mudar a ordem; os trechos aparecem em roxo na onda, com o motivo, e dá para ligar/desligar ou descartar antes de aplicar. Precisa de uma chave da API do Claude (console.anthropic.com), guardada criptografada pelo Windows neste computador; cada versão curta custa centavos de dólar.
- **Autocut: zoom na onda.** Roda do mouse aproxima no ponto do mouse, arrastar (ou segurar a rodinha e arrastar) anda pela onda, Shift + roda anda para os lados e duplo clique volta a mostrar tudo. Ouvindo o resultado, um marcador com o tempo mostra o trecho que está tocando, e com zoom a onda acompanha. Com zoom, cada corte tem a borda marcada em vermelho e as pontas mostram o tempo.

## [3.11.0] - 2026-11-02

### Mudado
- **Color: a prévia cresce com a janela.** Os dois quadros (DaVinci e Premiere) ocupam o espaço da caixa da prévia: maximize a janela ou diminua a lista de clipes para ver maior. Antes ficavam sempre com 150 px de altura.

## [3.10.1] - 2026-11-02

### Corrigido
- **Color: grades com qualificador.** Um nó com qualificador HSL (ex.: seleção da pele), com Qualifier Blur ou Shrink, quase não entrava no LUT: a cartela de cores era feita de quadradinhos soltos de 12 px, e o Shrink apagava a seleção neles. Agora cada cor fica ao lado de cores parecidas, em blocos de 20 px, e a seleção pega áreas inteiras como numa imagem de verdade. Num clipe com a pele qualificada o erro no rosto caiu de 17 para 12,5 (0–255); nos clipes sem qualificador o LUT sai igual. 
- **Color: criar o LUT ficou mais rápido.** Os quadros com as cores vêm todos de uma vez pela galeria do DaVinci, sem mover o cursor imagem por imagem (o DaVinci leva meio segundo a cada movida), e a grade é copiada para todas as imagens numa só vez. No C1303 o LUT sai em cerca de 6,5 s (antes 8 s, e 19 s com a cartela nova sem isso), igual ao de antes ponto a ponto.

## [3.10.0] - 2026-11-01

### Adicionado
- **FilmCraft.** O Jrector conversa com o FilmCraft como conversa com o Premiere e o DaVinci, pelo canal de controle dele: abra o FilmCraft com `--control <porta>` e o Jrector conecta sozinho (porta e credencial vêm do `control.json` que o FilmCraft grava na pasta de dados dele). Com mais de um editor aberto, o ⇄ passa pelos três.
  - **Autocut:** corta a sequência ativa (remover com ripple, deixar o espaço, desativar ou silenciar), com cópia de segurança da sequência e crossfades.
  - **Downloader:** importa os vídeos numa pasta (bin) do projeto, ao lado do `.fcproj` quando ele está salvo.
  - **CapMarker:** marcadores com duração; os do CapMarker de antes são trocados.
  - **Finder:** efeitos, transições, presets de efeitos e looks do Lumetri do FilmCraft, aplicados nos clipes selecionados, também por atalho.
  - **SpeedRamp:** a curva vira um keyframe por frame entre cada par de keyframes; Desfazer volta aos originais.
  - **Galeria:** insere SFX, vídeos e imagens no cursor.
  - **Color:** a cor do DaVinci entra direto no LUT de entrada do Lumetri do clipe selecionado no FilmCraft, sem janela de Procurar….

### Corrigido
- **A janela não trava mais com o projeto no Google Drive.** O Jrector conferia, pela própria janela e a cada 1,5 s, se cada clipe da timeline ainda existia no disco, e a Galeria procurava a pasta “Jrector Galeria” do mesmo jeito. Em pasta de rede ou do Google Drive cada consulta pode levar segundos, e a janela inteira ficava parada uns 3 s a cada clique. Agora essas consultas rodam em segundo plano.

## [3.9.2] - 2026-10-29

### Adicionado
- **Altura dos painéis ajustável.** Embaixo de cada painel de altura fixa há uma alça fina: arraste para cima ou para baixo para mudar a altura, e dê duplo clique para voltar ao tamanho padrão. O tamanho fica guardado (`sizes.json` na pasta de dados) para a próxima vez. Vale para a forma de onda, a visão geral e o resultado do Autocut; a prévia do vídeo e a barra de tempo do Downloader; a barra de tempo da Galeria; a prévia do SpeedRamp; e a lista de clipes do Color.

### Mudado
- A forma de onda do Autocut começa mais baixa (140 px em vez de 180).

## [3.9.1] - 2026-10-28

### Adicionado
- **Atualização automática.** O Jrector confere as versões novas no repositório privado jrector-releases (ao abrir e a cada 6 horas, ou pelo ícone perto do relógio > Procurar atualizações). Quando há uma, mostra as novidades e, com **Atualizar agora**, baixa o instalador, fecha, instala por cima e abre de novo sozinho. O token que vai no Jrector é só de leitura e só enxerga os instaladores.

### Mudado
- **Color:** Copiar cor não fecha mais o projeto do Premiere. O clipe selecionado ganha o Lumetri e o Jrector clica sozinho em LUT de entrada > Procurar… (achando o campo na tela com o OCR do Windows) e escolhe o LUT. O Lumetri precisa estar à vista (Controles de efeitos ou Cor de Lumetri, com a Correção básica aberta); se o Jrector não achar, é só clicar em Procurar… que ele escolhe o LUT (até 3 minutos depois do Copiar cor). O caminho do LUT também fica copiado.

## [3.9.0] - 2026-10-28

### Adicionado
- **Aba Color: a cor do DaVinci no Premiere.** Escolha o clipe do DaVinci com a cor feita, selecione o clipe no Premiere e clique em **Copiar cor**.
  - A cor do clipe vira um LUT `.cube` **renderizado pelo próprio DaVinci**: uma imagem com todas as cores recebe a grade do clipe numa timeline temporária (apagada em seguida) e o quadro exportado vira o LUT. Assim entra tudo o que é cor, inclusive OFX como o Color Space Transform, que o "exportar LUT" do DaVinci deixa de fora (com ele a cor saía bem diferente). Não cabe em LUT o que depende da posição na imagem (janelas, máscaras) nem efeitos como desfoque, nitidez e grão. A página, a timeline e o cursor do DaVinci voltam como estavam.
  - O LUT fica na pasta **"LUTs DaVinci"** ao lado do projeto do Premiere, como os vídeos do Downloader (sem projeto salvo, em `Documentos\Jrector\LUTs DaVinci`).
  - O LUT é robusto a zoom, recorte e efeitos de imagem da grade (marcas de registro na imagem das cores). O "exportar LUT" do DaVinci também é gerado e fica o que chega mais perto do quadro real do clipe.
  - **Prévia:** em cima, o quadro real do clipe escolhido no DaVinci; embaixo, o clipe selecionado no Premiere com essa cor, como ele vai ficar (muda sozinha quando você seleciona outro clipe no Premiere). A prévia diz se o LUT é **fiel** ou **aproximado** (quando a grade tem efeitos que não cabem num LUT, como grão e halation).
  - **O LUT entra sozinho no Premiere:** os clipes selecionados ganham um **Lumetri** (em qualquer idioma do Premiere) com o LUT de entrada. O script do Premiere não carrega um LUT no Lumetri, então o Jrector salva o projeto, fecha, grava o LUT no `.prproj` e reabre (alguns segundos, sem render). O projeto de antes fica ao lado, com `.jrector-bak` no fim do nome.

### Corrigido
- A extensão **Jrector Link** não abria no Premiere 26.5, que recusa extensões sem assinatura mesmo com o modo de depuração do CEP. Agora ela é assinada (certificado próprio, versão 1.12.0 da extensão). O `build\new_cert.ps1` cria um certificado e o `sign_extension.ps1` pede a senha na hora.

## [3.8.0] - 2026-10-27

### Adicionado
- **Configurações** (botão direito na logo do Jrector ou no ícone perto do relógio > Configurações…), aplicadas ao reiniciar, com o botão **Reiniciar agora**:
  - **Idioma:** Português, English ou Español.
  - **Tema:** Black (cinzas neutros, estilo Premiere), DaVinci (cinza médio com laranja) ou Liquid Glass (estilo Apple: painéis brancos, cantos bem redondos e borda de vidro).
  - **Tamanho da interface:** Pequeno, Médio ou Grande.
- Logo nova do Jrector (tesoura sobre a timeline) no ícone, nos atalhos, na bandeja e nas janelas.

### Mudado
- Interface mais escura e minimalista: cinzas neutros, azul só nos botões principais e controles, abas selecionadas em cinza discreto, toggles finos.
- Sliders menores e mais finos; no Autocut, volume mínimo e máximo lado a lado e os tempos em duas colunas.
- Cantos arredondados em botões, abas, caixas e cartões.

## [3.7.3] - 2026-10-27

Primeira versão do Jrector, criada a partir do Jcut 3.7.3 (com o ✂ Trecho do Downloader).

### Mudado
- O programa passou a se chamar **Jrector**: janela, atalhos, instalador (`Jrector-Setup.exe`), pasta de instalação e registro no Windows.
- Dados em `%APPDATA%\Jrector` e escolha da pasta em `HKCU\Software\Jrector`, separados do Jcut.
- Extensão do Premiere renomeada para **Jrector Link** (`com.jhsperandio.jrectorlink`, pasta `JrectorLink`), falando nas portas 47331–47333, para não brigar com o Jcut Link.
- Pastas criadas nos projetos: "Jrector" (backup do Autocut) e "Jrector Galeria"; downloads padrão em `Vídeos\Jrector Downloads`.

### Removido
- Atualização automática (e o token do jcut-releases no build).
- Remoção do AutoCut antigo pelo instalador.
- Assinatura da extensão: ela roda com o modo de depuração do CEP ligado.
