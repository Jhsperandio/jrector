# Changelog

Mudanças do Jrector. O formato segue o [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e as versões seguem o [Versionamento Semântico](https://semver.org/lang/pt-BR/).

## [Não lançado]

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
