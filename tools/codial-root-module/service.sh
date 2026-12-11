#!/system/bin/sh
# Codial (2026-12-08): qabul telefonida uz.codial.calls doim ishlab tursin. Magisk har yuklanishda root bilan ishga tushiradi.
# Ilova qo'ng'iroqlar/SMS/yozuvlarni ERP'ga yuboradi; MIUI fonda o'chirib qo'ysa, shu yerdan qayta yoqiladi.
PKG=uz.codial.calls
LOG=/data/local/tmp/codial_keepalive.log

until [ "$(getprop sys.boot_completed)" = "1" ]; do sleep 5; done
sleep 30

setup() {
  appops set $PKG 10008 allow 2>/dev/null   # MIUI: fonda avtomatik ishga tushirish
  appops set $PKG 10021 allow 2>/dev/null   # MIUI: fonda oyna ochish (qo'ng'iroq ekrani)
  cmd appops set $PKG RUN_ANY_IN_BACKGROUND allow 2>/dev/null
  cmd appops set $PKG RUN_IN_BACKGROUND allow 2>/dev/null
  cmd appops set $PKG SYSTEM_ALERT_WINDOW allow 2>/dev/null
  dumpsys deviceidle whitelist +$PKG >/dev/null 2>&1
}

echo "$(date '+%d.%m %H:%M') ishga tushdi" > $LOG
n=0
while true; do
  if pm path $PKG >/dev/null 2>&1; then
    [ $((n % 60)) -eq 0 ] && setup              # har soatda (ilova yangilansa MIUI ruxsatlarni tiklaydi)
    pid=$(pidof $PKG)
    if [ -z "$pid" ]; then
      am start-foreground-service -n $PKG/.CallService >/dev/null 2>&1
      echo "$(date '+%d.%m %H:%M') qayta yoqildi" >> $LOG
      sleep 5
      pid=$(pidof $PKG)
    fi
    for p in $pid; do echo -800 > /proc/$p/oom_score_adj 2>/dev/null; done
  fi
  n=$((n + 1))
  sleep 60
done
