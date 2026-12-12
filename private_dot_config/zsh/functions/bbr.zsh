# Brewfile から外して dotfiles へ反映し、削除候補を表示する。Brewfile 外の試し入れを消さないよう --force は付けない
bbr() {
  if (( $# == 0 )); then
    print -u2 "usage: bbr [--cask|--tap|--mas|...] <name>..."
    return 1
  fi
  brew bundle remove --global "$@" \
    && chezmoi re-add ~/.Brewfile \
    && brew bundle cleanup --global
}
