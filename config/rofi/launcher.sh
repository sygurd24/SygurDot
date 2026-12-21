#!/bin/bash
if [ -f "$HOME/.config/dotfiles/language" ]; then
    LANGUAGE=$(cat "$HOME/.config/dotfiles/language")
else
    LANGUAGE=$(echo "$LANG" | cut -c1-2)
fi

case "$LANGUAGE" in
    es) prompt="Buscar" ;;
    pt) prompt="Buscar" ;;
    fr) prompt="Rechercher" ;;
    ru) prompt="Поиск" ;;
    *) prompt="Search" ;;
esac

LAUNCH_HELPER="$HOME/.config/bspwm/scripts/launch_on_desktop.sh"
if [ -x "$LAUNCH_HELPER" ]; then
    exec "$LAUNCH_HELPER" rofi -show drun -p "$prompt"
else
    exec rofi -show drun -p "$prompt"
fi
