# Brewfile に足して入れ、dotfiles へ反映する。--no-upgrade で他のパッケージを意図せず上げない
bba() {
  if (( $# == 0 )); then
    print -u2 "usage: bba [--cask|--tap|--mas|...] <name>..."
    return 1
  fi
  brew bundle add --global "$@" \
    && brew bundle install --global --no-upgrade \
    && chezmoi re-add ~/.Brewfile
}
