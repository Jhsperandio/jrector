# Changelog

Mudanças do Jrector. O formato segue o [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e as versões seguem o [Versionamento Semântico](https://semver.org/lang/pt-BR/).

## [Não lançado]

## [3.9.0] - 2026-10-28

### Adicionado
- **Aba Color: a cor do DaVinci no Premiere.** Escolha o clipe do DaVinci com a cor feita, selecione o clipe no Premiere e clique em **Copiar cor**.
  - A cor do clipe vira um LUT `.cube` **renderizado pelo próprio DaVinci**: uma imagem com todas as cores recebe a grade do clipe numa timeline temporária (apagada em seguida) e o quadro exportado vira o LUT. Assim entra tudo o que é cor, inclusive OFX como o Color Space Transform, que o "exportar LUT" do DaVinci deixa de fora (com ele a cor saía bem diferente). Não cabe em LUT o que depende da posição na imagem (janelas, máscaras) nem efeitos como desfoque, nitidez e grão. A página, a timeline e o cursor do DaVinci voltam como estavam.
  - O LUT fica na pasta **"LUTs DaVinci"** ao lado do projeto do Premiere, como os vídeos do Downloader (sem projeto salvo, em `Documentos\Jrector\LUTs DaVinci`).
  - **Prévia:** em cima, o clipe escolhido do DaVinci com a cor dele; embaixo, o clipe selecionado no Premiere com essa mesma cor, como ele vai ficar (muda sozinha quando você seleciona outro clipe no Premiere). As duas usam o LUT, então mostram a cor exatamente como ela chega no Premiere.
  - O clipe do Premiere ganha um **Lumetri** (em qualquer idioma do Premiere). O script do Premiere não carrega um LUT no Lumetri, então falta um clique: Criativo > Aparência > Procurar… e Ctrl+V (o caminho já fica copiado).

### Corrigido
- A extensão **Jrector Link** não abria no Premiere 26.5, que recusa extensões sem assinatura mesmo com o modo de depuração do CEP. Agora ela é assinada (certificado próprio, versão 1.11.0 da extensão). O `build
ew_cert.ps1` cria um certificado e o `sign_extension.ps1` pede a senha na hora.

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
