#!/bin/bash
# MiSTer USB source. Keep the field order and limits in sync with mister_ssh.py.
set -o pipefail
export LC_ALL=C

snapshot() {
    local field path stamp value
    for field in CORENAME STARTPATH FILESELECT CURRENTPATH FULLPATH GAMEID; do
        path="${OPENMARQUEE_STATE_DIR:-/tmp}/$field"
        if [[ -f $path && -r $path ]]; then
            stamp=$(stat -c '%Y:%y' "$path") || return 1
            value=$(head -c 2049 "$path") || return 1
            ((${#value} <= 2048 && ${#stamp} <= 80)) || return 1
            printf '%s\0%s\0' "$stamp" "$value"
        else
            printf '\0\0'
        fi
    done
}

frame() {
    # Keep filenames, newlines and control characters out of the console command stream.
    local payload
    payload=$(snapshot | od -An -v -tx1 | tr -d ' \n') || return 1
    printf 'OM1 %s\n' "$payload"
}

ports() {
    local tty parent
    for tty in /sys/class/tty/ttyACM*; do
        [[ -e $tty/device ]] || continue
        parent=$(readlink -f "$tty/device/..") || continue
        # ESP32-S3 integrated USB Serial/JTAG. Require the firmware handshake as well.
        [[ -r $parent/idVendor && -r $parent/idProduct ]] || continue
        if [[ $(<"$parent/idVendor") == 303a && $(<"$parent/idProduct") == 1001 ]]; then
            printf '/dev/%s\n' "${tty##*/}"
        fi
    done
}

reply() {
    local line deadline=$((SECONDS + 3))
    while (( SECONDS < deadline )) && IFS= read -r -t "${2:-2}" -u 3 line; do
        case ${line%$'\r'} in
            "OM1 $1") return 0 ;;
            "OM1 DISABLED") echo "Configure the dongle for USB and reboot it." >&2; return 2 ;;
            "OM1 INVALID"|"Command too long or contains a control character.")
                # A truncated line may finish just before a fresh handshake.
                if [[ $1 == OK ]]; then return 1; fi ;;
        esac
    done
    return 1
}

send_snapshot() {
    local attempt
    for attempt in 1 2 3 4; do
        if (( attempt > 1 )); then
            # Terminate any partial line and drain late ACKs up to READY.
            printf '\nOM1?\n' >&3 && reply READY || return 1
        fi
        # Sample again on retry so a game change cannot replay a stale frame.
        frame | timeout 3 cat >&3 || return 1
        if reply OK 1; then return 0; elif [[ $? == 2 ]]; then return 1; fi
    done
    echo "Dongle did not acknowledge the MiSTer snapshot." >&2
    return 1
}

stream() (
    local port=$1 mode=$2 sent=0
    [[ -c $port ]] || return 1
    exec 3<>"$port" || return 1
    flock -n 3 || return 1
    stty raw -echo -hupcl clocal 115200 <&3 || return 1
    printf '\nOM1?\n' >&3 && reply READY || return 1
    echo "OpenMarquee connected on $port"
    while :; do
        send_snapshot || return 1
        ((sent += 1))
        if [[ $mode == --once && $sent == 2 ]]; then
            echo "Dongle acknowledged two MiSTer snapshots."
            return 0
        fi
        sleep 1
    done
)

# MiSTer's Scripts menu must return before a game can launch. Hold the lock
# across exec so selecting the script twice cannot start two background readers.
if (( $# == 0 )); then
    exec 4<"$0" || exit 1
    flock -n 4 || { echo "OpenMarquee is already running."; exit 0; }
    nohup bash "$0" --run </dev/null >/dev/null 2>&1 &
    echo "OpenMarquee started for this session."
    exit 0
fi

case $1 in
    --snapshot) frame; exit $? ;;
    --run|--once) ;;
    *) echo "Usage: OpenMarquee.sh [--run|--once] [serial-port] | --snapshot" >&2; exit 2 ;;
esac

mode=$1
while :; do
    if [[ -n ${2:-} ]]; then
        candidates=("$2")
    else
        mapfile -t candidates < <(ports)
    fi
    for port in "${candidates[@]}"; do
        if stream "$port" "$mode"; then exit 0; fi
    done
    if [[ $mode == --once ]]; then
        echo "No responding OpenMarquee USB dongle." >&2
        exit 1
    fi
    sleep 2
done
