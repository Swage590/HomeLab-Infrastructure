#!/bin/bash
# Only display logon banner for interactive shells
case $- in
    *i*) ;;
    *) return 0 2>/dev/null || exit 0 ;;
esac

if [ -f "/etc/profile.d/custom.png" ] && command -v timg >/dev/null 2>&1; then
    figurine -f "smslant.flf" "Welcome To $(hostname -s)"
    timg "/etc/profile.d/custom.png"
else
    figurine -f "smslant.flf" Welcome To
    # Choose a random entry
    random_entry=$(shuf -n 1 /etc/profile.d/fontlist)
    figurine -f "$random_entry.flf" "$(hostname -f)"
fi

if [ -r /etc/os-release ]; then
    os_name=$(. /etc/os-release && printf '%s' "${PRETTY_NAME:-$NAME}")
elif command -v lsb_release >/dev/null 2>&1; then
    os_name=$(lsb_release -ds)
else
    os_name=$(uname -s)
fi

printf "%s | CPUs: %s | RAM: %s | Storage: %s/%s Used, %s Free\n" \
    "$os_name" \
    "$(nproc)" \
    "$(free -h | awk '/Mem:/ {print $2}')" \
    "$(df -h / | awk 'NR==2 {print $3}')" \
    "$(df -h / | awk 'NR==2 {print $2}')" \
    "$(df -h / | awk 'NR==2 {print $4}')"

if command -v apt-get >/dev/null 2>&1 && [ "$(apt-get --just-print upgrade | grep -c "^Inst")" -gt 0 ]; then
    echo -e "\e[31m***Update Available***\e[0m"
fi
