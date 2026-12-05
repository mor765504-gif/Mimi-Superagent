# Mimi macOS installer artwork
Finder layout verified by opening a mounted image: 680 by 390 points; Mimi.app and the /Applications symlink are real, not drawn into the background. The accompanying background.png and background@2x.png are generated from DrawMimiInstaller.swift. This folder belongs to the Mac DMG release packaging only.
Pass the verified Mimi.app and the background PNG to dmgbuild using the supplied settings. Keep both PNG variants adjacent. The proof used dmgbuild 1.6.7:
```sh
dmgbuild -s mac/dmg-design/dmg-settings.py -D app=/absolute/path/to/Mimi.app -D background="$PWD/mac/dmg-design/background.png" 'Mimi Alpha Preview' /absolute/path/to/Mimi.dmg
```
Rebuild and perform release verification against the actual fixed, signed application. The artwork preview does not validate first launch or Codex login.
