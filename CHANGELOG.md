# Changelog

Mudanças do Jrector. O formato segue o [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e as versões seguem o [Versionamento Semântico](https://semver.org/lang/pt-BR/).

## [Não lançado]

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
