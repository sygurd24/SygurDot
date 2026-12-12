#!/bin/bash

DIR="$HOME/Pictures/Wallpapers"
NOCHE="$DIR/firewatch_noche.png"
TRANSICION_DIA="$DIR/firewatch_madrugada.jpg"
TRANSICION_DIA_NUEVA="$DIR/firewatch_transiciondia.png"
TRANSICION_NOCHE="$DIR/firewatch_transicionnoche.jpeg"
DIA="$DIR/firewatch_dia.jpg"
TARDE="$DIR/firewatch_tarde.jpg"
TARDE_NOCHE="$DIR/firewatch_tardenoche.jpeg"

MODE_FILE="$HOME/.config/dotfiles/wallpaper_mode"
CUSTOM_FILE="$HOME/.config/dotfiles/custom_wallpaper_path"
STATE_FILE="/tmp/current_wallpaper_state"

update_wallpaper() {
    MODE="dynamic"
    if [ -f "$MODE_FILE" ]; then
        MODE=`cat "$MODE_FILE"`
    fi

    if [ "$MODE" == "custom" ]; then
        if [ -f "$CUSTOM_FILE" ]; then
            IMG=`cat "$CUSTOM_FILE"`
        else
            IMG="$DIA" # Fallback
        fi
    else
        # Dynamic mode logic
        if [ -f "$HOME/.config/dotfiles/timezone" ]; then
            export TZ=$(cat "$HOME/.config/dotfiles/timezone")
        fi
        CURRENT_TIME=`date +"%H%M"`
        TIME_VAL=$((10#$CURRENT_TIME))
        
        if [ "$TIME_VAL" -ge 0 ] && [ "$TIME_VAL" -le 550 ]; then IMG="$NOCHE"
        elif [ "$TIME_VAL" -ge 551 ] && [ "$TIME_VAL" -le 651 ]; then IMG="$TRANSICION_DIA"
        elif [ "$TIME_VAL" -ge 652 ] && [ "$TIME_VAL" -le 800 ]; then IMG="$TRANSICION_DIA_NUEVA"
        elif [ "$TIME_VAL" -ge 801 ] && [ "$TIME_VAL" -le 1600 ]; then IMG="$DIA"
        elif [ "$TIME_VAL" -ge 1601 ] && [ "$TIME_VAL" -le 1840 ]; then IMG="$TARDE"
        elif [ "$TIME_VAL" -ge 1841 ] && [ "$TIME_VAL" -le 1930 ]; then IMG="$TARDE_NOCHE"
        elif [ "$TIME_VAL" -ge 1931 ] && [ "$TIME_VAL" -le 2030 ]; then IMG="$TRANSICION_NOCHE"
        elif [ "$TIME_VAL" -ge 2031 ]; then IMG="$NOCHE"
        fi
    fi

    LAST_IMG=""
    if [ -f "$STATE_FILE" ]; then
        LAST_IMG=`cat "$STATE_FILE" 2>/dev/null`
    fi

    BLUR_IMG="/tmp/current_wallpaper_blurred.png"
    BLUR_LOCK="${XDG_RUNTIME_DIR:-/tmp}/wallpaper_blur.lock"

    if [ "$IMG" != "$LAST_IMG" ] || [ ! -f "$STATE_FILE" ] || [ ! -s "$BLUR_IMG" ]; then
        if [ -f "$IMG" ]; then
            if [ "$IMG" != "$LAST_IMG" ] || [ ! -f "$STATE_FILE" ]; then
                feh --bg-fill --no-fehbg "$IMG"
                echo "$IMG" > "$STATE_FILE"
            fi
            (
                exec 8>"$BLUR_LOCK"
                flock -n 8 || exit 0
                RES=$(xrandr --current 2>/dev/null | awk '/\*/{print $1; exit}')
                RES="${RES:-1920x1080}"
                TMP_BLUR="/tmp/lock_blur.$$.png"
                if magick "$IMG" -resize "${RES}^" -gravity center -extent "$RES" -modulate 100,120 -filter Gaussian -blur 0x10 "$TMP_BLUR"; then
                    mv -f "$TMP_BLUR" "$BLUR_IMG"
                else
                    rm -f "$TMP_BLUR"
                fi

                BRIGHTNESS=`magick "$IMG" -colorspace Gray -format "%[fx:int(mean*100)]" info: 2>/dev/null || echo "0"`
                if [ "$BRIGHTNESS" -gt 60 ]; then
                    echo "333333" > /tmp/lock_foreground_color
                    echo "ffffff" > /tmp/lock_outline_color
                else
                    echo "c0caf5" > /tmp/lock_foreground_color
                    echo "1a1b26" > /tmp/lock_outline_color
                fi
                echo "Wallpaper: `basename "$IMG"` | Brightness: $BRIGHTNESS | Mode: $MODE" >> /tmp/wallpaper_debug.log
            ) &
        fi
    fi
}

repaint_wallpaper() {
    if [ -f "$STATE_FILE" ]; then
        CUR_IMG=$(cat "$STATE_FILE" 2>/dev/null)
        if [ -n "$CUR_IMG" ] && [ -f "$CUR_IMG" ]; then
            feh --bg-fill --no-fehbg "$CUR_IMG"
            return 0
        fi
    fi
    rm -f "$STATE_FILE"
    update_wallpaper
}

trap 'update_wallpaper' USR1
trap 'repaint_wallpaper' USR2
trap 'pkill -P $$ 2>/dev/null; exit 0' TERM INT

update_wallpaper

while true; do
    sleep 5 &
    wait $!
    update_wallpaper
done
